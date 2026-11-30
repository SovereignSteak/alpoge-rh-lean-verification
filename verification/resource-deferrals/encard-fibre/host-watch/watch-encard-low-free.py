"""Preserve the exact Encard replay if immediately free RAM becomes scarce."""
import datetime
import json
import os
import pathlib
import signal
import subprocess
import time

ROOT = pathlib.Path('/home/jake/codex/grh')
STATUS = ROOT / 'runs/parallel/full/status.json'
RECEIPT = ROOT / 'runs/parallel/retry-encard-1-low-free-watch.json'
MODULE = 'Development.AbelianVarietyTheory.Proofs.DivisorProofs.EncardComplexPointFibreEqEncardRingHomExtensions'
PID = 50879
PARENT = 50191


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def identity():
    result = subprocess.run(['ps', '-p', str(PID), '-o', 'ppid=', '-o', 'lstart=', '-o', 'command='], capture_output=True, text=True)
    if result.returncode or not result.stdout.strip():
        return None
    line = result.stdout.strip()
    if not line.startswith(str(PARENT) + ' ') or '/check-exact lean4lean ' + MODULE not in line:
        raise RuntimeError('worker identity changed: ' + line)
    return line


def free_gib():
    pages = int(subprocess.check_output(['sysctl', '-n', 'vm.stats.vm.v_free_count']))
    page_size = int(subprocess.check_output(['sysctl', '-n', 'hw.pagesize']))
    return pages * page_size / (1024 ** 3)


def save(state, events):
    data = {'state': state, 'updated': now(), 'pid': PID, 'parent_pid': PARENT, 'module': MODULE,
            'stop_below_free_gib': 80, 'consecutive_samples_required': 3, 'events': events}
    tmp = RECEIPT.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2) + '\n')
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
            events.append({'at': now(), 'event': 'worker_exited'})
            save('done', events)
            break
        if current != initial:
            raise RuntimeError('worker identity changed')
        status = json.loads(STATUS.read_text())
        if status.get('state') != 'running' or not any(
            row.get('pid') == PID and row.get('stage') == 'lean4lean' and row.get('module') == MODULE
            for row in status.get('running', [])):
            raise RuntimeError('worker is absent from source status')
        free = free_gib()
        low = low + 1 if free < 80 else 0
        if low >= 3:
            if identity() != initial:
                raise RuntimeError('worker identity changed immediately before SIGSTOP')
            os.kill(PID, signal.SIGSTOP)
            events.append({'at': now(), 'event': 'sigstop', 'free_gib': free})
            save('paused', events)
            break
        time.sleep(2)
except BaseException as exc:
    events.append({'at': now(), 'event': 'error', 'message': str(exc)})
    save('error', events)
    raise
