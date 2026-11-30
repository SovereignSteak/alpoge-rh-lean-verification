#!/usr/local/bin/python3.12
"""Five-minute, automatically restored FreeBSD ARC scheduling experiment."""
import argparse
from contextlib import contextmanager
import datetime
import hashlib
import json
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path('/home/jake/codex/grh')
REPORT = ROOT / 'alpoge-rh-lean-verification'
POLICY = ROOT / 'runs/parallel/memory-guard-policy.json'
KEY = 'vfs.zfs.arc.free_target'
TARGET_GIB = 112
EXPECTED_OLD = 2446584
EXPECTED = {
    17368: 'Sat Nov 21 11:42:50 2026 python3.12',
    20061: 'Sat Nov 21 00:52:08 2026 leanchecker',
    12259: 'Sat Nov 21 17:39:59 2026 leanchecker-paranoi',
    65893: 'Sun Nov 22 17:49:13 2026 python3.12',
    20601: 'Sat Nov 21 17:57:24 2026 python3.12',
    9304: 'Fri Nov 20 17:25:15 2026 xmrig',
}


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + '\n')


def sysctls(keys):
    result = subprocess.run(['/sbin/sysctl', *keys], text=True,
                            capture_output=True, check=True, timeout=20)
    return {k: int(v) for k, v in
            (line.split(': ', 1) for line in result.stdout.splitlines())}


def read_target():
    return sysctls([KEY])[KEY]


def set_target(value):
    subprocess.run(['/usr/local/bin/doas', '-n', '/sbin/sysctl',
                    f'{KEY}={value}'], text=True, capture_output=True,
                   check=True, timeout=20)


@contextmanager
def temporary_target(reader, setter, target, expected_old, record):
    old = reader()
    if old != expected_old:
        raise RuntimeError('Original ARC target changed before launch')
    record('before_change', {'old': old, 'target': target})
    try:
        setter(target)
        if reader() != target:
            raise RuntimeError('ARC target did not take requested value')
        record('applied', {'target': target})
        yield
    finally:
        # Respect a concurrent operator change instead of overwriting it.
        observed = reader()
        if observed not in (old, target):
            record('restoration_conflict', {'observed': observed, 'old': old})
            raise RuntimeError('Concurrent ARC target change; manual review required')
        if observed == target:
            setter(old)
        final = reader()
        record('restoration', {'old': old, 'observed': final,
                               'restored': final == old})
        if final != old:
            raise RuntimeError('ARC target restoration did not verify')


def interrupted(signum, frame):
    raise InterruptedError(f'Interrupted by signal {signum}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    out = args.output_dir.resolve()
    if out.parent != REPORT / 'verification/performance':
        raise RuntimeError('Output must be a new performance evidence directory')
    out.mkdir(exist_ok=False)
    sys.path.insert(0, str(REPORT / 'tools'))
    from audit_comparator_result import process_identity
    from guard_source_memory import memory

    policy_hash = digest(POLICY)
    helper_pins = {str(p): digest(p) for p in [
        REPORT / 'tools/audit_comparator_result.py',
        REPORT / 'tools/guard_source_memory.py',
        REPORT / 'tools/guard_source_memory_v5.py',
    ]}
    page_size = sysctls(['hw.pagesize'])['hw.pagesize']
    if page_size != 4096:
        raise RuntimeError('Unexpected page size')
    target = TARGET_GIB * 2**30 // page_size
    arc_keys = [KEY, 'kstat.zfs.misc.arcstats.size',
                'kstat.zfs.misc.arcstats.c', 'kstat.zfs.misc.arcstats.c_min',
                'kstat.zfs.misc.arcstats.c_max',
                'kstat.zfs.misc.arcstats.hits', 'kstat.zfs.misc.arcstats.misses']

    def snapshot():
        source = read_json(ROOT / 'runs/parallel/full/status.json')
        guard = read_json(REPORT / 'verification/performance/free-page-guard-v5/status.json')
        identities = {pid: process_identity(pid) for pid in EXPECTED}
        return {'time': now(), 'memory': memory(), 'arc': sysctls(arc_keys),
                'counts': source['counts'], 'source_state': source['state'],
                'source_updated': source['updated'], 'workers': source['running'],
                'source_control': source['control'], 'guard_state': guard['state'],
                'guard_mode': guard.get('mode'), 'guard_updated': guard['updated'],
                'identities': identities, 'identities_match': identities == EXPECTED,
                'policy_unchanged': digest(POLICY) == policy_hash}

    baseline = snapshot()
    if (not baseline['identities_match'] or not baseline['policy_unchanged']
            or baseline['source_state'] != 'running'
            or baseline['guard_state'] != 'guarding'
            or baseline['arc'][KEY] != EXPECTED_OLD
            or baseline['memory']['free_gib'] < 94):
        raise RuntimeError('Live trial preflight did not pass')
    write_json(out / 'identity.json', {
        'started': now(), 'scope': 'Resource scheduling only; no proof verdict.',
        'script_sha256': digest(Path(__file__)), 'policy_sha256': policy_hash,
        'helper_pins': helper_pins, 'expected_processes': EXPECTED,
        'key': KEY, 'old': EXPECTED_OLD, 'trial_target': target,
        'trial_target_gib': TARGET_GIB, 'maximum_seconds': 300,
        'restoration_command': ['/usr/local/bin/doas', '-n', '/sbin/sysctl',
                                f'{KEY}={EXPECTED_OLD}'],
        'qualification': 'Cache reclamation may affect other filesystem workloads. '
                         'No persistent configuration is edited. SIGKILL or host loss '
                         'cannot be handled by Python finally; the recorded restoration '
                         'command is required if automatic restoration does not finish.',
    })
    write_json(out / 'baseline.json', baseline)
    events = []

    def record(kind, data):
        event = {'time': now(), 'event': kind, **data}
        events.append(event)
        with (out / 'events.jsonl').open('a') as stream:
            stream.write(json.dumps(event) + '\n')
            stream.flush()
        print(json.dumps(event), flush=True)

    samples = []
    error = None
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, interrupted)
    started = time.monotonic()
    try:
        with temporary_target(read_target, set_target, target, EXPECTED_OLD, record):
            deadline = time.monotonic() + 300
            next_sample = time.monotonic()
            with (out / 'observations.jsonl').open('a') as stream:
                while True:
                    s = snapshot()
                    samples.append(s)
                    stream.write(json.dumps(s) + '\n')
                    stream.flush()
                    new_failure = any(v > baseline['counts'].get(k, 0)
                                      for k, v in s['counts'].items()
                                      if 'fail' in k or 'blocked' in k)
                    if (not s['identities_match'] or not s['policy_unchanged']
                            or s['source_state'] != 'running'
                            or s['guard_state'] != 'guarding' or new_failure
                            or s['memory']['free_gib'] < 90
                            or s['arc'][KEY] != target):
                        raise RuntimeError('Trial stop condition; inspect last observation')
                    if time.monotonic() >= deadline:
                        break
                    next_sample += 5
                    time.sleep(max(0, min(next_sample, deadline) - time.monotonic()))
    except BaseException as exc:
        error = repr(exc)
        if isinstance(exc, subprocess.CalledProcessError):
            error += f'; stdout={exc.stdout!r}; stderr={exc.stderr!r}'
    finally:
        result = {'finished': now(), 'elapsed_seconds': time.monotonic() - started,
                  'scope': 'Bounded resource observation, not proof acceptance or a causal speedup.',
                  'error': error, 'samples': len(samples),
                  'restoration_verified': any(e['event'] == 'restoration'
                                             and e['restored'] for e in events),
                  'helper_pins_unchanged': all(digest(Path(p)) == h
                                               for p, h in helper_pins.items()),
                  'policy_unchanged': digest(POLICY) == policy_hash}
        if samples:
            result.update({'count_deltas': {k: v - baseline['counts'].get(k, 0)
                                           for k, v in samples[-1]['counts'].items()},
                           'minimum_sampled_free_gib': min(s['memory']['free_gib'] for s in samples),
                           'minimum_sampled_arc_gib': min(s['arc']['kstat.zfs.misc.arcstats.size'] / 2**30 for s in samples),
                           'maximum_sampled_workers': max(len(s['workers']) for s in samples),
                           'original_identities_matched': all(s['identities_match'] for s in samples)})
        write_json(out / 'result.json', result)
        print(json.dumps(result), flush=True)
    return 0 if error is None and result['restoration_verified'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
