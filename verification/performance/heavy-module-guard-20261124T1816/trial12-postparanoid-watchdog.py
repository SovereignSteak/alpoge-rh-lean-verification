#!/usr/local/bin/python3.12
"""Observe a twelve-worker source trial and restore the eleven-worker policy if it leaves the safe envelope."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path('/home/jake/codex/grh')
sys.path.insert(0, str(ROOT / 'alpoge-rh-lean-verification/tools'))
from guard_source_memory_v5 import memory
from audit_comparator_result import process_identity


def sha(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backup', type=Path, required=True)
    parser.add_argument('--expected-trial-sha256', required=True)
    parser.add_argument('--log', type=Path, required=True)
    parser.add_argument('--result', type=Path, required=True)
    parser.add_argument('--seconds', type=int, default=360)
    args = parser.parse_args()
    policy = ROOT / 'runs/parallel/memory-guard-policy.json'
    source = ROOT / 'runs/parallel/full/status.json'
    guard = ROOT / 'alpoge-rh-lean-verification/verification/performance/free-page-guard-v5/status.json'
    backup_bytes = args.backup.read_bytes()
    expected_sha = args.expected_trial_sha256
    assert sha(policy.read_bytes()) == expected_sha
    assert json.loads(backup_bytes)['jobs'] == 11
    assert json.loads(policy.read_bytes())['jobs'] == 12
    source_identity = process_identity(17368)
    guard_identity = process_identity(65893)
    assert source_identity and guard_identity
    assert not args.log.exists() and not args.result.exists()
    started = time.monotonic()
    minimum = float('inf')
    reason = None
    samples = 0
    while time.monotonic() - started < args.seconds:
        obs = memory()
        s = json.loads(source.read_text())
        g = json.loads(guard.read_text())
        minimum = min(minimum, obs['free_gib'])
        samples += 1
        if obs['free_gib'] < 190:
            reason = 'free_below_190'
        elif g['mode'] != 'full' or g['held'] or g['control']['jobs'] != 12:
            reason = 'guard_left_full_twelve'
        elif s['counts']['lean4lean_fail'] > 48:
            reason = 'new_replay_failure'
        elif s['state'] != 'running' or s['pid'] != 17368:
            reason = 'source_state_or_pid_changed'
        elif process_identity(17368) != source_identity or process_identity(65893) != guard_identity:
            reason = 'process_identity_changed'
        if samples == 1 or samples % 5 == 0 or reason:
            row = {'time': now(), 'free_gib': obs['free_gib'], 'guard_mode': g['mode'],
                   'guard_jobs': g['control']['jobs'], 'source_workers': len(s.get('running', [])),
                   'counts': s['counts'], 'reason': reason}
            with args.log.open('a') as f:
                f.write(json.dumps(row) + '\n')
                f.flush()
        if reason:
            if sha(policy.read_bytes()) == expected_sha:
                temp = policy.with_name(policy.name + '.trial12-revert.tmp')
                temp.write_bytes(backup_bytes)
                os.replace(temp, policy)
            break
        time.sleep(2)
    result = {'time': now(), 'seconds': time.monotonic() - started, 'samples': samples,
              'minimum_observed_free_gib': minimum, 'revert_reason': reason,
              'policy_sha256': sha(policy.read_bytes()),
              'source_identity_matched': process_identity(17368) == source_identity,
              'guard_identity_matched': process_identity(65893) == guard_identity}
    args.result.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
