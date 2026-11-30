#!/usr/bin/env python3
"""Bounded scheduling trial; never changes or stops proof checker processes."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[2]
RUN = REPO.parent / 'runs/parallel/full'
OUT = RUN.parent
sys.path.insert(0, str(REPO / 'tools'))
from verify_parallel import available_gib


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def read(path):
    return json.loads(path.read_text())


def save(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def process(pid):
    return subprocess.check_output(['ps', '-p', str(pid), '-o', 'lstart=', '-o', 'command='], text=True).strip()


def main():
    target = OUT / 'worker-trial-120.json'
    if target.exists():
        raise ValueError('preserve previous trial evidence')
    before = {'jobs': 112, 'check_jobs': 64, 'memory_reserve_gib': 160, 'launch_batch': 8}
    after = before | {'jobs': 120}
    assert read(RUN / 'control.json') == before
    status = read(RUN / 'status.json')
    identity = read(RUN / 'identity.json')
    config = read(RUN / 'config.json')
    assert status['state'] == 'running' and status['pid'] == 17368
    process_start = process(status['pid'])
    assert 'verify_parallel.py' in process_start
    assert sha(REPO / 'tools/verify_parallel.py') == identity['runner']
    assert sha(Path(config['checker'])) == identity['checker']
    memory = available_gib()
    start = {'started': now(), 'before': before, 'after': after,
             'before_counts': status['counts'], 'available_gib': memory,
             'runner_pid': status['pid'], 'process_identity': process_start,
             'run_identity': identity, 'driver_sha256': sha(Path(__file__)),
             'reason': 'Use observed CPU headroom for eight additional build slots, retaining 64 replay slots and the 160 GiB launch reserve.'}
    if memory < 190:
        result = {'decision': 'deferred', 'reason': 'initial available memory below 190 GiB', 'start': start, 'control_changed': False}
        save(target, result)
        print(json.dumps(result), flush=True)
        return 0
    save(OUT / 'worker-trial-120-start.json', start)
    history = read(RUN / 'control-history.json')
    history.append({'time': start['started'], 'old': before, 'new': after,
                    'observed_available_gib': memory, 'observed_active_workers': len(status['running']),
                    'reason': start['reason'], 'evidence': 'worker-trial-120-start.json'})
    save(RUN / 'control-history.json', history)
    save(RUN / 'control.json', after)
    start_time = time.monotonic()
    samples = []
    decision, reason = 'retained', 'five-minute resource observation passed'
    try:
        while time.monotonic() - start_time < 300:
            assert read(RUN / 'control.json') == after, 'control was changed externally'
            assert process(status['pid']) == process_start, 'scheduler identity changed'
            current = read(RUN / 'status.json')
            memory = available_gib()
            sample = {'checked_at': now(), 'runner_updated': current['updated'],
                      'counts': current['counts'], 'available_gib': memory,
                      'control': current['control'], 'active_workers': len(current['running'])}
            samples.append(sample)
            save(OUT / 'worker-trial-120-progress.json', {'start': start, 'observations': samples})
            new_failures = {key: value for key, value in current['counts'].items()
                            if key.endswith('_fail') and value > status['counts'].get(key, 0)}
            if memory < 160 or new_failures:
                decision, reason = 'reverted', 'available memory below reserve' if memory < 160 else 'new failure counter requires investigation'
                break
            time.sleep(5)
        assert sha(REPO / 'tools/verify_parallel.py') == identity['runner']
        assert sha(Path(config['checker'])) == identity['checker']
    except Exception as error:
        decision, reason = 'reverted', str(error)
    finally:
        if decision == 'reverted' and read(RUN / 'control.json') == after:
            save(RUN / 'control.json', before)
    result = {'finished': now(), 'decision': decision, 'reason': reason,
              'elapsed_seconds': time.monotonic() - start_time, 'start': start,
              'observations': samples, 'minimum_available_gib': min(s['available_gib'] for s in samples),
              'maximum_active_workers': max(s['active_workers'] for s in samples),
              'final_control': read(RUN / 'control.json'),
              'scope': 'Resource observations only; changing module mix prevents a causal throughput comparison.'}
    save(target, result)
    history = read(RUN / 'control-history.json')
    record = next(row for row in history if row['time'] == start['started'])
    record.update(observation_result=target.name, decision=decision,
                  minimum_observed_available_gib=result['minimum_available_gib'])
    if decision == 'reverted':
        history.append({'time': result['finished'], 'old': after, 'new': result['final_control'], 'reason': reason})
    save(RUN / 'control-history.json', history)
    print(json.dumps({key: value for key, value in result.items() if key != 'observations'}), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
