#!/usr/bin/env python3
"""Validate recorded scheduling observations; does not establish a proof verdict."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import sys

REPORT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPORT / 'tools'))
from audit_comparator_result import now, sha


def read(path):
    return json.loads(path.read_text())


def rows(path):
    raw = path.read_bytes()
    assert raw.endswith(b'\n'), str(path)
    return [json.loads(line) for line in raw.splitlines()]


def stamp(value):
    return datetime.fromisoformat(value).timestamp()


def main():
    perf = REPORT / 'verification/performance'
    trial = perf / 'cap-16-trial'
    identity = read(trial / 'identity.json')
    result = read(trial / 'result.json')
    controls = read(perf / 'cap-16-policy-controls.json')
    baseline = read(trial / 'baseline.json')
    for path, expected in [
        (trial / 'observations.jsonl', result['observation_sha256']),
        (trial / 'source-events.jsonl', result['source_events_sha256']),
        (trial / 'guard-events-prefix.jsonl', result['guard_events_sha256']),
        (trial / 'baseline.json', identity['baseline_sha256']),
        (perf / 'cap-16-policy-controls.json', identity['controls_sha256']),
        (REPORT / 'verification/controls/run-cap-16-trial.py', identity['script_sha256']),
        (REPORT / 'verification/controls/test-cap-16-policy.py', controls['test_sha256']),
        (REPORT / 'tools/guard_source_memory_v5.py', controls['guard_sha256']),
        (REPORT / 'tools/verify_parallel.py', controls['source_scheduler_sha256']),
    ]:
        assert sha(path) == expected, str(path)
    assert controls['accepted'] is True
    assert result['reason'] == 'duration_complete' and result['error'] is None
    assert result['restoration'] == read(trial / 'restoration.json')
    assert result['restoration']['restored'] is True
    assert result['restoration']['policy'] == controls['previous_policy'] == identity['previous_policy']
    assert identity['trial_policy'] == controls['candidate_policy']
    samples = rows(trial / 'observations.jsonl')
    progress = [s for s in samples if 'source' in s]
    assert len(samples) == result['memory_samples'] == 301
    assert len(progress) == result['progress_samples'] == 61
    start, end = stamp(samples[0]['time']), stamp(samples[-1]['time'])
    assert 299 <= end - start <= 310
    assert all(stamp(a['time']) < stamp(b['time']) for a, b in zip(samples, samples[1:]))
    before = identity['source_status']['counts']
    for sample in progress:
        assert sample['identities_match'] is True
        assert sample['identities'] == identity['protected_process_identities']
        assert sample['source']['state'] == 'running' and sample['guard']['state'] == 'guarding'
        assert sample['policy'] == controls['candidate_policy']
        assert all(s['state'] == 'waiting' for s in sample['observers'].values())
        assert all(v == before.get(k, 0) for k, v in sample['source']['counts'].items()
                   if 'fail' in k or 'blocked' in k)
    assert result['original_process_identities_matched'] is True
    minimum = min(s['memory']['free_gib'] for s in samples)
    assert minimum == result['minimum_sampled_free_gib'] and minimum >= 84
    assert max(len(s['source']['running']) for s in progress) == result['maximum_sampled_workers']
    assert result['counts_before'] == before
    assert result['last_sampled_counts'] == progress[-1]['source']['counts']
    deltas = {k: v - before.get(k, 0) for k, v in progress[-1]['source']['counts'].items()}
    assert deltas == result['count_deltas']
    events = rows(trial / 'guard-events-prefix.jsonl')
    assert all(stamp(a['time']) <= stamp(b['time']) for a, b in zip(events, events[1:]))
    mode = identity['guard_status']['mode']
    for event in events:
        if stamp(event['time']) <= start:
            mode = event['mode']
    intervals, durations, cursor = [], Counter(), start
    for event in events:
        at = stamp(event['time'])
        if start < at < end:
            intervals.append((cursor, at, mode))
            durations[mode] += at - cursor
            cursor, mode = at, event['mode']
    intervals.append((cursor, end, mode))
    durations[mode] += end - cursor
    source = [e for e in rows(trial / 'source-events.jsonl') if start <= stamp(e['time']) <= end]
    assert all(e['rc'] == 0 for e in source if e['event'] == 'finish')
    starts = Counter()
    for event in source:
        if event['event'] == 'start':
            at = stamp(event['time'])
            matched = [m for lo, hi, m in intervals if lo <= at < hi]
            assert len(matched) == 1
            starts[matched[0]] += 1
    assert durations['full'] > 0 and starts['full'] > 0
    assert any(start <= stamp(e['time']) <= end and e['after']['jobs'] == 16
               and e['policy'] == controls['candidate_policy'] for e in events)
    assert any(s['guard']['control']['jobs'] == 16
               and s['guard']['policy'] == controls['candidate_policy'] for s in progress)
    output = dict(
        checked_at=now(), accepted=True, auditor_sha256=sha(Path(__file__)),
        scope='Recorded scheduling trial evidence only; not proof acceptance or a future memory-safety guarantee.',
        result_sha256=sha(trial / 'result.json'), identity_sha256=sha(trial / 'identity.json'),
        elapsed_seconds=end-start, count_deltas=deltas, minimum_sampled_free_gib=minimum,
        guard_mode_seconds=dict(durations), source_starts_by_recorded_guard_mode=dict(starts),
        guard_snapshots_with_sixteen_worker_cap=sum(s['guard']['control']['jobs'] == 16 for s in progress),
        source_snapshots_with_sixteen_worker_cap=sum(s['source']['control']['jobs'] == 16 for s in progress),
        maximum_reported_source_workers=result['maximum_sampled_workers'],
        baseline_summary=baseline['summary'],
        baseline_builds_per_hour=baseline['summary']['count_deltas']['build_pass'] * 3600 / baseline['summary']['elapsed_seconds'],
        trial_builds_per_hour=deltas['build_pass'] * 3600 / (end-start),
        qualification='Module mix differs between windows. Snapshots lag, and event order does not identify the control read by each scheduler iteration. Rates do not establish causal speedup or a completion forecast.')
    with (trial / 'evidence-audit.json').open('x') as handle:
        json.dump(output, handle, indent=2)
        handle.write('\n')
    print(json.dumps(output, indent=2))


if __name__ == '__main__':
    main()
