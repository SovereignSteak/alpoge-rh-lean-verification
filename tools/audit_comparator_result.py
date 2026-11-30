#!/usr/bin/env python3
"""Observe an existing Comparator run and audit its terminal export verdict.

This reader never starts, stops, attaches to, or changes a verifier. Its input
hashes identify this submission; the unsandboxed run remains explicitly labeled.
"""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

TARGETS = ['riemannHypothesis', 'riemannZeta_eq_zero_re',
           'LFunction_ne_zero_of_half_lt_re', 'LFunction_eq_zero_re',
           'LFunction_eq_zero_re_of_isPrimitive']
EXPECTED_INPUTS = {
    'challenge.ndjson': (350862311, 'bd484ac9886a96f26b1d9a7a59ebd45b7a70d102c015d4f31f9302bbdd6ab2b9'),
    'solution.ndjson': (61570595788, '5ea74b912147c5c93cc2b6d70cc727cf908df2f62ac6a20480a3fa02f6be244e'),
}
CONFIG_SHA256 = '033f6e8c6307a157847b7de02023f92abd351c0fadcf658fcf3a4d661b35205c'
KERNEL_SHA256 = '266f6244561c7ab5a5b309f358cb636b08918012ad6ccb307abdfe2e36f22c0a'
SCOPE = ('Lean 4.36.0 Comparator on the published exports: native kernel replay, '
         'five statement bindings, and permitted-axiom guards. Unsandboxed; '
         'fresh source compilation and module replay are separate.')


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def save(path, value):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, indent=2) + '\n')
    temp.replace(path)


def terminal_verdict(output):
    """Accept only the complete expected native-only success transcript."""
    lines = output.splitlines()
    if not lines:
        raise ValueError('empty Comparator log')
    # The existing shell wrapper writes a literal backslash-n suffix. Also
    # accept a real newline for an equivalent reproduction wrapper.
    last = re.fullmatch(r'exit_code=([0-9]+)(?:\\n)?', lines[-1])
    if last is None:
        raise ValueError('terminal shell exit status is missing or malformed')
    codes = [line for line in lines if line.startswith('exit_code=')]
    if len(codes) != 1:
        raise ValueError('repeated shell exit status')
    rc = int(last.group(1))
    if rc != 0:
        raise ValueError(f'Comparator exited with {rc}')
    required = ['Running Lean default kernel on solution',
                'Lean default kernel accepts the solution', 'Your solution is okay!']
    positions = []
    for marker in required:
        if lines.count(marker) != 1:
            raise ValueError(f'missing or repeated success stage: {marker}')
        positions.append(lines.index(marker))
    if positions != sorted(positions):
        raise ValueError('Comparator success stages are out of order')
    if any('rejected' in line.lower() or 'error:' in line.lower()
           or 'error while interacting' in line.lower() for line in lines):
        raise ValueError('Comparator log contains a rejection or error')
    kernel_launches = [line for line in lines if line.startswith('Running ') and ' kernel on solution' in line]
    if kernel_launches != [required[0]]:
        raise ValueError('unexpected kernel configuration in transcript')
    return {'rc': rc, 'native_kernel_accepted': True, 'overall_success_message': True}


def validate_config(config):
    expected = {'challenge_module': 'Challenge', 'solution_module': 'Main',
                'theorem_names': TARGETS,
                'permitted_axioms': ['propext', 'Quot.sound', 'Classical.choice']}
    if config != expected:
        raise ValueError('Comparator configuration differs from the five-target native-only run')


def process_identity(pid):
    proc = subprocess.run(['ps', '-p', str(pid), '-o', 'lstart=', '-o', 'comm='],
                          capture_output=True, text=True)
    if proc.returncode == 1 and not proc.stdout.strip():
        return None
    if proc.returncode != 0:
        raise RuntimeError(f'cannot observe PID {pid}: {proc.stderr}')
    return ' '.join(proc.stdout.split()) or None


def loaded_libraries(pids):
    if sys.platform.startswith('freebsd'):
        proc = subprocess.run(['procstat', '-v', *map(str, pids)], capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f'cannot observe mapped runtime libraries: {proc.stderr}')
        mappings = proc.stdout
    elif sys.platform.startswith('linux'):
        mappings = '\n'.join(Path(f'/proc/{pid}/maps').read_text() for pid in pids)
    else:
        raise RuntimeError('runtime mapping observation requires FreeBSD or Linux')
    if any('.so' in line and '(deleted)' in line for line in mappings.splitlines()):
        raise ValueError('a loaded shared library has been removed')
    paths = {str(Path(p).resolve()) for p in re.findall(r'(/\S+\.so(?:\.[^\s]+)?)$', mappings, re.MULTILINE)}
    if not paths:
        raise ValueError('no mapped runtime libraries were observed')
    return sorted(paths)


def rehash_export(path, expected_bytes, expected_sha):
    before = path.stat()
    if before.st_size != expected_bytes:
        raise ValueError(f'export size differs: {path.name}')
    digest = sha(path)
    after = path.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError(f'export changed while hashing: {path.name}')
    if digest != expected_sha:
        raise ValueError(f'export hash differs: {path.name}')
    return {'file': path.name, 'bytes': after.st_size, 'sha256': digest,
            'mtime_ns': after.st_mtime_ns, 'verified_at': now()}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--work-dir', type=Path, required=True)
    ap.add_argument('--toolchain', type=Path, required=True)
    ap.add_argument('--output-dir', type=Path, required=True)
    ap.add_argument('--parent-pid', type=int, required=True)
    ap.add_argument('--kernel-pid', type=int, required=True)
    ap.add_argument('--shell-pid', type=int, required=True)
    ap.add_argument('--wait', action='store_true')
    args = ap.parse_args()
    work, tc, out = args.work_dir.resolve(), args.toolchain.resolve(), args.output_dir.resolve()
    if out.exists():
        raise ValueError('use a new output directory; preserve previous observations')
    config, log = work / 'comparator-local.json', work / 'comparator-lean436-rerun.log'
    validate_config(json.loads(config.read_text()))
    if sha(config) != CONFIG_SHA256 or sha(tc / 'bin/leanchecker') != KERNEL_SHA256:
        raise ValueError('configuration or native checker differs from the recorded controls')
    frozen = {str(p): sha(p) for p in [Path(__file__).resolve(), config, tc / 'bin/lake', tc / 'bin/leanchecker']}
    observed = {str(pid): process_identity(pid) for pid in [args.shell_pid, args.parent_pid, args.kernel_pid]}
    expected_names = {str(args.shell_pid): 'sh', str(args.parent_pid): 'lake', str(args.kernel_pid): 'leanchecker'}
    for pid, identity in observed.items():
        if identity is not None and identity.split()[-1] != expected_names[pid]:
            raise ValueError(f'PID {pid} belongs to a different process')
    commands = {}
    for pid, identity in observed.items():
        if identity is not None:
            proc = subprocess.run(['ps', '-p', pid, '-o', 'command='], capture_output=True, text=True)
            if proc.returncode != 0:
                raise RuntimeError(f'process changed during initial observation: PID {pid}')
            commands[pid] = proc.stdout.strip()
    expected_arguments = {
        str(args.parent_pid): ['comparator', f'--config {config}',
            f'--challenge-from-export {work / "challenge.ndjson"}',
            f'--solution-from-export {work / "solution.ndjson"}', '--inadvisably-no-sandbox'],
        str(args.kernel_pid): [str(tc / 'bin/leanchecker'), '--silent',
            f'--from-export {work / "solution.ndjson"}'],
    }
    for pid, fragments in expected_arguments.items():
        if pid in commands and not all(fragment in commands[pid] for fragment in fragments):
            raise ValueError(f'PID {pid} is not running the expected verification command')
    if any(observed[str(pid)] is None for pid in [args.parent_pid, args.kernel_pid]):
        raise ValueError('start this observer while both Comparator and its kernel are live')
    libraries = loaded_libraries([args.parent_pid, args.kernel_pid])
    if str((tc / 'lib/lean/libleanshared.so').resolve()) not in libraries:
        raise ValueError('the expected Lean runtime is not mapped by the observed processes')
    frozen.update({path: sha(path) for path in libraries})
    out.mkdir(parents=True)
    (out / 'comparator-config.json').write_bytes(config.read_bytes())
    record = {'observer_started': now(), 'scope': SCOPE, 'sandboxed': False,
              'process_identities_at_observer_start': observed, 'frozen_inputs': frozen,
              'commands_at_observer_start': commands,
              'shared_libraries_observed': libraries,
              'kernel_hash_matches_pre_run_controls': True,
              'runtime_hash_observation_scope': 'Lake and mapped-library hashes captured during the active run, not at its original launch.',
              'targets': TARGETS, 'log_source': str(log)}
    save(out / 'identity.json', record)
    try:
        while True:
            current = {pid: process_identity(int(pid)) for pid in observed}
            live = [pid for pid in observed if observed[pid] is not None and current[pid] == observed[pid]]
            if not live:
                break
            state = {'state': 'waiting', 'updated': now(), 'live_original_pids': live,
                     'scope': SCOPE, 'accepted': False}
            save(out / 'status.json', state)
            print(json.dumps(state), flush=True)
            if not args.wait:
                return 1
            time.sleep(30)
        data = log.read_bytes()
        verdict = terminal_verdict(data.decode())
        save(out / 'status.json', {'state': 'rehashing_exports', 'updated': now(), 'accepted': False})
        inputs = [rehash_export(work / name, size, digest) for name, (size, digest) in EXPECTED_INPUTS.items()]
        if any(sha(path) != digest for path, digest in frozen.items()):
            raise ValueError('Comparator audit input or executable changed during observation')
        if log.read_bytes() != data:
            raise ValueError('Comparator log changed during final audit')
        (out / 'comparator-full.log').write_bytes(data)
        result = record | verdict | {'state': 'finished', 'accepted': True, 'finished': now(),
            'exports_rehashed_after_exit': inputs, 'frozen_inputs_unchanged': True,
            'log_sha256': hashlib.sha256(data).hexdigest()}
        save(out / 'result.json', result)
        save(out / 'status.json', {'state': 'finished', 'accepted': True, 'updated': now()})
        print(json.dumps(result), flush=True)
        return 0
    except Exception as error:
        result = {'state': 'stopped', 'accepted': False, 'updated': now(), 'error': str(error), 'scope': SCOPE}
        save(out / 'result.json', result)
        save(out / 'status.json', result)
        print(json.dumps(result), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
