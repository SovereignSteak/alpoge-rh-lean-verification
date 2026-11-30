#!/usr/bin/env python3
"""Check the optional two-worker recovery tier without touching the live run."""
import ast
import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
import guard_source_memory_v3 as old
import guard_source_memory_v4 as new


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RemoveModeObservation(ast.NodeTransformer):
    def __init__(self):
        self.changed = 0

    def visit_Call(self, node):
        self.generic_visit(node)
        if isinstance(node.func, ast.Name) and node.func.id == 'mode':
            assert len(node.args) == 4 and not node.keywords
            assert ast.dump(node.args[-1]) == ast.dump(ast.parse("observed['free_gib']", mode='eval').body)
            node.args.pop()
            self.changed += 1
        return node


def main():
    old_path = ROOT / 'tools/guard_source_memory_v3.py'
    new_path = ROOT / 'tools/guard_source_memory_v4.py'
    runner_path = ROOT / 'tools/verify_parallel.py'
    assert sha(old_path) == '2c729528b99b0adc20e11851f2e6b4063269567f42a288f4a0ebbdabc1805e52'
    assert sha(runner_path) == '46d6b96e77c2dc0ff7a37dbe108e44a5266cae65559ef3bc1e661b3b735986e1'
    old_funcs = {n.name: n for n in ast.parse(old_path.read_text()).body if isinstance(n, ast.FunctionDef)}
    new_funcs = {n.name: n for n in ast.parse(new_path.read_text()).body if isinstance(n, ast.FunctionDef)}
    assert ast.dump(old_funcs['memory']) == ast.dump(new_funcs['memory'])
    normalizer = RemoveModeObservation()
    normalized = normalizer.visit(copy.deepcopy(new_funcs['main']))
    assert normalizer.changed == 2
    assert ast.dump(old_funcs['main']) == ast.dump(normalized)
    old_validation = old_funcs['validate_policy'].body
    assert [ast.dump(n) for n in old_validation] == [
        ast.dump(n) for n in new_funcs['validate_policy'].body[:len(old_validation)]]
    assert [ast.dump(n) for n in old_funcs['decide'].body[:4]] == [
        ast.dump(n) for n in new_funcs['decide'].body[:4]]
    assert ast.dump(old_funcs['decide'].body[-1]) == ast.dump(new_funcs['decide'].body[-1])

    base = dict(jobs=20, check_jobs=12, launch_batch=4, memory_reserve_gib=200,
                stop_free_gib=96, resume_free_gib=112, hold=False,
                recovery_jobs=8, recovery_free_gib=104)
    policy = base | dict(small_recovery_jobs=2, small_recovery_free_gib=100)
    cases = []
    for free, was_held, want_held, jobs, batch, mode in [
            (130, True, False, 20, 4, 'full'),
            (95.999, False, True, 0, 4, 'paused'),
            (96, True, True, 0, 4, 'paused'),
            (99.999, True, True, 0, 4, 'paused'),
            (100, True, True, 2, 1, 'small_recovery'),
            (103.999, True, True, 2, 1, 'small_recovery'),
            (104, True, True, 8, 4, 'recovery'),
            (111.999, True, True, 8, 4, 'recovery'),
            (112, True, False, 20, 4, 'full'),
            (100, False, False, 20, 4, 'full')]:
        held, control = new.decide(policy, free, was_held)
        assert (held, control['jobs'], control['launch_batch'], new.mode(policy, held, control, free)) == \
               (want_held, jobs, batch, mode)
        expected_checks = 2 if mode == 'small_recovery' else 8 if mode == 'recovery' else 12
        assert control['check_jobs'] == expected_checks and control['memory_reserve_gib'] == 200
        cases.append(dict(free_gib=free, previously_held=was_held, held=held, mode=mode, control=control))

    manual_cases = 0
    for free in (0, 95, 100, 103.9, 104, 112, 200):
        for was_held in (False, True):
            manual = policy | {'hold': True}
            held, control = new.decide(manual, free, was_held)
            assert held and control['jobs'] == 0 and control['launch_batch'] == 4
            assert new.mode(manual, held, control, free) == 'manual_hold'
            manual_cases += 1
    held, control = new.decide(policy | {'check_jobs': 1}, 102, True)
    assert control == dict(jobs=2, check_jobs=1, memory_reserve_gib=200, launch_batch=1)
    held, control = new.decide(policy | {'small_recovery_jobs': 1}, 102, True)
    assert control == dict(jobs=1, check_jobs=1, memory_reserve_gib=200, launch_batch=1)

    variants = [base,
                base | dict(jobs=32, check_jobs=16, launch_batch=2, recovery_jobs=4,
                            recovery_free_gib=112, resume_free_gib=128),
                base | dict(jobs=4, check_jobs=2, launch_batch=1, recovery_jobs=2,
                            stop_free_gib=88, recovery_free_gib=100),
                base | dict(jobs=1, check_jobs=1, launch_batch=1, recovery_jobs=1,
                            stop_free_gib=64, recovery_free_gib=80, resume_free_gib=88)]
    equivalence = {'omitted_small_tier': 0, 'disabled_small_tier': 0, 'all_recovery_disabled': 0}
    for variant in variants:
        stop, recovery, resume = (variant[k] for k in ('stop_free_gib', 'recovery_free_gib', 'resume_free_gib'))
        observations = sorted({0, 63, stop - .01, stop, stop + 3.99, stop + 4,
                               recovery - .01, recovery, recovery + .01,
                               resume - .01, resume, resume + .01, 200})
        for free in observations:
            for was_held in (False, True):
                for hold in (False, True):
                    previous = variant | {'hold': hold}
                    for label, candidate in [
                            ('omitted_small_tier', previous),
                            ('disabled_small_tier', previous | dict(small_recovery_jobs=0,
                                                                  small_recovery_free_gib=stop + 4))]:
                        expected = old.decide(previous, free, was_held)
                        actual = new.decide(candidate, free, was_held)
                        assert actual == expected
                        assert new.mode(candidate, *actual, free) == old.mode(previous, *expected)
                        equivalence[label] += 1
    for free in (0, 63, 95.999, 96, 99.999, 100, 103.999, 104, 111.999, 112, 200):
        for was_held in (False, True):
            for hold in (False, True):
                previous = base | dict(recovery_jobs=0, hold=hold)
                candidate = policy | dict(recovery_jobs=0, hold=hold)
                expected = old.decide(previous, free, was_held)
                actual = new.decide(candidate, free, was_held)
                assert actual == expected
                assert new.mode(candidate, *actual, free) == old.mode(previous, *expected)
                equivalence['all_recovery_disabled'] += 1

    invalid = [dict(small_recovery_jobs=3), dict(small_recovery_jobs=-1),
               dict(small_recovery_jobs=True), dict(small_recovery_jobs=2.0),
               dict(small_recovery_jobs=None), dict(recovery_jobs=1),
               dict(jobs=1, check_jobs=1, recovery_jobs=1),
               dict(small_recovery_free_gib=99.999), dict(small_recovery_free_gib=104),
               dict(small_recovery_free_gib=float('nan')), dict(small_recovery_free_gib=float('inf')),
               dict(small_recovery_free_gib='100'), dict(small_recovery_free_gib=True),
               dict(launch_batch=5), dict(jobs=65), dict(check_jobs=21)]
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
            raise AssertionError('invalid observation accepted')

    held = True
    trajectory = []
    for free, want_jobs, want_mode in [
            (130, 20, 'full'), (95, 0, 'paused'), (99.99, 0, 'paused'),
            (100, 2, 'small_recovery'), (103.99, 2, 'small_recovery'),
            (104, 8, 'recovery'), (103.99, 2, 'small_recovery'),
            (99.99, 0, 'paused'), (105, 8, 'recovery'), (112, 20, 'full'),
            (108, 20, 'full'), (95, 0, 'paused'), (102, 2, 'small_recovery'), (94, 0, 'paused')]:
        held, control = new.decide(policy, free, held)
        actual_mode = new.mode(policy, held, control, free)
        assert (control['jobs'], actual_mode) == (want_jobs, want_mode)
        assert control['memory_reserve_gib'] == 200
        if actual_mode == 'small_recovery':
            assert control['jobs'] <= 2 and control['check_jobs'] <= 2 and control['launch_batch'] == 1
        trajectory.append(dict(free_gib=free, held=held, mode=actual_mode, control=control))

    result = dict(checked_at=datetime.now(timezone.utc).isoformat(), accepted=True,
                  scope='Scheduling controls only; no proof acceptance, live performance claim, or OOM guarantee.',
                  previous_guard_sha256=sha(old_path), guard_sha256=sha(new_path),
                  test_sha256=sha(Path(__file__)), source_scheduler_sha256=sha(runner_path),
                  memory_and_ownership_loop_unchanged=True,
                  original_policy_validation_retained=True, original_hysteresis_retained=True,
                  admission_cases=cases, manual_hold_cases=manual_cases,
                  equivalence_cases=equivalence, invalid_policies_rejected=len(invalid),
                  invalid_observations_rejected=3, trajectory=trajectory,
                  actual_memory_counters=new.memory())
    out = ROOT / 'verification/performance/free-page-guard-v4-controls.json'
    with out.open('x') as handle:
        json.dump(result, handle, indent=2)
        handle.write('\n')
    print(json.dumps({k: v for k, v in result.items() if k not in ('admission_cases', 'trajectory')}, indent=2))


if __name__ == '__main__':
    main()
