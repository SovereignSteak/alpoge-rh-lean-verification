#!/usr/bin/env python3
"""Read-only measurement of possible admission headroom; never change controls."""
import json
from pathlib import Path
import sys
import time

REPORT = Path(__file__).resolve().parents[2]
ROOT = REPORT.parent
sys.path.insert(0, str(REPORT / 'tools'))
from audit_comparator_result import now, process_identity, sha
from guard_source_memory_v4 import memory


def read(path):
    return json.loads(path.read_text())


def main():
    perf = REPORT / 'verification/performance'
    run = ROOT / 'runs/parallel/full'
    policy_path = ROOT / 'runs/parallel/memory-guard-policy.json'
    retained = read(perf / 'threshold-94-retained-policy.json')
    expected_policy = retained['retained_policy']
    expected_ids = retained['protected_process_identities']
    assert read(policy_path) == expected_policy
    assert {p: process_identity(int(p)) for p in expected_ids} == expected_ids
    assert sha(REPORT / 'tools/guard_source_memory_v4.py') == 'f53c89686417df11125bd7965a37515b8d1e29260f871ef499bebfb4d7ddaa5b'
    assert expected_policy['recovery_free_gib'] == 102
    assert expected_policy['small_recovery_free_gib'] == 98
    out = perf / 'middle-recovery-headroom'
    out.mkdir()
    before = read(run / 'status.json')['counts']
    identity = dict(started=now(), observer_sha256=sha(Path(__file__)),
                    retained_policy_sha256=sha(perf / 'threshold-94-retained-policy.json'),
                    expected_policy=expected_policy, protected_process_identities=expected_ids,
                    proposed_threshold_gib=100, proposed_worker_cap=4,
                    scope='Read-only opportunity sampling. No policy change or worker launch is performed.')
    (out / 'identity.json').write_text(json.dumps(identity, indent=2) + '\n')
    samples, reason = [], 'duration_complete'
    start = time.monotonic()
    with (out / 'observations.jsonl').open('x') as handle:
        for index in range(301):
            if index:
                time.sleep(max(0, start + index - time.monotonic()))
            source = read(run / 'status.json')
            guard = read(perf / 'free-page-guard-v4/status.json')
            policy = read(policy_path)
            observed = memory()
            sample = dict(time=now(), seconds=index, memory=observed, source=source,
                          guard=guard, policy_matches=policy == expected_policy)
            sample['potential_mid_tier_admission'] = (
                guard.get('held') is True and not policy['hold']
                and 100 <= observed['free_gib'] < 102
                and observed['free_gib'] + observed['inactive_gib'] >= policy['memory_reserve_gib']
                and len(source['running']) < 4 and source['ready_builds'] > 0)
            changed = (source['state'] != 'running' or guard['state'] != 'guarding'
                       or not sample['policy_matches']
                       or any(v != before.get(k, 0) for k, v in source['counts'].items()
                              if 'fail' in k or 'blocked' in k))
            if index % 10 == 0:
                sample['process_identities'] = {p: process_identity(int(p)) for p in expected_ids}
                changed = changed or sample['process_identities'] != expected_ids
            handle.write(json.dumps(sample) + '\n')
            handle.flush()
            samples.append(sample)
            if index % 30 == 0 or changed:
                print(json.dumps(dict(time=sample['time'], seconds=index, memory=observed,
                                      potential_mid_tier_admission=sample['potential_mid_tier_admission'],
                                      counts=source['counts'], state_changed=changed)), flush=True)
            if changed:
                reason = 'verification_state_changed'
                break
    result = dict(finished=now(), reason=reason, samples=len(samples),
                  count_deltas={k: v-before.get(k, 0) for k, v in samples[-1]['source']['counts'].items()},
                  potential_mid_tier_samples=sum(s['potential_mid_tier_admission'] for s in samples),
                  minimum_sampled_free_gib=min(s['memory']['free_gib'] for s in samples),
                  maximum_sampled_free_gib=max(s['memory']['free_gib'] for s in samples),
                  observations_sha256=sha(out / 'observations.jsonl'),
                  qualification='Source and guard snapshots can lag. These samples do not establish exact admission opportunities, throughput benefit, or memory safety of adding workers. No policy or proof process was changed.')
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2), flush=True)
    return 0 if reason == 'duration_complete' else 1


if __name__ == '__main__':
    raise SystemExit(main())
