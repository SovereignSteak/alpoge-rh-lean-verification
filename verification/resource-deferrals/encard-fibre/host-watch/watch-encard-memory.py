import datetime
import json
import os
import pathlib
import signal
import subprocess
import time

ROOT = pathlib.Path('/home/jake/codex/grh')
STATUS = ROOT / 'runs/parallel/full/status.json'
HEADLINE = ROOT / 'runs/parallel/full/headline-audit/status.json'
RECEIPT = ROOT / 'runs/parallel/retry-encard-1-memory-watch.json'
MODULE = 'Development.AbelianVarietyTheory.Proofs.DivisorProofs.EncardComplexPointFibreEqEncardRingHomExtensions'
PID = 50879
PARENT = 50191


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def write(events, state):
    data = {'state': state, 'updated': now(), 'target_pid': PID, 'parent_pid': PARENT, 'module': MODULE, 'events': events}
    tmp = RECEIPT.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2) + '\n')
    tmp.replace(RECEIPT)


def identity():
    out = subprocess.run(['ps', '-p', str(PID), '-o', 'ppid=', '-o', 'lstart=', '-o', 'command='], text=True, capture_output=True)
    if out.returncode != 0 or not out.stdout.strip():
        return None
    line = out.stdout.strip()
    if not line.startswith(str(PARENT) + ' '):
        raise RuntimeError('Encard worker parent changed: ' + line)
    if '/check-exact lean4lean ' + MODULE not in line:
        raise RuntimeError('Encard worker command changed: ' + line)
    return line


def free_gib():
    pages = int(subprocess.check_output(['sysctl', '-n', 'vm.stats.vm.v_free_count']))
    page_size = int(subprocess.check_output(['sysctl', '-n', 'hw.pagesize']))
    return pages * page_size / (1024 ** 3)


events = []
original_identity = identity()
if original_identity is None:
    write(events, 'target_already_exited')
    raise SystemExit(0)
events.append({'at': now(), 'event': 'identity_pinned', 'ps': original_identity})
write(events, 'watching')
stopped = False
try:
    while True:
        current = identity()
        if current is None:
            events.append({'at': now(), 'event': 'target_exited'})
            write(events, 'done')
            break
        if current != original_identity:
            raise RuntimeError('Encard worker identity changed')
        source = json.loads(STATUS.read_text())
        headline = json.loads(HEADLINE.read_text())
        free = free_gib()
        if not stopped:
            if source.get('state') != 'running' or not any(x.get('pid') == PID and x.get('module') == MODULE for x in source.get('running', [])):
                raise RuntimeError('Encard worker no longer appears in source status')
            if headline.get('state') != 'running':
                events.append({'at': now(), 'event': 'headline_done_without_pause', 'free_gib': free})
                write(events, 'done')
                break
            if free < 150:
                if identity() != original_identity:
                    raise RuntimeError('Identity changed immediately before SIGSTOP')
                os.kill(PID, signal.SIGSTOP)
                stopped = True
                events.append({'at': now(), 'event': 'sigstop', 'free_gib': free})
                write(events, 'paused')
        elif headline.get('state') != 'running' and free > 170:
            if identity() != original_identity:
                raise RuntimeError('Identity changed immediately before SIGCONT')
            os.kill(PID, signal.SIGCONT)
            events.append({'at': now(), 'event': 'sigcont', 'free_gib': free, 'headline_state': headline.get('state')})
            write(events, 'done')
            break
        time.sleep(2)
except BaseException as exc:
    events.append({'at': now(), 'event': 'error', 'message': str(exc), 'stopped': stopped})
    write(events, 'error')
    raise
