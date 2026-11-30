#!/usr/bin/env python3
"""Check a two-GiB policy shift against the frozen V4 guard; no live writes."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

REPORT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPORT / 'tools'))
import guard_source_memory_v4 as guard


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    guard_path = REPORT / 'tools/guard_source_memory_v4.py'
    runner_path = REPORT / 'tools/verify_parallel.py'
    assert sha(guard_path) == 'f53c89686417df11125bd7965a37515b8d1e29260f871ef499bebfb4d7ddaa5b'
    assert sha(runner_path) == '46d6b96e77c2dc0ff7a37dbe108e44a5266cae65559ef3bc1e661b3b735986e1'
    previous = dict(jobs=20, check_jobs=12, launch_batch=4, memory_reserve_gib=200,
                    stop_free_gib=96, resume_free_gib=112, hold=False,
                    recovery_jobs=8, recovery_free_gib=104,
                    small_recovery_jobs=2, small_recovery_free_gib=100)
    candidate = previous | dict(stop_free_gib=94, recovery_free_gib=102,
                                small_recovery_free_gib=98)
    changed = {key: [previous[key], candidate[key]] for key in previous
               if previous[key] != candidate[key]}
    assert changed == dict(stop_free_gib=[96, 94], recovery_free_gib=[104, 102],
                           small_recovery_free_gib=[100, 98])
    guard.validate_policy(candidate)
    cases = []
    for free, was_held, want_held, jobs, checks, batch, mode in [
            (93.999, False, True, 0, 12, 4, 'paused'),
            (94, True, True, 0, 12, 4, 'paused'),
            (94, False, False, 20, 12, 4, 'full'),
            (96, False, False, 20, 12, 4, 'full'),
            (97.999, True, True, 0, 12, 4, 'paused'),
            (98, True, True, 2, 2, 1, 'small_recovery'),
            (101.999, True, True, 2, 2, 1, 'small_recovery'),
            (102, True, True, 8, 8, 4, 'recovery'),
            (111.999, True, True, 8, 8, 4, 'recovery'),
            (112, True, False, 20, 12, 4, 'full')]:
        held, control = guard.decide(candidate, free, was_held)
        assert (held, control['jobs'], control['check_jobs'], control['launch_batch'],
                guard.mode(candidate, held, control, free)) == (
                    want_held, jobs, checks, batch, mode)
        assert control['memory_reserve_gib'] == 200
        cases.append(dict(free_gib=free, previously_held=was_held, held=held,
                          control=control, mode=mode))
    manual_cases = 0
    for free in (0, 93.999, 94, 98, 102, 112, 200):
        for was_held in (False, True):
            policy = candidate | {'hold': True}
            held, control = guard.decide(policy, free, was_held)
            assert held and control['jobs'] == 0
            assert guard.mode(policy, held, control, free) == 'manual_hold'
            manual_cases += 1
    held = True
    trajectory = []
    for free, expected in [(110, 8), (101, 2), (97, 0), (98, 2),
                           (102, 8), (112, 20), (95, 20), (93, 0), (100, 2)]:
        held, control = guard.decide(candidate, free, held)
        assert control['jobs'] == expected
        trajectory.append(dict(free_gib=free, held=held, control=control))
    result = dict(checked_at=datetime.now(timezone.utc).isoformat(), accepted=True,
                  scope='Scheduling-policy controls only; no proof verdict, live speedup, or memory-safety guarantee.',
                  previous_policy=previous, candidate_policy=candidate, changed_fields=changed,
                  guard_sha256=sha(guard_path), runner_sha256=sha(runner_path),
                  test_sha256=sha(Path(__file__)), admission_cases=cases,
                  manual_hold_cases=manual_cases, trajectory=trajectory,
                  live_trial_max_seconds=300, trial_early_restore_below_free_gib=84,
                  restore_previous_policy_at_trial_end=True,
                  actual_memory_counters=guard.memory())
    out = REPORT / 'verification/performance/threshold-94-controls.json'
    with out.open('x') as handle:
        json.dump(result, handle, indent=2)
        handle.write('\n')
    print(json.dumps({k: v for k, v in result.items() if k not in (
        'admission_cases', 'trajectory')}, indent=2))


if __name__ == '__main__':
    main()
