#!/usr/bin/env python3
"""Check recovery admission and preserve the existing guard's ownership logic."""
import ast
import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
import guard_source_memory_v2 as old
import guard_source_memory_v3 as new


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RemoveModeFields(ast.NodeTransformer):
    def visit_Dict(self, node):
        self.generic_visit(node)
        pairs = [(k, v) for k, v in zip(node.keys, node.values)
                 if not (isinstance(k, ast.Constant) and k.value == 'mode')]
        node.keys = [k for k, _ in pairs]
        node.values = [v for _, v in pairs]
        return node


def main():
    old_path = ROOT / 'tools/guard_source_memory_v2.py'
    new_path = ROOT / 'tools/guard_source_memory_v3.py'
    assert sha(old_path) == 'fd94858ef077bd33a8a74d4a4a66302550eee180d186bd21a335bd617082d064'
    old_ast = ast.parse(old_path.read_text())
    new_ast = ast.parse(new_path.read_text())
    old_funcs = {n.name: n for n in old_ast.body if isinstance(n, ast.FunctionDef)}
    new_funcs = {n.name: n for n in new_ast.body if isinstance(n, ast.FunctionDef)}
    assert ast.dump(old_funcs['memory']) == ast.dump(new_funcs['memory'])
    normalized = RemoveModeFields().visit(copy.deepcopy(new_funcs['main']))
    assert ast.dump(old_funcs['main']) == ast.dump(normalized)
    old_validation = old_funcs['validate_policy'].body
    assert [ast.dump(n) for n in old_validation] == [
        ast.dump(n) for n in new_funcs['validate_policy'].body[:len(old_validation)]]

    base = dict(jobs=20, check_jobs=12, launch_batch=4, memory_reserve_gib=200,
                stop_free_gib=96, resume_free_gib=112, hold=False)
    policy = base | dict(recovery_jobs=8, recovery_free_gib=104)
    cases = []
    for free, was_held, want_held, jobs, mode in [
            (130, True, False, 20, 'full'),
            (95, False, True, 0, 'paused'),
            (103.9, True, True, 0, 'paused'),
            (104, True, True, 8, 'recovery'),
            (111.9, True, True, 8, 'recovery'),
            (112, True, False, 20, 'full'),
            (104, False, False, 20, 'full')]:
        held, control = new.decide(policy, free, was_held)
        assert (held, control['jobs'], new.mode(policy, held, control)) == (want_held, jobs, mode)
        assert control['check_jobs'] == (8 if mode == 'recovery' else 12)
        assert control['memory_reserve_gib'] == 200 and control['launch_batch'] == 4
        cases.append(dict(free_gib=free, previously_held=was_held, held=held,
                          mode=mode, control=control))
    manual = policy | {'hold': True}
    for free in (95, 105, 200):
        held, control = new.decide(manual, free, False)
        assert held and control['jobs'] == 0 and new.mode(manual, held, control) == 'manual_hold'

    equivalence_cases = 0
    for free in (0, 63, 95.9, 96, 103, 104, 111.9, 112, 200):
        for was_held in (False, True):
            for hold in (False, True):
                assert new.decide(policy | {'recovery_jobs': 0, 'hold': hold}, free, was_held) == \
                       old.decide(base | {'hold': hold}, free, was_held)
                equivalence_cases += 1

    invalid = [{'recovery_jobs': 9}, {'recovery_jobs': -1}, {'recovery_jobs': True},
               {'recovery_jobs': 8.0}, {'jobs': 4, 'check_jobs': 4},
               {'recovery_free_gib': 103}, {'recovery_free_gib': 112},
               {'recovery_free_gib': float('nan')}, {'recovery_free_gib': float('inf')},
               {'launch_batch': 5}, {'jobs': 65}, {'check_jobs': 21}]
    for mutation in invalid:
        try:
            new.validate_policy(policy | mutation)
        except ValueError:
            pass
        else:
            raise AssertionError('invalid policy accepted: ' + repr(mutation))
    held = True
    trajectory = []
    for free in (130, 95, 101, 105, 103, 107, 114, 109, 95, 108):
        held, control = new.decide(policy, free, held)
        assert 0 <= control['jobs'] <= 20
        if free < 104 and held:
            assert control['jobs'] == 0
        trajectory.append(dict(free_gib=free, held=held, mode=new.mode(policy, held, control),
                               jobs=control['jobs']))
    result = dict(checked_at=datetime.now(timezone.utc).isoformat(), accepted=True,
                  scope='Scheduling controls only; no proof acceptance or OOM guarantee.',
                  previous_guard_sha256=sha(old_path), guard_sha256=sha(new_path),
                  test_sha256=sha(Path(__file__)),
                  existing_memory_and_ownership_loop_unchanged=True,
                  original_policy_validation_retained=True,
                  recovery_cases=cases, manual_hold_cases=3,
                  disabled_recovery_equivalence_cases=equivalence_cases,
                  invalid_policies_rejected=len(invalid), trajectory=trajectory,
                  actual_memory_counters=new.memory())
    out = ROOT / 'verification/performance/free-page-guard-v3-controls.json'
    with out.open('x') as handle:
        json.dump(result, handle, indent=2)
        handle.write('\n')
    print(json.dumps({k: v for k, v in result.items() if k not in ('recovery_cases', 'trajectory')}, indent=2))


if __name__ == '__main__':
    main()
