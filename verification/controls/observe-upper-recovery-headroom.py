#!/usr/bin/env python3
"""Observe potential recovery admission headroom without changing controls."""
import json
from pathlib import Path
import sys
import time

REPORT = Path(__file__).resolve().parents[2]
ROOT = REPORT.parent
sys.path.insert(0, str(REPORT / 'tools'))
from audit_comparator_result import now, process_identity, sha
from guard_source_memory import memory

EXPECTED_IDS = {
    '9673': 'Fri Nov 20 17:43:03 2026 lake',
    '17368': 'Sat Nov 21 11:42:50 2026 python3.12',
    '20061': 'Sat Nov 21 00:52:08 2026 leanchecker',
    '12259': 'Sat Nov 21 17:39:59 2026 leanchecker-paranoi',
    '65893': 'Sun Nov 22 17:49:13 2026 python3.12',
    '20601': 'Sat Nov 21 17:57:24 2026 python3.12',
    '9304': 'Fri Nov 20 17:25:15 2026 xmrig',
}
POLICY_SHA = 'ed6d7243b3d51277c67b72b8fd3f7bc34ef2ab277c4df30b3e3670a2a2b20caf'
GUARD_SHA = '7471dbcec179ed752758e814240d0dc067bdcafd34e57857367053b8aa1e8f75'
MEMORY_HELPER_SHA = '911378e3f32e5179969c1cd985d8d8ba7b1d543f17fb84ee0899ac18e2d5db2c'


def read(path):
    return json.loads(path.read_text())


def identities():
    return {pid: process_identity(int(pid)) for pid in EXPECTED_IDS}


def main():
    perf = REPORT / 'verification/performance'
    run = ROOT / 'runs/parallel/full'
    policy_path = ROOT / 'runs/parallel/memory-guard-policy.json'
    guard_path = REPORT / 'tools/guard_source_memory_v5.py'
    helper_path = REPORT / 'tools/guard_source_memory.py'
    assert sha(policy_path) == POLICY_SHA
    assert sha(guard_path) == GUARD_SHA
    assert sha(helper_path) == MEMORY_HELPER_SHA
    assert identities() == EXPECTED_IDS
    policy = read(policy_path)
    assert policy['jobs'] == 20 and policy['recovery_jobs'] == 8
    assert policy['recovery_free_gib'] == 102 and policy['resume_free_gib'] == 112
    assert not policy['hold']
    out = perf / 'upper-recovery-headroom'
    out.mkdir()
    baseline = read(run / 'status.json')['counts']
    identity = {
        'started': now(), 'observer_sha256': sha(Path(__file__)),
        'expected_policy': policy, 'policy_sha256': POLICY_SHA,
        'guard_sha256': GUARD_SHA, 'memory_helper_sha256': MEMORY_HELPER_SHA,
        'protected_process_identities': EXPECTED_IDS,
        'proposed_threshold_gib': 108, 'proposed_worker_cap': 12,
        'scope': 'Read-only opportunity sampling. No policy, process, or host setting is changed.',
    }
    (out / 'identity.json').write_text(json.dumps(identity, indent=2) + '\n')
    samples, reason = [], 'duration_complete'
    start = time.monotonic()
    with (out / 'observations.jsonl').open('x') as handle:
        for index in range(301):
            if index:
                time.sleep(max(0, start + index - time.monotonic()))
            control_before = read(run / 'control.json')
            source = read(run / 'status.json')
            guard = read(perf / 'free-page-guard-v5/status.json')
            observed = memory()
            control_after = read(run / 'control.json')
            current_policy = read(policy_path)
            stable_control = control_before == control_after
            sample = {
                'time': now(), 'elapsed_seconds': time.monotonic() - start,
                'index': index, 'memory': observed, 'source': source, 'guard': guard,
                'control_before': control_before, 'control_after': control_after,
                'control_bracket_matches': stable_control,
                'policy_matches': current_policy == policy,
            }
            sample['potential_upper_tier_admission'] = (
                stable_control and control_after.get('jobs') == 8
                and guard.get('held') is True and not current_policy['hold']
                and 108 <= observed['free_gib'] < 112
                and observed['free_gib'] + observed['inactive_gib'] >= policy['memory_reserve_gib']
                and len(source['running']) < 12 and source['ready_builds'] > 0
            )
            changed = (
                source['state'] != 'running' or guard['state'] != 'guarding'
                or not sample['policy_matches']
                or any(value != baseline.get(key, 0) for key, value in source['counts'].items()
                       if 'fail' in key or 'blocked' in key)
            )
            if index % 10 == 0:
                sample['process_identities'] = identities()
                changed = changed or sample['process_identities'] != EXPECTED_IDS
            handle.write(json.dumps(sample) + '\n')
            handle.flush()
            samples.append(sample)
            if index % 30 == 0 or changed:
                print(json.dumps({
                    'time': sample['time'], 'index': index, 'memory': observed,
                    'potential_upper_tier_admission': sample['potential_upper_tier_admission'],
                    'counts': source['counts'], 'state_changed': changed,
                }), flush=True)
            if changed:
                reason = 'verification_state_changed'
                break
    final_ids = identities()
    pins_match = (sha(policy_path) == POLICY_SHA and sha(guard_path) == GUARD_SHA
                  and sha(helper_path) == MEMORY_HELPER_SHA)
    if final_ids != EXPECTED_IDS or not pins_match:
        reason = 'verification_state_changed'
    result = {
        'finished': now(), 'reason': reason, 'samples': len(samples),
        'elapsed_seconds': time.monotonic() - start,
        'count_deltas': {key: value - baseline.get(key, 0)
                         for key, value in samples[-1]['source']['counts'].items()},
        'potential_upper_tier_samples': sum(s['potential_upper_tier_admission'] for s in samples),
        'minimum_sampled_free_gib': min(s['memory']['free_gib'] for s in samples),
        'maximum_sampled_free_gib': max(s['memory']['free_gib'] for s in samples),
        'final_process_identities': final_ids, 'policy_and_helper_pins_match': pins_match,
        'identity_sha256': sha(out / 'identity.json'),
        'observations_sha256': sha(out / 'observations.jsonl'),
        'qualification': ('Source and guard snapshots can lag. Matching control reads do not '
                          'exclude intervening changes. These samples do not establish exact '
                          'admission opportunities, throughput benefit, or memory safety of '
                          'adding workers. No policy or proof process was changed.'),
    }
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2), flush=True)
    return 0 if reason == 'duration_complete' else 1


if __name__ == '__main__':
    raise SystemExit(main())
