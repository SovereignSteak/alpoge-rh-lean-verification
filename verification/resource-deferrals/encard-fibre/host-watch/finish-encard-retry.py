"""Gracefully close the held retry scheduler after the Encard attempt is recorded."""
import datetime
import json
import os
from pathlib import Path
import signal
import subprocess
import time

ROOT = Path('/home/jake/codex/grh')
RUN = ROOT / 'runs/parallel/full'
POLICY = ROOT / 'runs/parallel/retry-encard-1-policy.json'
RECEIPT = ROOT / 'runs/parallel/retry-encard-1-finish-watch.json'
SOURCE_PID = 50191
CHILD_PID = 50879
MODULE = 'Development.AbelianVarietyTheory.Proofs.DivisorProofs.EncardComplexPointFibreEqEncardRingHomExtensions'


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def ps(pid):
    result = subprocess.run(['ps', '-p', str(pid), '-o', 'ppid=', '-o', 'lstart=', '-o', 'command='], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else ''


def save(state, events):
    value = {'state': state, 'updated': now(), 'source_pid': SOURCE_PID, 'child_pid': CHILD_PID,
             'module': MODULE, 'events': events}
    tmp = RECEIPT.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, indent=2) + '\n')
    tmp.replace(RECEIPT)


events = []
source = ps(SOURCE_PID)
child = ps(CHILD_PID)
if 'verify_parallel.py' not in source or '--retry-failed' not in source:
    raise RuntimeError('retry scheduler identity mismatch: ' + source)
if not child.startswith(str(SOURCE_PID) + ' ') or '/check-exact lean4lean ' + MODULE not in child:
    raise RuntimeError('Encard worker identity mismatch: ' + child)
events.append({'at': now(), 'event': 'identities_pinned', 'source': source, 'child': child})
save('watching', events)
try:
    while True:
        current_source = ps(SOURCE_PID)
        if not current_source:
            events.append({'at': now(), 'event': 'source_exited_early'})
            save('done', events)
            break
        if current_source != source:
            raise RuntimeError('retry scheduler identity changed')
        current_child = ps(CHILD_PID)
        if current_child and current_child != child:
            raise RuntimeError('Encard worker identity changed')
        status = json.loads((RUN / 'status.json').read_text())
        if status.get('state') in ('complete', 'incomplete'):
            events.append({'at': now(), 'event': 'source_terminal', 'state': status['state']})
            save('done', events)
            break
        if not current_child and not status.get('running'):
            if json.loads(POLICY.read_text()).get('hold') is not True:
                raise RuntimeError('retry policy is no longer held')
            if ps(SOURCE_PID) != source:
                raise RuntimeError('scheduler identity changed immediately before SIGTERM')
            os.kill(SOURCE_PID, signal.SIGTERM)
            events.append({'at': now(), 'event': 'sigterm_after_encard_exit', 'status_counts': status.get('counts')})
            save('signaled', events)
            break
        time.sleep(2)
except BaseException as exc:
    events.append({'at': now(), 'event': 'error', 'message': str(exc)})
    save('error', events)
    raise
