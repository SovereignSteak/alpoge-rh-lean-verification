#!/usr/bin/env python3
"""One guarded retry of the resource-terminated paranoid export replay.

Preserves attempt 1, repeats actual valid/invalid controls, rehashes the full
export before launch, and requires a live free-page guard holding source launches.
The separate result observer must still validate success and rehash after exit.
Paths identify the original FreeBSD verification host.
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import resource
import subprocess
import time

from audit_comparator_result import EXPECTED_INPUTS, loaded_libraries, now, process_identity, rehash_export, save, sha
from audit_paranoid_result import ACCEPTANCE, CHECKER_SHA256
from guard_source_memory import memory


def guard_ready(guard, policy, run):
    identity = json.loads((guard / 'identity.json').read_text())
    status = json.loads((guard / 'status.json').read_text())
    if process_identity(identity['pid']) != identity['process_identity']:
        raise ValueError('free-page guard is not live')
    if process_identity(identity['source_pid']) != identity['source_identity']:
        raise ValueError('source scheduler identity changed')
    age = (datetime.datetime.now(datetime.timezone.utc) -
           datetime.datetime.fromisoformat(status['updated'])).total_seconds()
    if not 0 <= age < 30 or status['state'] != 'guarding' or not status['held']:
        raise ValueError('free-page guard is not freshly holding source launches')
    if json.loads(policy.read_text())['hold'] is not True or json.loads((run / 'control.json').read_text())['jobs'] != 0:
        raise ValueError('manual source-launch hold is required during retry startup')
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', required=True, type=Path)
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    base = workspace / 'alpoge-rh-lean-verification/verification'
    old = base / 'paranoid-attempt-1'
    out = base / 'paranoid-attempt-2'
    run = workspace / 'runs/parallel/full'
    guard = base / 'performance/free-page-guard'
    policy = workspace / 'runs/parallel/memory-guard-policy.json'
    if out.exists() or (base / 'paranoid-runtime-final.json').exists():
        raise ValueError('preserve existing attempt evidence; retry already prepared or completed')
    previous = json.loads((old / 'paranoid-full.json').read_text())
    if previous['state'] != 'finished' or previous['rc'] != -9 or sha(base / 'paranoid-full.json') != sha(old / 'paranoid-full.json'):
        raise ValueError('canonical receipt must still identify the preserved terminated attempt')
    if process_identity(previous['pid']) is not None or process_identity(17650) is not None:
        raise ValueError('old checker or wrapper PID is occupied; investigate before retry')
    observed = json.loads((old / 'paranoid-runtime-observation.json').read_text())
    checker = Path(observed['files'][0]['path'])
    if sha(checker) != CHECKER_SHA256:
        raise ValueError('checker differs from original controlled binary')
    guard_ready(guard, policy, run)
    out.mkdir()
    frozen = {row['path']: row['sha256'] for row in observed['files']}
    frozen.update({str(Path(__file__).resolve()): sha(Path(__file__)),
                   str(old / 'paranoid-full.json'): sha(old / 'paranoid-full.json')})
    save(out / 'status.json', {'state': 'preflight', 'updated': now(), 'accepted': False})
    env = os.environ.copy()
    env.update(LEAN_ABORT_ON_PANIC='1', LEAN_NUM_THREADS='1',
               LD_LIBRARY_PATH='/tmp/grh-tools/local/lib:/tmp/grh-lean-source/lean4-4.36.0/build/release/stage1/lib/lean')
    controls = []
    original_controls = json.loads((base / 'export-proof-controls.json').read_text())
    for name, path, expected in [('valid', Path('/tmp/grh-verify/comparator-smoke/Solution.export'), 0),
                                 ('invalid', Path('/tmp/grh-verify/paranoid-controls/AddFalse.ndjson'), 1)]:
        expected_hash = next(row['input_sha256'] for row in original_controls
                             if row['engine'] == 'paranoid' and row['name'] == name)
        if sha(path) != expected_hash:
            raise ValueError('proof-control input changed')
        command = [str(checker), '--from-export', str(path)]
        log = out / ('proof-control-' + name + '.log')
        with log.open('w') as stream:
            result = subprocess.run(command, env=env, stdout=stream, stderr=subprocess.STDOUT)
        if result.returncode != expected or (name == 'valid' and log.read_text() != ACCEPTANCE):
            raise ValueError('unexpected proof-control outcome')
        controls.append({'name': name, 'command': command, 'rc': result.returncode,
                         'expected_rc': expected, 'input_sha256': sha(path), 'log_sha256': sha(log)})
    save(out / 'proof-controls.json', {'checked_at': now(), 'accepted': True,
         'scope': 'Small fixture controls only.', 'checker_sha256': CHECKER_SHA256, 'controls': controls})
    solution = Path('/tmp/grh-verify/solution.ndjson')
    save(out / 'status.json', {'state': 'preflight_rehashing_export', 'updated': now(), 'accepted': False})
    entry = rehash_export(solution, *EXPECTED_INPUTS['solution.ndjson'])
    files = []
    for row in observed['files']:
        rehash_export(Path(row['path']), row['bytes'], row['sha256'])
        files.append(row)
    save(out / 'preflight.json', {'checked_at': now(), 'input': entry, 'files': files,
         'frozen_inputs': frozen, 'scope': 'Pre-launch integrity checks; no proof verdict.'})
    stable = 0
    while stable < 3:
        guard_status = guard_ready(guard, policy, run)
        measured = memory()
        stable = stable + 1 if measured['free_gib'] >= 192 else 0
        save(out / 'status.json', {'state': 'waiting_for_free_memory', 'updated': now(),
             'accepted': False, 'memory': measured, 'required_free_gib': 192, 'consecutive_observations': stable})
        if stable < 3:
            time.sleep(10)
    if any(sha(path) != digest for path, digest in frozen.items()):
        raise ValueError('frozen retry inputs changed')
    command = [str(checker), '--from-export', str(solution)]
    log = workspace / 'runs/parallel/paranoid-full.log'
    record = {'state': 'running', 'attempt': 2, 'started': now(), 'command': command,
              'checker_sha256': CHECKER_SHA256, 'lean_commit': previous['lean_commit'],
              'input': entry, 'log': log.name, 'LEAN_ABORT_ON_PANIC': '1', 'LEAN_NUM_THREADS': '1',
              'wrapper_pid': os.getpid(), 'guard_at_launch': guard_status, 'memory_at_launch': memory()}
    start = time.monotonic()
    observation_error = None
    with log.open('w') as stream:
        proc = subprocess.Popen(command, env=env, stdout=stream, stderr=subprocess.STDOUT)
        record['pid'] = proc.pid
        save(out / 'paranoid-full.json', record); save(base / 'paranoid-full.json', record)
        (base / 'paranoid-full.log').write_bytes(b'')
        try:
            time.sleep(1)
            libraries = loaded_libraries([proc.pid])
            if libraries != sorted(row['path'] for row in files[1:]):
                raise ValueError('mapped retry libraries differ from the rehashed baseline')
            observation = {'observed_at': now(), 'pid': proc.pid, 'process_identity': process_identity(proc.pid),
                'files': files, 'executable_matches_pre_run_controls': True, 'attempt': 2,
                'scope': 'All listed files hashed before launch; mapped-library identities observed immediately after launch. Rehash after exit before accepting.'}
            if observation['process_identity'] is None:
                raise ValueError('checker exited before runtime observation')
            save(out / 'paranoid-runtime-observation.json', observation)
            save(base / 'paranoid-runtime-observation.json', observation)
            save(out / 'status.json', {'state': 'running', 'updated': now(), 'pid': proc.pid,
                 'wrapper_pid': os.getpid(), 'accepted': False})
        except Exception as error:
            observation_error = str(error)
            save(out / 'status.json', {'state': 'running_without_valid_observation', 'updated': now(),
                 'pid': proc.pid, 'accepted': False, 'error': observation_error})
        print(json.dumps(record), flush=True)
        rc = proc.wait()
    current = solution.stat()
    record.update(state='finished', finished=now(), rc=rc, seconds=time.monotonic()-start,
          input_metadata_unchanged=(current.st_size, current.st_mtime_ns)==(entry['bytes'], entry['mtime_ns']),
          checker_unchanged=sha(checker)==CHECKER_SHA256,
          max_rss_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss, log_sha256=sha(log),
          runtime_observation_error=observation_error)
    for dest in (out, base):
        save(dest / 'paranoid-full.json', record)
        (dest / 'paranoid-full.log').write_bytes(log.read_bytes())
    save(out / 'status.json', {'state': 'finished', 'updated': now(), 'rc': rc,
         'accepted': False, 'note': 'Terminal receipt only; require the separate post-exit evidence audit.'})
    print(json.dumps(record), flush=True)
    return 0 if rc == 0 and record['input_metadata_unchanged'] and record['checker_unchanged'] and observation_error is None else 1


if __name__ == '__main__':
    raise SystemExit(main())
