#!/usr/local/bin/python3.12
"""Restoration controls; never changes a real sysctl."""
import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import tempfile

SCRIPT = Path(__file__).with_name('trial-arc-free-target.py')
spec = importlib.util.spec_from_file_location('arc_trial', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
OLD, NEW = 2446584, 29360128
passed = []


def exercise(name, fault=None):
    state, writes, events = [OLD], [], []
    if fault == 'preflight':
        state[0] = OLD + 1

    def setter(value):
        writes.append(value)
        if value == NEW and fault == 'permission':
            raise PermissionError('simulated denial before mutation')
        state[0] = value
        if value == NEW and fault == 'after_set':
            raise RuntimeError('simulated lost command response')

    raised = None
    try:
        with module.temporary_target(lambda: state[0], setter, NEW, OLD,
                                     lambda kind, data: events.append((kind, data))):
            assert state[0] == NEW
            if fault == 'body':
                raise RuntimeError('simulated observation failure')
            if fault == 'operator':
                state[0] = NEW + 1
    except Exception as exc:
        raised = exc
    if fault == 'operator':
        assert raised and state[0] == NEW + 1 and writes == [NEW]
        assert events[-1][0] == 'restoration_conflict'
    elif fault == 'preflight':
        assert raised and state[0] == OLD + 1 and not writes
    else:
        assert state[0] == OLD
        assert events[-1] == ('restoration', {'old': OLD, 'observed': OLD, 'restored': True})
        assert (raised is None) == (fault is None)
        if fault != 'permission':
            assert writes == [NEW, OLD]
    passed.append(name)


for name, fault in [('success', None), ('observation_failure', 'body'),
                    ('permission_denied', 'permission'),
                    ('set_succeeded_but_response_failed', 'after_set'),
                    ('concurrent_operator_change_preserved', 'operator'),
                    ('changed_baseline_rejected', 'preflight')]:
    exercise(name, fault)

with tempfile.TemporaryDirectory(prefix='grh-arc-restoration-control-') as temp:
    statefile = Path(temp) / 'target.txt'
    statefile.write_text(str(OLD))
    code = '''
import importlib.util,pathlib,signal,sys,time
spec=importlib.util.spec_from_file_location('arc_trial',sys.argv[1])
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
p=pathlib.Path(sys.argv[2]); signal.signal(signal.SIGTERM,m.interrupted)
try:
    with m.temporary_target(lambda:int(p.read_text()),lambda v:p.write_text(str(v)),29360128,2446584,lambda *a:None):
        print('ready',flush=True)
        time.sleep(20)
except InterruptedError:
    pass
'''
    child = subprocess.Popen([sys.executable, '-u', '-c', code, str(SCRIPT), str(statefile)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ)
            assert selector.select(timeout=5), 'Control child did not become ready'
        assert child.stdout.readline().strip() == 'ready'
        assert statefile.read_text() == str(NEW)
        child.send_signal(signal.SIGTERM)
        stdout, stderr = child.communicate(timeout=5)
        assert child.returncode == 0, stderr
        assert statefile.read_text() == str(OLD)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    passed.append('actual_child_sigterm_restores')

result = {'finished': datetime.datetime.now(datetime.timezone.utc).isoformat(),
          'scope': 'Simulated setting and real control-child interruption only; no live sysctl changes or proof verdict.',
          'accepted': True, 'cases': passed,
          'trial_script_sha256': hashlib.sha256(SCRIPT.read_bytes()).hexdigest(),
          'controls_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
out = SCRIPT.parents[1] / 'performance/arc-free-target-trial-controls.json'
out.write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
