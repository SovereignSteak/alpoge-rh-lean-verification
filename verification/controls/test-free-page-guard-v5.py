#!/usr/bin/env python3
"""Exercise middle-tier boundaries, legacy equivalence and manual holds offline."""
import ast
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
import guard_source_memory_v4 as old
import guard_source_memory_v5 as new


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    old_path = ROOT / 'tools/guard_source_memory_v4.py'
    new_path = ROOT / 'tools/guard_source_memory_v5.py'
    runner_path = ROOT / 'tools/verify_parallel.py'
    assert sha(old_path) == 'f53c89686417df11125bd7965a37515b8d1e29260f871ef499bebfb4d7ddaa5b'
    assert sha(runner_path) == '46d6b96e77c2dc0ff7a37dbe108e44a5266cae65559ef3bc1e661b3b735986e1'
    functions = lambda p: {n.name: n for n in ast.parse(p.read_text()).body if isinstance(n, ast.FunctionDef)}
    previous, current = functions(old_path), functions(new_path)
    for name in ('memory', 'main'):
        assert ast.dump(previous[name]) == ast.dump(current[name]), name
    prefix = previous['validate_policy'].body
    assert [ast.dump(n) for n in prefix] == [ast.dump(n) for n in current['validate_policy'].body[:len(prefix)]]
    assert [ast.dump(n) for n in previous['decide'].body[:4]] == [ast.dump(n) for n in current['decide'].body[:4]]
    assert ast.dump(previous['decide'].body[-1]) == ast.dump(current['decide'].body[-1])

    base = dict(jobs=20, check_jobs=12, launch_batch=4, memory_reserve_gib=200,
                stop_free_gib=94, resume_free_gib=112, hold=False,
                recovery_jobs=8, recovery_free_gib=102,
                small_recovery_jobs=2, small_recovery_free_gib=98)
    policy = base | dict(middle_recovery_jobs=4, middle_recovery_free_gib=100)
    cases = []
    for free, was_held, want_held, jobs, batch, mode in [
            (93.999, False, True, 0, 4, 'paused'),
            (94, True, True, 0, 4, 'paused'),
            (94, False, False, 20, 4, 'full'),
            (97.999, True, True, 0, 4, 'paused'),
            (98, True, True, 2, 1, 'small_recovery'),
            (99.999, True, True, 2, 1, 'small_recovery'),
            (100, True, True, 4, 1, 'middle_recovery'),
            (101.999, True, True, 4, 1, 'middle_recovery'),
            (102, True, True, 8, 4, 'recovery'),
            (111.999, True, True, 8, 4, 'recovery'),
            (112, True, False, 20, 4, 'full'),
            (100, False, False, 20, 4, 'full')]:
        held, control = new.decide(policy, free, was_held)
        assert (held, control['jobs'], control['launch_batch'], new.mode(policy, held, control, free)) == (want_held, jobs, batch, mode)
        assert control['check_jobs'] == (min(jobs, 12) if jobs else 12)
        assert control['memory_reserve_gib'] == 200
        cases.append(dict(free_gib=free, previously_held=was_held, held=held, control=control, mode=mode))
    manual_cases = 0
    for free in (0, 93, 94, 98, 99.999, 100, 101.999, 102, 112, 200):
        for was_held in (False, True):
            held, control = new.decide(policy | {'hold': True}, free, was_held)
            assert held and control['jobs'] == 0 and control['launch_batch'] == 4
            assert new.mode(policy | {'hold': True}, held, control, free) == 'manual_hold'
            manual_cases += 1
    assert new.decide(policy | {'check_jobs': 1}, 100, True)[1] == dict(jobs=4, check_jobs=1, launch_batch=1, memory_reserve_gib=200)
    assert new.decide(policy | {'middle_recovery_jobs': 3}, 100, True)[1]['jobs'] == 3
    assert new.decide(policy | {'small_recovery_jobs': 0}, 99, True)[1]['jobs'] == 0
    assert new.decide(policy | {'small_recovery_jobs': 0}, 100, True)[1]['jobs'] == 4

    variants = [base,
                base | dict(jobs=32, check_jobs=16, launch_batch=2, stop_free_gib=96,
                            small_recovery_free_gib=108, recovery_free_gib=112, resume_free_gib=128),
                base | dict(jobs=4, check_jobs=2, launch_batch=1, recovery_jobs=2,
                            stop_free_gib=88, small_recovery_free_gib=94, recovery_free_gib=100),
                base | dict(jobs=1, check_jobs=1, launch_batch=1, recovery_jobs=1,
                            small_recovery_jobs=1, stop_free_gib=64,
                            small_recovery_free_gib=72, recovery_free_gib=80, resume_free_gib=88)]
    equivalence = dict(omitted_middle_tier=0, disabled_middle_tier=0, all_recovery_disabled=0)
    for variant in variants:
        stop, small, recovery, resume = (variant[k] for k in ('stop_free_gib', 'small_recovery_free_gib', 'recovery_free_gib', 'resume_free_gib'))
        observations = sorted({0, stop-.01, stop, small-.01, small, stop+5.99, stop+6,
                               recovery-.01, recovery, recovery+.01, resume-.01, resume, resume+.01, 200})
        for free in observations:
            for was_held in (False, True):
                for hold in (False, True):
                    prior = variant | {'hold': hold}
                    for label, candidate in [('omitted_middle_tier', prior),
                                             ('disabled_middle_tier', prior | {'middle_recovery_jobs': 0})]:
                        expected = old.decide(prior, free, was_held)
                        actual = new.decide(candidate, free, was_held)
                        assert actual == expected
                        assert new.mode(candidate, *actual, free) == old.mode(prior, *expected, free)
                        equivalence[label] += 1
    for free in (0, 93.99, 94, 97.99, 98, 99.99, 100, 101.99, 102, 111.99, 112, 200):
        for was_held in (False, True):
            for hold in (False, True):
                prior = base | dict(recovery_jobs=0, hold=hold)
                candidate = policy | dict(recovery_jobs=0, hold=hold)
                expected, actual = old.decide(prior, free, was_held), new.decide(candidate, free, was_held)
                assert actual == expected
                assert new.mode(candidate, *actual, free) == old.mode(prior, *expected, free)
                equivalence['all_recovery_disabled'] += 1

    invalid = [dict(middle_recovery_jobs=5), dict(middle_recovery_jobs=-1),
               dict(middle_recovery_jobs=True), dict(middle_recovery_jobs=4.0), dict(middle_recovery_jobs=None),
               dict(middle_recovery_jobs=1), dict(recovery_jobs=3),
               dict(jobs=3, check_jobs=3, recovery_jobs=3),
               dict(middle_recovery_free_gib=99.999), dict(middle_recovery_free_gib=102),
               dict(middle_recovery_free_gib=float('nan')), dict(middle_recovery_free_gib=float('inf')),
               dict(middle_recovery_free_gib='100'), dict(middle_recovery_free_gib=True),
               dict(small_recovery_free_gib=100), dict(launch_batch=5), dict(jobs=65), dict(check_jobs=21)]
    for mutation in invalid:
        try:
            new.validate_policy(policy | mutation)
        except ValueError:
            pass
        else:
            raise AssertionError('invalid policy accepted: ' + repr(mutation))
    for free in (-1, float('nan'), float('inf')):
        try:
            new.decide(policy, free, True)
        except ValueError:
            pass
        else:
            raise AssertionError('invalid memory observation accepted')

    held, trajectory = True, []
    for free, jobs, mode in [(99, 2, 'small_recovery'), (100, 4, 'middle_recovery'),
                             (99.9, 2, 'small_recovery'), (97.9, 0, 'paused'),
                             (101, 4, 'middle_recovery'), (102, 8, 'recovery'),
                             (112, 20, 'full'), (95, 20, 'full'), (93, 0, 'paused'),
                             (98, 2, 'small_recovery'), (100, 4, 'middle_recovery')]:
        held, control = new.decide(policy, free, held)
        assert (control['jobs'], new.mode(policy, held, control, free)) == (jobs, mode)
        trajectory.append(dict(free_gib=free, held=held, control=control, mode=mode))
    result = dict(checked_at=datetime.now(timezone.utc).isoformat(), accepted=True,
                  scope='Scheduling controls only; no live performance or proof-acceptance claim, and no OOM guarantee.',
                  previous_guard_sha256=sha(old_path), guard_sha256=sha(new_path),
                  test_sha256=sha(Path(__file__)), source_scheduler_sha256=sha(runner_path),
                  memory_and_ownership_loop_unchanged=True, original_policy_validation_retained=True,
                  original_hysteresis_retained=True, candidate_policy=policy,
                  admission_cases=cases, manual_hold_cases=manual_cases,
                  equivalence_cases=equivalence, invalid_policies_rejected=len(invalid),
                  invalid_observations_rejected=3, trajectory=trajectory,
                  actual_memory_counters=new.memory())
    with (ROOT / 'verification/performance/free-page-guard-v5-controls.json').open('x') as handle:
        json.dump(result, handle, indent=2)
        handle.write('\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ('admission_cases', 'trajectory')}, indent=2))


if __name__ == '__main__':
    main()
