#!/usr/bin/env python3
"""Validate the small guard-bound change before handing over scheduler ownership."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
import guard_source_memory as old
import guard_source_memory_v2 as new


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    old_path = ROOT / 'tools/guard_source_memory.py'
    new_path = ROOT / 'tools/guard_source_memory_v2.py'
    assert digest(old_path) == '911378e3f32e5179969c1cd985d8d8ba7b1d543f17fb84ee0899ac18e2d5db2c'
    expected = old_path.read_text().replace(
        '"""Gate new source workers using free pages; never signal existing workers.',
        '"""Gate new source workers using free pages; never signal existing workers.\n\n'
        'Version 2 permits launch batches up to four within the existing worker cap.')
    expected = expected.replace("policy['launch_batch'] > 2", "policy['launch_batch'] > 4")
    assert new_path.read_text() == expected
    policy = dict(jobs=32, check_jobs=16, launch_batch=4, memory_reserve_gib=200,
                  stop_free_gib=96, resume_free_gib=120, hold=False)
    cases = []
    for free, was_held, want_held in [(127, True, False), (105, False, False),
                                      (95, False, True), (119, True, True),
                                      (120, True, False)]:
        held, control = new.decide(policy, free, was_held)
        assert held == want_held
        assert control == dict(jobs=0 if held else 32, check_jobs=16,
                               launch_batch=4, memory_reserve_gib=200)
        old_held, old_control = old.decide(policy | {'launch_batch': 2}, free, was_held)
        assert old_held == held and old_control | {'launch_batch': 4} == control
        cases.append(dict(free_gib=free, previously_held=was_held, held=held, control=control))
    held, control = new.decide(policy | {'hold': True}, 200, False)
    assert held and control['jobs'] == 0
    invalid = [{'jobs': 65}, {'check_jobs': 33}, {'launch_batch': 5},
               {'launch_batch': 0}, {'stop_free_gib': 63},
               {'resume_free_gib': 96}, {'memory_reserve_gib': 159}, {'hold': 1}]
    for mutation in invalid:
        try:
            new.validate_policy(policy | mutation)
        except ValueError:
            pass
        else:
            raise AssertionError('invalid policy accepted: ' + repr(mutation))
    for free in [float('nan'), -1]:
        try:
            new.decide(policy, free, False)
        except ValueError:
            pass
        else:
            raise AssertionError('invalid free-memory observation accepted')
    result = dict(checked_at=datetime.now(timezone.utc).isoformat(), accepted=True,
                  scope='Scheduling controls only; no proof acceptance or OOM guarantee.',
                  old_guard_sha256=digest(old_path), guard_sha256=digest(new_path),
                  test_sha256=digest(Path(__file__)),
                  only_changes='Module docstring and maximum permitted launch batch from two to four.',
                  hysteresis_cases=cases, manual_hold_passed=True,
                  invalid_policies_rejected=len(invalid), invalid_memory_observations_rejected=2,
                  actual_memory_counters=new.memory())
    out = ROOT / 'verification/performance/free-page-guard-v2-controls.json'
    with out.open('x') as handle:
        json.dump(result, handle, indent=2)
        handle.write('\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
