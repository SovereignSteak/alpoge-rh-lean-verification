#!/usr/bin/env python3
"""Try a bounded scheduling policy, then restore it; never signal proof jobs."""
from datetime import datetime
import json
from pathlib import Path
import shutil
import signal
import sys
import time

REPORT = Path(__file__).resolve().parents[2]
ROOT = REPORT.parent
sys.path.insert(0, str(REPORT / 'tools'))
from audit_comparator_result import now, process_identity, save, sha
from guard_source_memory_v5 import memory, validate_policy


def read(path):
    return json.loads(path.read_text())


def write_new(path, value):
    with path.open('x') as handle:
        json.dump(value, handle, indent=2)
        handle.write('\n')


def stop(signum, frame):
    raise SystemExit('Trial interrupted by signal ' + str(signum))


def main():
    perf = REPORT / 'verification/performance'
    run = ROOT / 'runs/parallel/full'
    guard_dir = perf / 'free-page-guard-v5'
    policy_path = ROOT / 'runs/parallel/memory-guard-policy.json'
    controls_path = perf / 'cap-16-policy-controls.json'
    controls = read(controls_path)
    candidate = controls['candidate_policy']
    previous = controls['previous_policy']
    assert previous['jobs'] == 20 and candidate['jobs'] == 16
    assert {key for key in previous if previous[key] != candidate[key]} == {'jobs'}
    validate_policy(previous)
    validate_policy(candidate)
    assert controls['accepted'] and candidate['middle_recovery_jobs'] == 4
    assert candidate['middle_recovery_free_gib'] == 100
    assert controls['guard_sha256'] == sha(REPORT / 'tools/guard_source_memory_v5.py')
    assert controls['source_scheduler_sha256'] == sha(REPORT / 'tools/verify_parallel.py')
    assert controls['test_sha256'] == sha(REPORT / 'verification/controls/test-cap-16-policy.py')
    assert read(policy_path) == previous
    guard_id = read(guard_dir / 'identity.json')
    assert process_identity(guard_id['pid']) == guard_id['process_identity']
    assert guard_id['guard_sha256'] == controls['guard_sha256']
    upgrade = read(perf / 'guard-v5-upgrade.json')
    expected = {int(k): v for k, v in upgrade['protected_process_identities'].items()}
    expected[guard_id['pid']] = guard_id['process_identity']
    assert all(process_identity(pid) == value for pid, value in expected.items())
    source = read(run / 'status.json')
    guard_status = read(guard_dir / 'status.json')
    assert source['state'] == 'running' and source['counts']['lean4lean_fail'] == 48
    assert source['ready_builds'] > 0 and len(source['running']) <= 8
    assert guard_status['state'] == 'guarding' and guard_status['held']
    assert guard_status['policy'] == previous
    for directory in ('comparator-result', 'paranoid-result-attempt-2'):
        assert read(REPORT / 'verification' / directory / 'status.json')['state'] == 'waiting'
    baseline_path = ROOT / 'runs/parallel/monitor-20261123T0724.json'
    baseline = read(baseline_path)
    assert len(baseline['samples']) == 21 and baseline['summary']['resource_review_requested']
    assert baseline['summary']['original_process_identities_matched']
    assert not any(value for key, value in baseline['summary']['count_deltas'].items()
                   if 'fail' in key or 'blocked' in key)
    out = perf / 'cap-16-trial'
    out.mkdir()
    shutil.copy2(baseline_path, out / 'baseline.json')
    assert sha(out / 'baseline.json') == sha(baseline_path)
    initial = dict(started=now(), scope='Scheduling trial only: reduce the peak worker cap from 20 to 16 for five minutes, then restore it. No proof jobs are signaled.',
                   script_sha256=sha(Path(__file__)), controls_sha256=sha(controls_path),
                   guard_identity=guard_id, protected_process_identities=expected,
                   previous_policy=previous, trial_policy=candidate, baseline_sha256=sha(baseline_path),
                   source_status=source, guard_status=guard_status, memory=memory(),
                   source_events_offset=(run / 'events.jsonl').stat().st_size)
    write_new(out / 'identity.json', initial)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    samples = []
    error = None
    reason = 'duration_complete'
    restore = None
    applied_at = None
    try:
        # Recheck ownership immediately before this one policy change.
        assert read(policy_path) == previous
        assert process_identity(guard_id['pid']) == guard_id['process_identity']
        applied_at = now()
        save(policy_path, candidate)
        started = time.monotonic()
        with (out / 'observations.jsonl').open('x') as handle:
            for index in range(301):
                if index:
                    time.sleep(max(0, started + index - time.monotonic()))
                sample = dict(time=now(), memory=memory())
                changed = False
                if index % 5 == 0:
                    sample['source'] = read(run / 'status.json')
                    sample['guard'] = read(guard_dir / 'status.json')
                    sample['control'] = read(run / 'control.json')
                    sample['policy'] = read(policy_path)
                    sample['identities'] = {pid: process_identity(pid) for pid in expected}
                    sample['identities_match'] = sample['identities'] == expected
                    sample['observers'] = {
                        name: read(REPORT / 'verification' / directory / 'status.json')
                        for name, directory in [('comparator', 'comparator-result'),
                                                ('paranoid', 'paranoid-result-attempt-2')]}
                    changed = (not sample['identities_match']
                               or sample['policy'] != candidate
                               or sample['source']['state'] != 'running'
                               or sample['guard']['state'] != 'guarding'
                               or any(s['state'] != 'waiting' for s in sample['observers'].values())
                               or any(value > source['counts'].get(key, 0)
                                      for key, value in sample['source']['counts'].items()
                                      if 'fail' in key or 'blocked' in key))
                handle.write(json.dumps(sample) + '\n')
                handle.flush()
                samples.append(sample)
                low = sample['memory']['free_gib'] < 84
                if index % 30 == 0 or low or changed:
                    print(json.dumps(dict(time=sample['time'], seconds=index, memory=sample['memory'],
                                          counts=sample.get('source', {}).get('counts'),
                                          control=sample.get('control'), low_memory=low,
                                          verification_state_changed=changed)), flush=True)
                if low or changed:
                    reason = 'free_memory_below_84' if low else 'verification_state_changed'
                    break
    except BaseException as exc:
        error = type(exc).__name__ + ': ' + str(exc)
        reason = 'trial_exception'
    finally:
        # Restore only our exact trial policy under the same guard identity.
        # A concurrent operator change is preserved, never overwritten.
        current = read(policy_path)
        same_guard = process_identity(guard_id['pid']) == guard_id['process_identity']
        if current == candidate and same_guard:
            save(policy_path, previous)
            restore = dict(time=now(), restored=True, policy=previous)
        elif current == previous:
            restore = dict(time=now(), restored=True, policy=previous, already_restored=True)
        else:
            restore = dict(time=now(), restored=False, observed_policy=current,
                           same_guard_identity=same_guard,
                           reason='Policy ownership or guard identity changed; no overwrite performed.')
        save(out / 'restoration.json', restore)

    # Save exact completed journal bytes after restoration for later inspection.
    with (run / 'events.jsonl').open('rb') as handle:
        handle.seek(initial['source_events_offset'])
        source_events = handle.read()
    source_events = source_events[:source_events.rfind(b'\n') + 1]
    (out / 'source-events.jsonl').write_bytes(source_events)
    guard_events = (guard_dir / 'events.jsonl').read_bytes()
    guard_events = guard_events[:guard_events.rfind(b'\n') + 1]
    (out / 'guard-events-prefix.jsonl').write_bytes(guard_events)
    progress = [sample for sample in samples if 'source' in sample]
    last_counts = progress[-1]['source']['counts'] if progress else source['counts']
    result = dict(finished=now(), applied_at=applied_at, reason=reason, error=error,
                  scope='Bounded scheduling trial only; no proof verdict, causal speedup, or future memory-safety guarantee.',
                  restoration=restore, memory_samples=len(samples), progress_samples=len(progress),
                  minimum_sampled_free_gib=min((s['memory']['free_gib'] for s in samples), default=None),
                  maximum_sampled_workers=max((len(s['source']['running']) for s in progress), default=None),
                  original_process_identities_matched=all(s['identities_match'] for s in progress),
                  counts_before=source['counts'], last_sampled_counts=last_counts,
                  count_deltas={key: value-source['counts'].get(key, 0) for key, value in last_counts.items()},
                  source_status_after_restoration=read(run / 'status.json'),
                  observation_sha256=sha(out / 'observations.jsonl') if samples else None,
                  source_events_sha256=sha(out / 'source-events.jsonl'),
                  guard_events_sha256=sha(out / 'guard-events-prefix.jsonl'),
                  timing_qualification='Status snapshots may lag. Counters use the recorded source snapshots; event timestamps do not prove which control a scheduler iteration had read.')
    write_new(out / 'result.json', result)
    print(json.dumps(result, indent=2), flush=True)
    return 0 if reason == 'duration_complete' and restore['restored'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
