#!/usr/bin/env python3
"""Check the bounded peak-cap trial without changing policy or proof processes."""
import ast
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

REPORT = Path(__file__).resolve().parents[2]
ROOT = REPORT.parent
sys.path.insert(0, str(REPORT / 'tools'))
from guard_source_memory_v5 import decide, mode, validate_policy


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    perf = REPORT / 'verification/performance'
    base_path = perf / 'free-page-guard-v5-controls.json'
    base = json.loads(base_path.read_text())
    assert base['accepted']
    guard = REPORT / 'tools/guard_source_memory_v5.py'
    runner = REPORT / 'tools/verify_parallel.py'
    assert sha(guard) == base['guard_sha256']
    assert sha(runner) == base['source_scheduler_sha256']
    previous = base['candidate_policy']
    assert previous == json.loads((ROOT / 'runs/parallel/memory-guard-policy.json').read_text())
    assert previous['jobs'] == 20 and previous['check_jobs'] == 12
    candidate = previous | {'jobs': 16}
    validate_policy(previous)
    validate_policy(candidate)
    assert {key for key in previous if previous[key] != candidate[key]} == {'jobs'}
    cases = []
    for manual_hold in (False, True):
        for held in (False, True):
            for free in (0, 63.9, 64, 80, 83.9, 84, 93.9, 94, 97.9, 98,
                         99.9, 100, 101.9, 102, 111.9, 112, 120, 256):
                old = previous | {'hold': manual_hold}
                new = candidate | {'hold': manual_hold}
                old_held, old_control = decide(old, free, held)
                new_held, new_control = decide(new, free, held)
                assert new_held == old_held
                assert new_control == old_control | {'jobs': min(old_control['jobs'], 16)}
                assert mode(new, new_held, new_control, free) == mode(old, old_held, old_control, free)
                cases.append({'manual_hold': manual_hold, 'held_before': held,
                              'free_gib': free, 'held_after': new_held,
                              'previous_control': old_control, 'candidate_control': new_control})
    template = REPORT / 'verification/controls/run-middle-recovery-trial.py'
    trial = REPORT / 'verification/controls/run-cap-16-trial.py'
    assert sha(template) == '7669105601151a8b7a5e46f166bf13e5d0a2350753cbaa40d73ce0267e04c72c'
    original, adapted = template.read_text(), trial.read_text()
    ast.parse(adapted)
    anchor = '    samples = []\n'
    original_loop = original[original.index(anchor):]
    assert adapted[adapted.index(anchor):] == original_loop
    result = {'checked_at': datetime.now(timezone.utc).isoformat(), 'accepted': True,
              'scope': 'Peak-cap policy checks only. Guard hysteresis, recovery tiers, manual holds, reserves, replay slots, batches, and the existing trial observation/restoration loop are preserved. No live policy was changed by these checks.',
              'previous_policy': previous, 'candidate_policy': candidate,
              'case_count': len(cases), 'cases': cases,
              'guard_sha256': sha(guard), 'source_scheduler_sha256': sha(runner),
              'test_sha256': sha(Path(__file__)), 'trial_sha256': sha(trial),
              'template_sha256': sha(template), 'base_controls_sha256': sha(base_path),
              'unchanged_observation_and_restoration_loop_sha256': hashlib.sha256(original_loop.encode()).hexdigest()}
    out = perf / 'cap-16-policy-controls.json'
    with out.open('x') as stream:
        json.dump(result, stream, indent=2)
        stream.write('\n')
    print(json.dumps({'accepted': True, 'cases': len(cases), 'output': str(out),
                      'candidate_policy': candidate, 'trial_sha256': sha(trial)}))


if __name__ == '__main__':
    main()
