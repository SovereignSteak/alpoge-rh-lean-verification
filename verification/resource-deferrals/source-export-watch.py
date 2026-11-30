"""Pause the exact fresh-source exporter only if free RAM becomes scarce."""
import datetime
import json
import os
from pathlib import Path
import signal
import subprocess
import time

ROOT = Path('/home/jake/codex/grh')
STATUS = ROOT / 'runs/parallel/full/source-export/status.json'
RECEIPT = ROOT / 'runs/parallel/source-export-low-free-watch.json'
PID, PARENT = 56000, 55873


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def identity():
    p = subprocess.run(['ps', '-p', str(PID), '-o', 'ppid=', '-o', 'lstart=', '-o', 'command='], text=True, capture_output=True)
    if p.returncode or not p.stdout.strip():
        return None
    line = p.stdout.strip()
    if not line.startswith(str(PARENT) + ' ') or '/lean4export Main -- ' not in line:
        raise RuntimeError('exporter identity differs: ' + line)
    return line


def free_gib():
    pages = int(subprocess.check_output(['sysctl', '-n', 'vm.stats.vm.v_free_count']))
    size = int(subprocess.check_output(['sysctl', '-n', 'hw.pagesize']))
    return pages * size / (1024 ** 3)


def save(state, events):
    value = {'state': state, 'updated': now(), 'pid': PID, 'parent_pid': PARENT,
             'stop_below_free_gib': 80, 'consecutive_samples_required': 3, 'events': events}
    tmp = RECEIPT.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, indent=2) + '\n')
    tmp.replace(RECEIPT)


events = []
initial = identity()
if initial is None:
    save('already_exited', events)
    raise SystemExit(0)
events.append({'at': now(), 'event': 'identity_pinned', 'ps': initial})
save('watching', events)
low = 0
try:
    while True:
        current = identity()
        if current is None:
            events.append({'at': now(), 'event': 'exporter_exited'})
            save('done', events)
            break
        if current != initial:
            raise RuntimeError('exporter identity changed')
        status = json.loads(STATUS.read_text())
        if status.get('state') != 'running' or status.get('pid') != PID:
            raise RuntimeError('exporter status no longer matches pinned process')
        free = free_gib()
        low = low + 1 if free < 80 else 0
        if low >= 3:
            if identity() != initial:
                raise RuntimeError('exporter identity changed immediately before SIGSTOP')
            os.kill(PID, signal.SIGSTOP)
            events.append({'at': now(), 'event': 'sigstop', 'free_gib': free})
            save('paused', events)
            break
        time.sleep(2)
except BaseException as exc:
    events.append({'at': now(), 'event': 'error', 'message': str(exc)})
    save('error', events)
    raise
