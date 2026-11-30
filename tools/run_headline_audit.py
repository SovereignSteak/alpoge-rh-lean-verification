#!/usr/bin/env python3
"""Audit the five headline statements against the completed fresh source build.

--wait watches the existing scheduler; it never restarts or changes that job.
This is a separate theorem/axiom result, not a complete source/replay verdict.
"""
import argparse
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

from verify_parallel import available_gib

TARGETS = (
    'riemannHypothesis', 'riemannZeta_eq_zero_re',
    'LFunction_ne_zero_of_half_lt_re', 'LFunction_eq_zero_re',
    'LFunction_eq_zero_re_of_isPrimitive',
)
ALLOWED_AXIOMS = {'propext', 'Quot.sound', 'Classical.choice'}


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def save(path, value):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, indent=2) + '\n')
    temp.replace(path)


def free_gib():
    if sys.platform.startswith('freebsd'):
        from guard_source_memory import memory
        return memory()['free_gib']
    if sys.platform.startswith('linux'):
        for line in Path('/proc/meminfo').read_text().splitlines():
            if line.startswith('MemFree:'):
                return int(line.split()[1]) / 2**20
    raise RuntimeError('cannot measure immediately free memory on this platform')


def memory_ready(available, free, minimum_available, minimum_free):
    values = [available, free, minimum_available, minimum_free]
    if not all(math.isfinite(value) for value in values) or min(values) < 0:
        raise ValueError('invalid memory measurement or threshold')
    if minimum_available <= 0 or minimum_free <= 0:
        raise ValueError('memory thresholds must be positive')
    return available >= minimum_available and free >= minimum_free


def memory_observation(args):
    available, free = available_gib(), free_gib()
    return {'observed_at': now(), 'available_gib': available, 'free_gib': free,
            'ready': memory_ready(available, free, args.minimum_available_gib, args.minimum_free_gib)}


def printed_axioms(output, targets=TARGETS):
    pattern = r"'([^'\n]+)' (?:depends on axioms:\s*\[([^\]]*)\]|does not depend on any axioms)"
    results = {}
    for match in re.finditer(pattern, output):
        target, names = match.groups()
        if target not in targets or target in results:
            raise ValueError(f'unexpected or repeated axiom report: {target}')
        axioms = [] if names is None else [n.strip() for n in names.split(',') if n.strip()]
        if len(axioms) != len(set(axioms)) or not set(axioms) <= ALLOWED_AXIOMS:
            raise ValueError(f'forbidden or duplicate axioms for {target}: {axioms}')
        results[target] = sorted(axioms)
    if set(results) != set(targets):
        raise ValueError('not all five theorem axiom reports are present')
    if 'declaration uses' in output and 'sorry' in output:
        raise ValueError('statement binding used an admitted proof')
    return results


def validate_direct_trace(output, printed, core_inventory, module='Main', targets=TARGETS):
    result = json.loads(output.splitlines()[-1])
    if not (result['accepted'] is True and result['module'] == module
            and result['cached_axiom_extension_used'] is False):
        raise ValueError('direct axiom trace did not accept the required module independently')
    rows = result['targets']
    if len(rows) != len(targets) or {r['target'] for r in rows} != set(targets):
        raise ValueError('direct trace lacks a unique result for every target')
    for row in rows:
        axioms = row['axioms']
        if not (row['permitted'] is True and isinstance(row['visited_declarations'], int)
                and row['visited_declarations'] > 0 and len(axioms) == len(set(axioms))
                and set(axioms) <= ALLOWED_AXIOMS
                and sorted(axioms) == printed[row['target']]):
            raise ValueError(f'axiom traces disagree or fail: {row["target"]}')
    inventory = [(r['name'], r['module']) for r in result['environment_axioms']]
    expected = [(r['name'], r['module']) for r in core_inventory]
    if (len(inventory) != len(set(inventory)) or sorted(inventory) != sorted(expected)
            or any(m != 'Init' and not m.startswith('Init.') for _, m in inventory)):
        raise ValueError('environment axiom inventory differs from the validated core control')
    return result


def complete_build_receipts(run, identity):
    manifest = run / 'source-manifest.jsonl'
    if sha(manifest) != identity['source_manifest']:
        raise ValueError('source manifest changed')
    sources = {r['module']: r for r in map(json.loads, manifest.read_text().splitlines())}
    if len(sources) != identity['source_modules'] or 'Main' not in sources:
        raise ValueError('source inventory is incomplete')
    records = {}
    data = (run / 'receipts.jsonl').read_bytes()
    for line in data[:data.rfind(b'\n') + 1].splitlines():
        row = json.loads(line)
        if row['stage'] == 'build':
            records[row['module']] = row
    for module, source in sources.items():
        row = records.get(module)
        if row is None or row['rc'] != 0 or row['input_sha256'] != source['sha256']:
            raise ValueError(f'successful source build receipt missing or inconsistent: {module}')
    main = run / 'lib/Main.olean'
    if not main.is_file() or sha(main) != records['Main']['artifact_sha256']:
        raise ValueError('fresh Main artifact does not match its build receipt')
    return records['Main']


def is_live(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('run_dir', type=Path)
    ap.add_argument('--output-dir', type=Path)
    ap.add_argument('--wait', action='store_true')
    ap.add_argument('--minimum-available-gib', type=float, default=160)
    ap.add_argument('--minimum-free-gib', type=float, default=192)
    args = ap.parse_args()
    memory_ready(0, 0, args.minimum_available_gib, args.minimum_free_gib)
    run = args.run_dir.resolve()
    out = args.output_dir.resolve() if args.output_dir else run / 'headline-audit'
    if out.exists():
        raise ValueError('use a new output directory; preserve previous attempts')
    repo = Path(__file__).resolve().parent.parent
    identity = json.loads((run / 'identity.json').read_text())
    if identity['source_modules'] != 175187:
        raise ValueError('this audit requires the complete 175,187-module submission')
    config = json.loads((run / 'config.json').read_text())
    tc, source = Path(config['toolchain']), Path(config['source'])
    lean = tc / 'bin/lean.real'
    if not lean.exists():
        lean = tc / 'bin/lean'
    core_file = repo / 'verification/controls/axiom-closed-theorem.log'
    frozen = [Path(__file__), repo / 'tools/verify_parallel.py', repo / 'tools/audit_run.py',
              repo / 'tools/guard_source_memory.py', repo / 'tools/audit_comparator_result.py',
              repo / 'tools/audit_duplicate_replays.py', repo / 'tools/AuditAxioms.lean',
              repo / 'verification/AuditTargets.lean', repo / 'verification/Check.lean',
              lean, core_file]
    hashes = {str(p): sha(p) for p in frozen}
    out.mkdir(parents=True)
    record = {'state': 'waiting', 'watcher_pid': os.getpid(), 'started': now(),
              'run_identity': identity, 'frozen_inputs': hashes, 'targets': list(TARGETS),
              'minimum_available_gib': args.minimum_available_gib,
              'minimum_free_gib': args.minimum_free_gib,
              'scope': 'Headline bindings and axioms only; full module replay and export verdicts are separate.'}
    save(out / 'identity.json', record)

    def unchanged():
        if json.loads((run / 'identity.json').read_text()) != identity:
            raise ValueError('primary run identity changed while waiting or auditing')
        for path, digest in hashes.items():
            if sha(path) != digest:
                raise ValueError(f'frozen audit input changed: {path}')

    try:
        while True:
            status = json.loads((run / 'status.json').read_text())
            live = is_live(status['pid'])
            process = ''
            if live:
                observed = subprocess.run(['ps', '-p', str(status['pid']), '-o', 'lstart=', '-o', 'command='],
                                          capture_output=True, text=True)
                process = observed.stdout.strip()
                live = observed.returncode == 0 and 'verify_parallel.py' in process and str(run) in process
            built = status.get('counts', {}).get('build_pass', 0)
            memory = memory_observation(args)
            if built == identity['source_modules'] and memory['ready']:
                break
            reason = 'source_build' if built < identity['source_modules'] else 'memory'
            waiting = {'state': 'waiting', 'pid': os.getpid(), 'updated': now(), 'reason': reason,
                       'source_builds': built, 'source_total': identity['source_modules'],
                       'source_pid': status['pid'], 'source_process_live': live,
                       'source_process_evidence': process,
                       'available_gib': round(memory['available_gib'], 1),
                       'free_gib': round(memory['free_gib'], 1), 'memory': memory}
            save(out / 'status.json', waiting)
            print(json.dumps(waiting), flush=True)
            if not args.wait or (built < identity['source_modules'] and not live):
                raise RuntimeError('fresh source build is not ready; no headline pass recorded')
            time.sleep(30)
        unchanged()
        main_receipt = complete_build_receipts(run, identity)
        main_artifact = run / 'lib/Main.olean'
        hashes[str(main_artifact)] = sha(main_artifact)
        record.update(state='running', auditing_started=now(), main_build_receipt=main_receipt,
                      frozen_inputs=hashes)
        save(out / 'identity.json', record)
        (out / 'src').mkdir()
        (out / 'lib').mkdir()
        for name, original in [('AuditTargets.lean', repo / 'verification/AuditTargets.lean'),
                               ('Check.lean', repo / 'verification/Check.lean'),
                               ('AuditAxioms.lean', repo / 'tools/AuditAxioms.lean')]:
            shutil.copy2(original, out / 'src' / name)
            copied = out / 'src' / name
            if sha(copied) != hashes[str(original)]:
                raise ValueError(f'audit source copy differs: {name}')
            hashes[str(copied)] = sha(copied)
        save(out / 'identity.json', record)
        packages = [source / '.lake/packages' / p['name'] / '.lake/build/lib/lean'
                    for p in json.loads((source / 'lake-manifest.json').read_text())['packages']]
        env = os.environ.copy()
        env.update(LEAN_NUM_THREADS='1', LEAN_ABORT_ON_PANIC='1')
        env['PATH'] = str(tc / 'bin') + ':' + env.get('PATH', '')
        env['LD_LIBRARY_PATH'] = str(tc / 'lib/lean') + ':' + env.get('LD_LIBRARY_PATH', '')
        env['LEAN_PATH'] = ':'.join(map(str, [out / 'lib', run / 'lib'] + packages))
        prefix = ['/usr/bin/proccontrol', '-m', 'aslr', '-s', 'disable'] if sys.platform.startswith('freebsd') else []
        base = prefix + [str(lean), '-j1', '--tstack=400000']
        stages = []

        def execute(name, command, allowed=(0,)):
            while True:
                memory = memory_observation(args)
                if memory['ready']:
                    break
                save(out / 'status.json', {'state': 'waiting', 'reason': 'memory',
                     'next_stage': name, 'pid': os.getpid(), 'updated': now(), 'memory': memory})
                time.sleep(15)
            unchanged()
            log = out / (name + '.log')
            began = time.monotonic()
            with log.open('w') as f:
                proc = subprocess.Popen(command, cwd=out / 'src', env=env, stdout=f, stderr=subprocess.STDOUT)
                save(out / 'status.json', {'state': 'running', 'stage': name, 'pid': os.getpid(),
                     'child_pid': proc.pid, 'updated': now(), 'command': command, 'memory_at_launch': memory})
                rc = proc.wait()
            entry = {'stage': name, 'command': command, 'rc': rc, 'seconds': time.monotonic() - began,
                     'finished': now(), 'log': log.name, 'log_sha256': sha(log), 'memory_at_launch': memory}
            stages.append(entry)
            save(out / 'stages.json', stages)
            if rc not in allowed:
                raise RuntimeError(f'headline audit stage failed: {name}, exit {rc}')
            unchanged()
            return log.read_text()

        preflight = json.loads(execute('preflight', [sys.executable, str(repo / 'tools/audit_run.py'),
                                       str(run), '--verify-files'], allowed=(0, 1)))
        if not (preflight['files_rehashed'] and not preflight['errors']
                and preflight['counts'].get('source_build') == identity['source_modules']):
            raise ValueError('preflight did not verify every source build and unchanged input hashes')
        execute('compile-targets', base + ['-o', str(out / 'lib/AuditTargets.olean'), 'AuditTargets.lean'])
        target_hash = sha(out / 'lib/AuditTargets.olean')
        binding_output = execute('bind-statements', base + ['-o', str(out / 'lib/Check.olean'), 'Check.lean'])
        printed = printed_axioms(binding_output)
        direct_output = execute('direct-axioms', base + ['--run', 'AuditAxioms.lean', 'Main', *TARGETS])
        core = json.loads(core_file.read_text().splitlines()[-1])['environment_axioms']
        direct = validate_direct_trace(direct_output, printed, core)
        if sha(out / 'lib/AuditTargets.olean') != target_hash:
            raise ValueError('target artifact changed during the audit')
        unchanged()
        result = {'state': 'finished', 'accepted': True, 'finished': now(), 'targets': list(TARGETS),
                  'printed_axioms': printed, 'direct_trace': direct, 'input_hashes_unchanged': True,
                  'artifacts': {n: sha(out / 'lib' / n) for n in ('AuditTargets.olean', 'Check.olean')},
                  'preflight_module_checks_complete': preflight['module_checks_complete'],
                  'scope': record['scope']}
        save(out / 'result.json', result)
        save(out / 'status.json', {'state': 'finished', 'accepted': True, 'updated': now()})
        print(json.dumps(result), flush=True)
        return 0
    except Exception as e:
        result = {'state': 'stopped', 'accepted': False, 'updated': now(), 'error': str(e)}
        save(out / 'status.json', result)
        print(json.dumps(result), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
