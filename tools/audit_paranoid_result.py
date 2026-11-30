#!/usr/bin/env python3
"""Observe an identified paranoid replay and verify its post-exit evidence.

This reader never starts, stops, or changes a verifier. The pinned observation
records when its runtime hashes and mappings were captured.
"""
import argparse
import datetime
import json
from pathlib import Path
import shlex
import subprocess
import time

from audit_comparator_result import EXPECTED_INPUTS, now, process_identity, rehash_export, save, sha

CHECKER_SHA256 = 'e467b4f90bc757d8f1cfeea3cd0a6ca588ca6924fa33e936df4c5c9138b2c726'
OBSERVATION_SHA256 = '6f9561cb495953f65dc7a2bd67f3fd10527c43e79c02801db1a78abbb94c5d17'
ACCEPTANCE = 'Lean default kernel accepts the solution\n'
SCOPE = ('Terminal result and post-exit integrity audit of an identified unsandboxed '
         'Lean 4.36.0 paranoid replay of the published export. Statement binding, '
         'fresh source reproduction, and module replay are separate checks. '
         'See the pinned runtime observation for measurement timing.')


def validate_terminal(receipt, observation, log, solution):
    if receipt.get('state') != 'finished' or receipt.get('rc') != 0:
        raise ValueError('paranoid replay has no successful terminal receipt')
    if receipt.get('input_metadata_unchanged') is not True or receipt.get('checker_unchanged') is not True:
        raise ValueError('paranoid wrapper reports changed inputs')
    if receipt['pid'] != observation['pid']:
        raise ValueError('terminal receipt belongs to a different process')
    checker = observation['files'][0]
    if checker['sha256'] != CHECKER_SHA256 or receipt['checker_sha256'] != CHECKER_SHA256:
        raise ValueError('paranoid checker differs from the controlled executable')
    if receipt['command'] != [checker['path'], '--from-export', str(solution)]:
        raise ValueError('unexpected paranoid replay command')
    entry = receipt['input']
    if entry['file'] != 'solution.ndjson' or (entry['bytes'], entry['sha256']) != EXPECTED_INPUTS['solution.ndjson']:
        raise ValueError('terminal receipt refers to a different proof export')
    if log != ACCEPTANCE:
        raise ValueError('missing, repeated, or unexpected paranoid acceptance transcript')
    start = datetime.datetime.fromisoformat(receipt['started'])
    observed = datetime.datetime.fromisoformat(observation['observed_at'])
    end = datetime.datetime.fromisoformat(receipt['finished'])
    if not start <= observed <= end <= datetime.datetime.now(datetime.timezone.utc):
        raise ValueError('terminal timestamps do not cover the runtime observation')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verification-dir', type=Path, required=True)
    parser.add_argument('--solution', type=Path, required=True)
    parser.add_argument('--wrapper', type=Path, required=True)
    parser.add_argument('--parent-pid', type=int, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--observation-sha256', default=OBSERVATION_SHA256,
                        help='pin a new attempt explicitly; default identifies the original attempt')
    parser.add_argument('--wait', action='store_true')
    args = parser.parse_args()
    base, out, solution = args.verification_dir.resolve(), args.output_dir.resolve(), args.solution.resolve()
    observation_path = base / 'paranoid-runtime-observation.json'
    receipt_path, log_path = base / 'paranoid-full.json', base / 'paranoid-full.log'
    final_path = base / 'paranoid-runtime-final.json'
    if out.exists() or final_path.exists():
        raise ValueError('preserve existing evidence; use a new output directory')
    if sha(observation_path) != args.observation_sha256:
        raise ValueError('runtime observation differs from the recorded evidence')
    observation = json.loads(observation_path.read_text())
    initial_receipt = json.loads(receipt_path.read_text())
    if initial_receipt['state'] != 'running' or initial_receipt['pid'] != observation['pid']:
        raise ValueError('start this observer while the original replay is running')
    kernel_pid = observation['pid']
    observed = {str(pid): process_identity(pid) for pid in [kernel_pid, args.parent_pid]}
    if observed[str(kernel_pid)] != observation['process_identity'] or observed[str(args.parent_pid)] is None:
        raise ValueError('the original replay and wrapper are not both live')
    command = subprocess.check_output(['ps', '-p', str(args.parent_pid), '-o', 'command='], text=True).strip()
    command_parts = shlex.split(command)
    if len(command_parts) < 2 or Path(command_parts[1]).resolve() != args.wrapper.resolve():
        raise ValueError('parent PID is not running the expected wrapper')
    parent = subprocess.check_output(['ps', '-p', str(kernel_pid), '-o', 'ppid='], text=True).strip()
    if int(parent) != args.parent_pid:
        raise ValueError('wrapper is not the observed kernel parent')
    checker = observation['files'][0]
    if initial_receipt['command'] != [checker['path'], '--from-export', str(solution)]:
        raise ValueError('initial replay command differs')
    kernel_command = subprocess.check_output(['ps', '-p', str(kernel_pid), '-o', 'command='], text=True).strip()
    # FreeBSD ps appends the process name when it differs from the argument name.
    display_suffix = '(' + observation['process_identity'].split()[-1] + ')'
    if kernel_command.split() not in [initial_receipt['command'], initial_receipt['command'] + [display_suffix]]:
        raise ValueError('live kernel command differs from its receipt')
    if checker['sha256'] != CHECKER_SHA256 or initial_receipt['checker_sha256'] != CHECKER_SHA256:
        raise ValueError('checker differs from the recorded controls')
    frozen = {row['path']: row['sha256'] for row in observation['files']}
    if len(frozen) != len(observation['files']) or len(frozen) != 13:
        raise ValueError('runtime file inventory is incomplete or contains duplicates')
    helper = Path(__file__).resolve().with_name('audit_comparator_result.py')
    frozen.update({str(p): sha(p) for p in [Path(__file__).resolve(), helper,
                                         args.wrapper.resolve(), observation_path]})
    if any(sha(path) != digest for path, digest in frozen.items()):
        raise ValueError('runtime files changed since their observation')
    out.mkdir(parents=True)
    identity = {'observer_started': now(), 'scope': SCOPE,
                'process_identities_at_observer_start': observed, 'wrapper_command': command,
                'kernel_command': kernel_command,
                'frozen_inputs': frozen, 'initial_receipt': initial_receipt}
    save(out / 'identity.json', identity)
    try:
        while True:
            live = [pid for pid, original in observed.items() if process_identity(int(pid)) == original]
            if not live:
                break
            save(out / 'status.json', {'state': 'waiting', 'updated': now(),
                                      'live_original_pids': live, 'accepted': False})
            if not args.wait:
                print('Original paranoid replay is still live; no terminal result recorded.', flush=True)
                return 1
            time.sleep(30)
        receipt_bytes, log_bytes = receipt_path.read_bytes(), log_path.read_bytes()
        receipt = json.loads(receipt_bytes)
        validate_terminal(receipt, observation, log_bytes.decode(), solution)
        if sha(log_path) != receipt['log_sha256']:
            raise ValueError('terminal log hash differs from wrapper receipt')
        save(out / 'status.json', {'state': 'rehashing_export', 'updated': now(), 'accepted': False})
        export = rehash_export(solution, *EXPECTED_INPUTS['solution.ndjson'])
        files = []
        for row in observation['files']:
            checked = rehash_export(Path(row['path']), row['bytes'], row['sha256'])
            files.append({'path': row['path'], 'sha256': checked['sha256'], 'bytes': checked['bytes']})
        if any(sha(path) != digest for path, digest in frozen.items()):
            raise ValueError('audit inputs changed while waiting or hashing')
        if receipt_path.read_bytes() != receipt_bytes or log_path.read_bytes() != log_bytes:
            raise ValueError('terminal evidence changed during the audit')
        result = {'checked_at': now(), 'accepted': True, 'scope': SCOPE,
                  'observation_sha256': sha(observation_path),
                  'terminal_receipt_sha256': sha(receipt_path), 'log_sha256': sha(log_path),
                  'files': files, 'solution_sha256': export['sha256'], 'solution': export,
                  'observer_identity_sha256': sha(out / 'identity.json'),
                  'frozen_inputs_unchanged': True}
        save(out / 'result.json', result)
        save(final_path, result)
        save(out / 'status.json', {'state': 'finished', 'updated': now(), 'accepted': True})
        print(json.dumps(result), flush=True)
        return 0
    except Exception as error:
        failure = {'state': 'stopped', 'accepted': False, 'updated': now(), 'error': str(error), 'scope': SCOPE}
        save(out / 'status.json', failure)
        save(out / 'result.json', failure)
        print(json.dumps(failure), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
