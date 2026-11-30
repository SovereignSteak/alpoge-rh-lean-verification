#!/usr/bin/env python3
"""Compile every submitted module and replay every installed dependency/module.

Run-state lives outside the source tree. Success requires per-module receipts;
file existence and aggregate process exit codes alone are never sufficient.
"""
import argparse
import collections
import ctypes
import datetime
import fcntl
import hashlib
import heapq
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def sha(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def atomic_json(path, value):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, indent=2) + '\n')
    temp.replace(path)


def available_gib():
    if sys.platform.startswith('freebsd'):
        # Avoid forking this large scheduler just to read three kernel counters.
        libc = ctypes.CDLL(None, use_errno=True)
        query = libc.sysctlbyname
        query.argtypes = [ctypes.c_char_p, ctypes.c_void_p,
                          ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t]
        query.restype = ctypes.c_int
        values = []
        for name in ('vm.stats.vm.v_free_count', 'vm.stats.vm.v_inactive_count', 'hw.pagesize'):
            value = ctypes.c_uint64()
            size = ctypes.c_size_t(ctypes.sizeof(value))
            if query(name.encode(), ctypes.byref(value), ctypes.byref(size), None, 0):
                code = ctypes.get_errno()
                raise OSError(code, os.strerror(code), name)
            if size.value not in (4, 8):
                raise RuntimeError(f'unexpected counter width: {name}: {size.value}')
            values.append(int.from_bytes(bytes(value)[:size.value], sys.byteorder))
        free, inactive, page = values
        return (free + inactive) * page / 2**30
    if Path('/proc/meminfo').exists():
        for line in Path('/proc/meminfo').read_text().splitlines():
            if line.startswith('MemAvailable:'):
                return int(line.split()[1]) / 2**20
    raise RuntimeError('cannot measure available memory on this platform')


class SpawnedProcess:
    """The PID/poll subset of Popen, with the same output and exit conventions."""
    def __init__(self, command, env, handle):
        if not Path(command[0]).is_absolute():
            raise ValueError('posix_spawn requires an absolute executable path')
        actions = [(os.POSIX_SPAWN_DUP2, handle.fileno(), 1),
                   (os.POSIX_SPAWN_DUP2, handle.fileno(), 2)]
        # Match Popen(close_fds=True), including inherited high-numbered FDs.
        # FreeBSD /dev/fd may list only 0, 1, 2; it is not an FD inventory.
        if sys.platform.startswith('freebsd'):
            libc = ctypes.CDLL(None, use_errno=True)
            close_range = libc.close_range
            close_range.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_int]
            close_range.restype = ctypes.c_int
            # CLOSE_RANGE_CLOEXEC from FreeBSD <sys/unistd.h>; leaves parent FDs open.
            if close_range(3, 0xffffffff, 1 << 2):
                code = ctypes.get_errno()
                raise OSError(code, os.strerror(code))
        else:
            for name in os.listdir('/proc/self/fd'):
                fd = int(name)
                if fd <= 2:
                    continue
                try:
                    os.fstat(fd)
                except OSError:
                    continue  # The directory-listing descriptor is already closed.
                actions.append((os.POSIX_SPAWN_CLOSE, fd))
        signals = [getattr(signal, name) for name in ('SIGPIPE', 'SIGXFZ', 'SIGXFSZ')
                   if hasattr(signal, name)]
        self.pid = os.posix_spawn(command[0], command, env,
                                  file_actions=actions, setsigdef=signals)
        self.returncode = None

    def poll(self):
        if self.returncode is None:
            try:
                pid, status = os.waitpid(self.pid, os.WNOHANG)
            except InterruptedError:
                return None
            if pid:
                self.returncode = os.waitstatus_to_exitcode(status)
        return self.returncode


def record_runner_upgrade(run, old, new, previous_runner):
    """Allow an explicitly identified scheduler change, never a proof-input change."""
    if old == new:
        return
    old_inputs = {k: v for k, v in old.items() if k != 'runner'}
    new_inputs = {k: v for k, v in new.items() if k != 'runner'}
    if old_inputs != new_inputs or previous_runner is None or sha(previous_runner) != old['runner']:
        raise RuntimeError('run inputs changed; a runner-only upgrade needs its exact previous source')
    history_path = run / 'runner-upgrades.json'
    history = json.loads(history_path.read_text()) if history_path.exists() else []
    history.append({'time': utc(), 'old_identity': old, 'new_identity': new,
                    'previous_runner': str(previous_runner),
                    'receipt_journal_bytes_before_resume': (run / 'receipts.jsonl').stat().st_size,
                    'receipt_journal_sha256_before_resume': sha(run / 'receipts.jsonl')})
    atomic_json(history_path, history)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source', type=Path, required=True)
    ap.add_argument('--toolchain', type=Path, required=True)
    ap.add_argument('--checker', type=Path, required=True)
    ap.add_argument('--run-dir', type=Path, required=True)
    ap.add_argument('--jobs', type=int, default=32)
    ap.add_argument('--check-jobs', type=int, default=8)
    ap.add_argument('--memory-reserve-gib', type=float, default=80)
    ap.add_argument('--retry-failed', action='store_true')
    ap.add_argument('--launcher', choices=('subprocess', 'posix_spawn'), default='subprocess')
    ap.add_argument('--previous-runner', type=Path,
                    help='exact prior scheduler source, required for a runner-only resume upgrade')
    args = ap.parse_args()
    root, tc, run = (p.resolve() for p in
                     (args.source, args.toolchain, args.run_dir))
    args.source, args.toolchain, args.run_dir = root, tc, run
    args.checker = args.checker.resolve()
    if args.previous_runner is not None:
        args.previous_runner = args.previous_runner.resolve()
    run.mkdir(parents=True, exist_ok=True)
    lock = open(run / 'runner.lock', 'w')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    lock.write(str(os.getpid()) + '\n'); lock.flush()
    out = run / 'lib'
    for d in (out, run / 'logs', run / 'setups'):
        d.mkdir(exist_ok=True)
    config = vars(args).copy()
    config = {k: str(v) if isinstance(v, Path) else v for k, v in config.items()}
    atomic_json(run / 'config.json', config)
    atomic_json(run / 'status.json', {'pid': os.getpid(), 'state': 'indexing', 'updated': utc()})
    env = os.environ.copy()
    env['PATH'] = str(tc / 'bin') + ':' + env.get('PATH', '')
    env['LD_LIBRARY_PATH'] = str(tc / 'lib/lean') + ':' + env.get('LD_LIBRARY_PATH', '')
    env['LEAN_NUM_THREADS'] = '1'
    env['LEAN_ABORT_ON_PANIC'] = '1'
    if args.launcher == 'posix_spawn':
        # Every worker uses this same source cwd; only the parent changes cwd.
        os.chdir(root)
    manifest = json.loads((root / 'lake-manifest.json').read_text())
    package_dirs = [root / '.lake/packages' / p['name'] / '.lake/build/lib/lean'
                    for p in manifest['packages']]
    env['LEAN_PATH'] = ':'.join(map(str, [out] + package_dirs))
    lean = tc / 'bin/lean.real'
    if not lean.exists():
        lean = tc / 'bin/lean'
    compiler_version = subprocess.check_output([str(lean), '--version'], env=env, text=True).strip()
    sources, hashes, imports = {}, {}, {}
    for p in sorted((root / 'src').rglob('*.lean')):
        module = '.'.join(p.relative_to(root / 'src').with_suffix('').parts)
        data = p.read_bytes()
        sources[module] = p
        hashes[module] = hashlib.sha256(data).hexdigest()
        deps = []
        for line in data.decode().splitlines():
            if line.startswith('import '):
                tokens = line.split()
                if len(tokens) != 2:
                    raise RuntimeError(f'unsupported import syntax in {p}: {line}')
                deps.append(tokens[1])
            elif line.lstrip().startswith(('import ', 'public import ', 'meta import ')) or line in ('module', 'prelude'):
                raise RuntimeError(f'unsupported header syntax in {p}: {line}')
        imports[module] = deps
    if not sources or 'Main' not in sources:
        raise RuntimeError('source inventory has no Main module')
    external = {}
    for directory in package_dirs + [tc / 'lib/lean']:
        for p in sorted(directory.rglob('*.olean')):
            module = '.'.join(p.relative_to(directory).with_suffix('').parts)
            if module in sources:
                raise RuntimeError(f'external module shadows submitted module: {module}')
            if module in external and sha(external[module]) != sha(p):
                raise RuntimeError(f'conflicting external artifacts for {module}')
            external.setdefault(module, p)
    for module, deps in imports.items():
        missing = {d for d in deps if d not in sources and d not in external}
        if missing:
            raise RuntimeError(f'{module} has unresolved imports {missing}')
    closure, todo = set(), ['Main']
    while todo:
        m = todo.pop()
        if m in closure: continue
        closure.add(m)
        todo.extend(d for d in imports[m] if d in sources)
    if closure != set(sources):
        raise RuntimeError(f'{len(set(sources) - closure)} modules outside Main closure')
    inventory = run / 'source-manifest.jsonl'
    with inventory.open('w') as f:
        for m in sources:
            f.write(json.dumps({'module': m, 'path': str(sources[m].relative_to(root)),
                                'sha256': hashes[m], 'imports': imports[m]}) + '\n')
    external_hashes = {m: sha(p) for m, p in external.items()}
    with (run / 'dependency-manifest.jsonl').open('w') as f:
        for m, p in external.items():
            f.write(json.dumps({'module': m, 'path': str(p), 'sha256': external_hashes[m]}) + '\n')
    identity = {'compiler': compiler_version, 'source_manifest': sha(inventory),
                'dependency_manifest': sha(run / 'dependency-manifest.jsonl'),
                'checker': sha(args.checker), 'runner': sha(__file__),
                'source_modules': len(sources), 'dependency_modules': len(external)}
    identity_path = run / 'identity.json'
    if identity_path.exists():
        record_runner_upgrade(run, json.loads(identity_path.read_text()), identity, args.previous_runner)
    atomic_json(identity_path, identity)
    receipt_path = run / 'receipts.jsonl'
    fields = ['stage','module','input_sha256','artifact_sha256','rc','seconds','finished','log','declarations']
    records = {}
    if receipt_path.exists():
        with receipt_path.open('rb+') as f:
            while True:
                offset = f.tell()
                line = f.readline()
                if not line: break
                if not line.endswith(b'\n'):
                    f.truncate(offset)
                    atomic_json(run / 'journal-recovery.json', {'time':utc(), 'truncated_bytes':len(line)})
                    break
                entry = json.loads(line)
                record = tuple(entry[k] for k in fields)
                records[record[0],record[1]] = record
    receipts = receipt_path.open('a', buffering=1)
    if args.retry_failed:
        records = {k:v for k,v in records.items() if v[4] == 0}
    for (stage, m), record in records.items():
        artifact = out / (m.replace('.', '/') + '.olean') if m in sources else external[m]
        if record[4] == 0 and (not artifact.is_file() or sha(artifact) != record[3]):
            raise RuntimeError(f'receipt does not match current artifact: {stage} {m}')
    built = {m for stage, m in records if stage == 'build' and records[stage,m][4] == 0}
    children = collections.defaultdict(list)
    pending = {}
    for m in sources:
        local = {d for d in imports[m] if d in sources}
        pending[m] = len(local - built)
        for d in local: children[d].append(m)
    ready = [(-len(children[m]), m) for m in sources
             if pending[m] == 0 and ('build', m) not in records]
    heapq.heapify(ready)
    checks = collections.deque()
    for m in list(external) + sorted(built):
        for stage in ('lean', 'lean4lean'):
            if (stage, m) not in records: checks.append((stage, m))
            elif stage == 'lean4lean' and records[stage,m][4] != 0:
                old_log = (run / records[stage,m][7]).read_text(errors='replace')
                if 'deterministic timeout' in old_log.lower() and ('lean4lean-high',m) not in records:
                    checks.append(('lean4lean-high',m))
    running, stopping = {}, False
    def stop(signum, frame):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    defaults = {'jobs': args.jobs, 'check_jobs': args.check_jobs,
                'memory_reserve_gib': args.memory_reserve_gib, 'launch_batch': 4}
    control_path = run / 'control.json'
    if not control_path.exists(): atomic_json(control_path, defaults)
    start, last_status, last_memory = time.monotonic(), 0, 0
    memory = available_gib()
    events = open(run / 'events.jsonl', 'a', buffering=1)

    def launch(stage, m):
        artifact = out / (m.replace('.', '/') + '.olean') if m in sources else external[m]
        log = run / 'logs' / stage / (m.replace('.', '/') + '.log')
        log.parent.mkdir(parents=True, exist_ok=True)
        handle = log.open('w')
        setup = None
        if stage == 'build':
            artifact.parent.mkdir(parents=True, exist_ok=True)
            if sha(sources[m]) != hashes[m]: raise RuntimeError(f'source changed: {m}')
            options = {'autoImplicit': False, 'relaxedAutoImplicit': False,
                       'maxSynthPendingDepth': 3, 'pp.unicode.fun': True, 'maxHeartbeats': 4000000}
            if m.startswith(('GroundTheory.LocalFields.', 'GroundTheory.GlobalFields.')):
                options['synthInstance.maxHeartbeats'] = 400000
            setup = run / 'setups' / (m + '.json')
            setup.write_text(json.dumps({'name': m, 'package': 'tree', 'isModule': False,
                                        'importArts': {}, 'dynlibs': [], 'plugins': [], 'options': options}))
            command = [str(lean), '-j1', '--tstack=400000', '--setup', str(setup),
                       '-o', str(artifact), str(sources[m])]
        else:
            command = [str(args.checker.resolve()), stage, m]
        if args.launcher == 'posix_spawn':
            proc = SpawnedProcess(command, env, handle)
        else:
            proc = subprocess.Popen(command, cwd=root, env=env, stdout=handle, stderr=subprocess.STDOUT)
        running[proc.pid] = (proc, stage, m, artifact, log, handle, setup, time.monotonic())
        events.write(json.dumps({'event': 'start', 'time': utc(), 'pid': proc.pid,
                                 'stage': stage, 'module': m, 'command': command}) + '\n')

    while True:
        for pid, item in list(running.items()):
            proc, stage, m, artifact, log, handle, setup, begun = item
            rc = proc.poll()
            if rc is None: continue
            handle.close()
            output = log.read_text(errors='replace')
            count = None
            if rc == 0 and stage != 'build':
                try:
                    answer = json.loads(output.splitlines()[-1])
                    assert answer['module'] == m and answer['engine'] == stage and answer['accepted'] is True
                    count = int(answer['declarations'])
                except (ValueError, KeyError, AssertionError, IndexError): rc = 250
            if rc == 0 and stage == 'build' and 'declaration uses' in output and 'sorry' in output:
                rc = 251
            if rc == 0 and not artifact.is_file(): rc = 252
            artifact_hash = sha(artifact) if artifact.is_file() else None
            input_hash = hashes[m] if stage == 'build' else artifact_hash
            record = (stage, m, input_hash, artifact_hash, rc, time.monotonic() - begun,
                      utc(), str(log.relative_to(run)), count)
            receipts.write(json.dumps(dict(zip(fields,record)) | {'runner_sha256': identity['runner']}) + '\n')
            records[stage, m] = record
            events.write(json.dumps({'event':'finish', 'time':utc(), 'stage':stage,
                                     'module':m, 'rc':rc, 'seconds':record[5],
                                     'artifact_sha256':artifact_hash, 'declarations':count}) + '\n')
            if setup: setup.unlink(missing_ok=True)
            del running[pid]
            if stage == 'lean4lean' and rc != 0 and 'deterministic timeout' in output.lower():
                checks.append(('lean4lean-high',m))
            if stage == 'build' and rc == 0:
                built.add(m)
                for child in children[m]:
                    pending[child] -= 1
                    if pending[child] == 0 and ('build', child) not in records:
                        heapq.heappush(ready, (-len(children[child]), child))
                checks.extend((s, m) for s in ('lean', 'lean4lean') if (s,m) not in records)
        now = time.monotonic()
        if now - last_memory >= 3:
            memory = available_gib(); last_memory = now
        control = defaults | json.loads(control_path.read_text())
        check_running = sum(i[1] != 'build' for i in running.values())
        slots = max(0, int(control['jobs']) - len(running))
        if not stopping and memory >= float(control['memory_reserve_gib']):
            for _ in range(min(slots, max(1, int(control['launch_batch'])))):
                if checks and check_running < int(control['check_jobs']):
                    stage, m = checks.popleft(); launch(stage, m); check_running += 1
                elif ready:
                    _, m = heapq.heappop(ready); launch('build', m)
                elif checks and not ready:
                    stage, m = checks.popleft(); launch(stage, m)
                else: break
        if now - last_status >= 10:
            counts = collections.Counter((r[0], 'pass' if r[4] == 0 else 'fail') for r in records.values())
            status = {'pid': os.getpid(), 'state': 'draining' if stopping else 'running',
                      'updated': utc(), 'elapsed_seconds': now-start,
                      'source_modules':len(sources), 'dependency_modules':len(external),
                      'counts': {f'{k[0]}_{k[1]}':v for k,v in counts.items()},
                      'ready_builds':len(ready), 'pending_checks':len(checks),
                      'available_gib':round(memory,1), 'control':control,
                      'running':[{'pid':pid,'stage':v[1],'module':v[2],
                                  'seconds':round(now-v[7],1)} for pid,v in running.items()]}
            atomic_json(run / 'status.json', status)
            print(json.dumps({k:v for k,v in status.items() if k!='running'}), flush=True)
            last_status = now
        if not running and (stopping or not ready and not checks): break
        time.sleep(0.5)
    required = [('build',m) for m in sources] + [(s,m) for s in ('lean','lean4lean') for m in list(sources)+list(external)]
    def accepted(key):
        if key in records and records[key][4] == 0: return True
        alternate = ('lean4lean-high',key[1])
        return key[0] == 'lean4lean' and alternate in records and records[alternate][4] == 0
    missing = [k for k in required if not accepted(k)]
    completion = {'time':utc(), 'complete':not missing,
                'required_receipts':len(required), 'missing_or_failed':len(missing),
                'first_missing':missing[:100], 'identity':identity}
    atomic_json(run / 'completion.json', completion)
    counts = collections.Counter((r[0], 'pass' if r[4] == 0 else 'fail') for r in records.values())
    status.update(state='complete' if not missing else 'incomplete', updated=utc(), running=[],
                  counts={f'{k[0]}_{k[1]}':v for k,v in counts.items()})
    atomic_json(run / 'status.json', status)
    return 0 if not missing else 1


if __name__ == '__main__':
    sys.exit(main())
