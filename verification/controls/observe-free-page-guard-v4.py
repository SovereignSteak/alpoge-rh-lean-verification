#!/usr/bin/env python3
"""Record five minutes of the V4 trial; never change policy or signal workers."""
import collections
from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

REPORT = Path(__file__).resolve().parents[2]
ROOT = REPORT.parent
sys.path.insert(0, str(REPORT / 'tools'))
from audit_comparator_result import now, process_identity, sha
from guard_source_memory_v4 import memory


def write_new(path, value):
    with path.open('x') as handle:
        json.dump(value, handle, indent=2)
        handle.write('\n')


def timestamp(value):
    return datetime.fromisoformat(value).timestamp()


def main():
    perf = REPORT / 'verification/performance'
    run = ROOT / 'runs/parallel/full'
    guard = perf / 'free-page-guard-v4'
    upgrade = json.loads((perf / 'guard-v4-upgrade.json').read_text())
    assert upgrade['state'] == 'live_trial'
    expected = {int(k): v for k, v in upgrade['protected_process_identities'].items()}
    identity = upgrade['new_guard_identity']
    expected[identity['pid']] = identity['process_identity']
    raw_path = perf / 'small-recovery-observation.jsonl'
    before = upgrade['source_status_before_release']['counts']
    rows = []
    changed = False
    start = time.monotonic()
    with raw_path.open('x') as handle:
        for index in range(301):
            if index:
                time.sleep(max(0, start + index - time.monotonic()))
            row = dict(time=now(), memory=memory())
            if index % 10 == 0:
                row['source'] = json.loads((run / 'status.json').read_text())
                row['guard'] = json.loads((guard / 'status.json').read_text())
                row['effective_control'] = json.loads((run / 'control.json').read_text())
                row['policy'] = json.loads((ROOT / 'runs/parallel/memory-guard-policy.json').read_text())
                row['identities'] = {pid: process_identity(pid) for pid in expected}
                row['identities_match'] = row['identities'] == expected
                row['observers'] = {
                    name: json.loads((REPORT / 'verification' / directory / 'status.json').read_text())
                    for name, directory in [('comparator', 'comparator-result'),
                                            ('paranoid', 'paranoid-result-attempt-2')]}
                row['processes'] = subprocess.check_output(
                    ['ps', '-p', ','.join(str(pid) for pid in expected),
                     '-o', 'pid,lstart,state,pcpu,rss,time,comm'], text=True)
                changed = (not row['identities_match'] or row['source']['state'] != 'running'
                           or row['guard']['state'] != 'guarding'
                           or row['policy'] != upgrade['new_policy']
                           or any(v['state'] != 'waiting' for v in row['observers'].values())
                           or any(v > before.get(k, 0) for k, v in row['source']['counts'].items()
                                  if 'fail' in k or 'blocked' in k))
                if index % 60 == 0 or changed:
                    print(json.dumps(dict(time=row['time'], seconds=index, memory=row['memory'],
                                          counts=row['source']['counts'], control=row['effective_control'],
                                          workers=len(row['source']['running']), changed=changed)), flush=True)
            handle.write(json.dumps(row) + '\n')
            handle.flush()
            rows.append(row)
            if changed:
                break

    # Keep byte-exact event prefixes/suffixes for independent inspection.
    with (run / 'events.jsonl').open('rb') as handle:
        handle.seek(upgrade['source_events_offset_before_release'])
        source_bytes = handle.read()
    source_bytes = source_bytes[:source_bytes.rfind(b'\n') + 1]
    source_path = perf / 'small-recovery-source-events.jsonl'
    with source_path.open('xb') as handle:
        handle.write(source_bytes)
    guard_bytes = (guard / 'events.jsonl').read_bytes()
    guard_bytes = guard_bytes[:guard_bytes.rfind(b'\n') + 1]
    guard_path = perf / 'small-recovery-guard-events.jsonl'
    with guard_path.open('xb') as handle:
        handle.write(guard_bytes)
    events = [json.loads(line) for line in guard_bytes.splitlines()]
    starts = [json.loads(line) for line in source_bytes.splitlines()]
    starts = [e for e in starts if e['event'] == 'start']
    associations = collections.Counter()
    delayed_small_starts = []
    for event in starts:
        previous = [g for g in events if timestamp(g['time']) <= timestamp(event['time'])]
        if not previous:
            associations['unclassified'] += 1
            continue
        latest = previous[-1]
        associations[latest['mode']] += 1
        delay = timestamp(event['time']) - timestamp(latest['time'])
        if latest['mode'] == 'small_recovery' and delay >= 2:
            delayed_small_starts.append(dict(source_event=event, guard_event=latest,
                                            seconds_since_control_change=delay))
    progress = [row for row in rows if 'source' in row]
    last = progress[-1]['source']['counts']
    durations = collections.Counter()
    first_time, last_time = timestamp(rows[0]['time']), timestamp(rows[-1]['time'])
    for index, event in enumerate(events):
        lower = max(first_time, timestamp(event['time']))
        upper = min(last_time, timestamp(events[index + 1]['time']) if index + 1 < len(events) else last_time)
        if upper > lower:
            durations[event['mode']] += upper - lower
    summary = dict(
        scope='Five-minute scheduling observation; not proof acceptance, causal throughput evidence, or an OOM guarantee.',
        observer_sha256=sha(Path(__file__)), guard_sha256=sha(REPORT / 'tools/guard_source_memory_v4.py'),
        first_time=rows[0]['time'], last_time=rows[-1]['time'], memory_samples=len(rows),
        progress_samples=len(progress), elapsed_seconds=last_time-first_time,
        policy=upgrade['new_policy'], state_changed=changed,
        original_process_identities_matched=all(row['identities_match'] for row in progress),
        minimum_free_gib=min(row['memory']['free_gib'] for row in rows),
        maximum_sampled_workers=max(len(row['source']['running']) for row in progress),
        count_deltas={k: value-before.get(k, 0) for k, value in last.items()},
        counts_before_release=before, last_counts=last,
        guard_mode_seconds_from_events=dict(durations),
        source_starts_by_guard_mode_at_event_time=dict(associations),
        small_recovery_starts_at_least_two_seconds_after_control_change=delayed_small_starts,
        source_status_with_small_recovery_cap=[dict(sample_time=row['time'],
            source_updated=row['source']['updated'], workers=len(row['source']['running']),
            control=row['source']['control']) for row in progress if row['source']['control']['jobs'] == 2],
        raw_sha256=sha(raw_path), source_events_sha256=sha(source_path), guard_events_sha256=sha(guard_path),
        source_events_offset=upgrade['source_events_offset_before_release'], source_events_bytes=len(source_bytes),
        timing_qualification='Statuses may lag about ten seconds. Event timestamps associate starts with control-write intervals, but do not establish which control the scheduler had read. Counter deltas begin at release; the sampling window starts later.',
        first_processes=progress[0]['processes'], last_processes=progress[-1]['processes'])
    write_new(perf / 'small-recovery-observation-summary.json', summary)
    print(json.dumps({k: v for k, v in summary.items() if k not in (
        'small_recovery_starts_at_least_two_seconds_after_control_change',
        'source_status_with_small_recovery_cap', 'first_processes', 'last_processes')}, indent=2), flush=True)


if __name__ == '__main__':
    main()
