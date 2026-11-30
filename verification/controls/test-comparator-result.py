"""Control the terminal-result reader without modifying an active verifier."""
from pathlib import Path
import copy
import datetime
import hashlib
import json
import os
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(repo / 'tools'))
from audit_comparator_result import terminal_verdict, validate_config, rehash_export, TARGETS

lines = ['WARNING: Sandbox disabled, this run is not trustworthy.',
         'Running Lean default kernel on solution',
         'Lean default kernel accepts the solution', 'Your solution is okay!']
body = '\n'.join(lines) + '\n'
results = []
for suffix in ['exit_code=0\n', 'exit_code=0\\n']:
    assert terminal_verdict(body + suffix)['rc'] == 0
    results.append({'control':'valid-terminal-status-' + repr(suffix), 'accepted':True})

def rejected(name, action):
    try:
        action()
    except ValueError as error:
        results.append({'control':name, 'rejected':True, 'diagnostic':str(error)})
    else:
        raise AssertionError(f'incorrectly accepted {name}')

rejected('still-running-log', lambda: terminal_verdict('\n'.join(lines[:2])))
rejected('missing-exit-status', lambda: terminal_verdict(body))
rejected('nonzero-exit-after-success-words', lambda: terminal_verdict(body + 'exit_code=1\n'))
rejected('signal-exit', lambda: terminal_verdict(body + 'exit_code=139\n'))
rejected('missing-native-pass', lambda: terminal_verdict(body.replace(lines[2]+'\n','')+'exit_code=0\n'))
rejected('missing-overall-pass', lambda: terminal_verdict(body.replace(lines[3]+'\n','')+'exit_code=0\n'))
rejected('repeated-exit', lambda: terminal_verdict(body + 'exit_code=0\nexit_code=0\n'))
rejected('repeated-success', lambda: terminal_verdict(body + lines[3] + '\nexit_code=0\n'))
rejected('wrong-stage-order', lambda: terminal_verdict('\n'.join(reversed(lines))+'\nexit_code=0\n'))
rejected('rejection-plus-success', lambda: terminal_verdict(body+'Lean default kernel rejected the solution\nexit_code=0\n'))
rejected('unexpected-kernel', lambda: terminal_verdict(body+'Running extra kernel on solution\nexit_code=0\n'))
rejected('trailing-output-after-status', lambda: terminal_verdict(body+'exit_code=0\nextra\n'))

# Read actual output from tiny positive/negative Comparator fixtures. These
# are separate processes and do not touch the ongoing full-export verifier.
tc = Path('/tmp/grh-lean-source/lean4-4.36.0/build/release/stage1')
fixtures = Path('/tmp/grh-verify/comparator-smoke')
env = os.environ.copy()
env.update(PATH=str(tc/'bin')+':/tmp/grh-tools/local/bin:'+env.get('PATH',''),
           LD_LIBRARY_PATH='/tmp/grh-tools/local/lib:'+str(tc/'lib/lean'), LEAN_ABORT_ON_PANIC='1')
for label, name, expected in [('valid','Solution.export',0), ('wrong-statement','Wrong.export',1)]:
    command = [str(tc/'bin/lake'),'comparator','--config',str(fixtures/'config.json'),
               '--challenge-from-export',str(fixtures/'Challenge.export'),
               '--solution-from-export',str(fixtures/name),'--inadvisably-no-sandbox']
    proc = subprocess.run(command,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    assert proc.returncode == expected, proc.stdout
    transcript = proc.stdout + f'exit_code={proc.returncode}\\n'
    log = repo/f'verification/controls/comparator-result-{label}.log'
    log.write_text(transcript)
    if expected == 0:
        assert terminal_verdict(transcript)['rc'] == 0
        results.append({'control':'actual-tiny-comparator-acceptance','accepted':True,
                        'log_sha256':hashlib.sha256(log.read_bytes()).hexdigest()})
    else:
        rejected('actual-tiny-comparator-wrong-statement', lambda:terminal_verdict(transcript))

config = {'challenge_module':'Challenge', 'solution_module':'Main', 'theorem_names':TARGETS,
          'permitted_axioms':['propext','Quot.sound','Classical.choice']}
validate_config(config)
results.append({'control':'exact-five-target-config', 'accepted':True})
for name, mutate in [
    ('missing-target', lambda c:c['theorem_names'].pop()),
    ('additional-forbidden-axiom', lambda c:c['permitted_axioms'].append('sorryAx')),
    ('additional-kernel', lambda c:c.update(external_kernels={'extra':['other']})),
    ('wrong-solution-module', lambda c:c.update(solution_module='Other'))]:
    altered = copy.deepcopy(config)
    mutate(altered)
    rejected(name, lambda:validate_config(altered))

with tempfile.TemporaryDirectory(prefix='comparator-result-controls-') as tmp:
    root = Path(tmp)
    data = b'tiny export-integrity fixture; not a Lean proof'
    export = root / 'fixture.ndjson'
    export.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    assert rehash_export(export,len(data),digest)['sha256'] == digest
    results.append({'control':'actual-small-file-rehash', 'accepted':True})
    rejected('changed-export-size', lambda:rehash_export(export,len(data)+1,digest))
    export.write_bytes(b'X'+data[1:])
    rejected('changed-export-content-same-size', lambda:rehash_export(export,len(data),digest))

    # The actual ongoing run must remain pending, with no successful result.
    command = [sys.executable, str(repo/'tools/audit_comparator_result.py'),
        '--work-dir','/tmp/grh-verify',
        '--toolchain','/tmp/grh-lean-source/lean4-4.36.0/build/release/stage1',
        '--parent-pid','9673','--kernel-pid','20061','--shell-pid','9672',
        '--output-dir',str(root/'live-control')]
    proc = subprocess.run(command,capture_output=True,text=True)
    (repo/'verification/controls/comparator-result-pending.log').write_text(proc.stdout+proc.stderr)
    assert proc.returncode == 1, proc.stdout+proc.stderr
    state = json.loads((root/'live-control/status.json').read_text())
    assert state['state']=='waiting' and state['accepted'] is False
    assert set(state['live_original_pids'])=={'9672','9673','20061'}
    assert not (root/'live-control/result.json').exists()
    identity = json.loads((root/'live-control/identity.json').read_text())
    assert any(Path(p).name=='libleanshared.so' for p in identity['shared_libraries_observed'])
    assert any(Path(p).name.startswith('libuv.so') for p in identity['shared_libraries_observed'])
    assert all(p in identity['frozen_inputs'] for p in identity['shared_libraries_observed'])
    results.append({'control':'actual-mapped-libraries-captured', 'accepted':True,
                    'libraries':len(identity['shared_libraries_observed'])})
    results.append({'control':'actual-live-run-cannot-pass', 'rejected':True})

report = {'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'passed':True,
          'reader_sha256':hashlib.sha256((repo/'tools/audit_comparator_result.py').read_bytes()).hexdigest(),
          'controls':results,
          'initial_fixture_launch_note':'The first added tiny-run control lacked the local Git directory on PATH and stopped before verification; its log is preserved. The corrected environment matches the active run.',
          'scope':'Transcript/configuration and small-file integrity controls, plus an actual pending-run gate. No full-export acceptance is claimed.'}
(repo/'verification/comparator-result-controls.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
