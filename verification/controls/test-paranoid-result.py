#!/usr/bin/env python3
"""Small evidence-reader controls, not a verdict on the full proof."""
import copy
import datetime
import json
from pathlib import Path
import subprocess
import sys

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'tools'))
import audit_paranoid_result as audit

base = REPO / 'verification'
observation = json.loads((base / 'paranoid-runtime-observation.json').read_text())
current = json.loads((base / 'paranoid-full.json').read_text())
solution = Path('/tmp/grh-verify/solution.ndjson')
valid_log = (base / 'paranoid-proof-control-valid.log').read_text()
invalid_log = (base / 'paranoid-proof-control-invalid.log').read_text()
fixture = current | {'state': 'finished', 'rc': 0, 'finished': audit.now(),
                     'input_metadata_unchanged': True, 'checker_unchanged': True}
audit.validate_terminal(fixture, observation, valid_log, solution)
results = [{'control': 'synthetic_terminal_receipt_with_actual_small_valid_log', 'accepted': True}]


def reject(name, receipt, log=valid_log, seen=observation):
    try:
        audit.validate_terminal(receipt, seen, log, solution)
    except (ValueError, KeyError) as error:
        results.append({'control': name, 'rejected': True, 'reason': str(error)})
    else:
        raise AssertionError(name + ' was incorrectly accepted')


reject('actual_live_receipt', current)
for name, changes in [
    ('nonzero_exit', {'rc': 1}), ('signal_exit', {'rc': -6}),
    ('changed_input', {'input_metadata_unchanged': False}),
    ('changed_checker', {'checker_unchanged': False}),
    ('wrong_pid', {'pid': -1}), ('wrong_checker_hash', {'checker_sha256': '0' * 64}),
    ('wrong_command', {'command': ['other-checker', '--from-export', str(solution)]}),
    ('terminal_before_runtime_observation', {'finished': current['started']}),
]:
    reject(name, fixture | changes)
for name, log in [('empty_log', ''), ('invalid_proof_log', invalid_log),
                  ('duplicate_acceptance', valid_log + valid_log),
                  ('acceptance_then_quotient_rejection', valid_log + 'Quotient post-check rejects the solution: mismatch\n')]:
    reject(name, fixture, log)
changed = copy.deepcopy(fixture)
changed['input']['sha256'] = '0' * 64
reject('different_export', changed)

out = base / 'controls/paranoid-observer-pending'
command = [sys.executable, str(REPO / 'tools/audit_paranoid_result.py'),
           '--verification-dir', str(base), '--solution', str(solution),
           '--wrapper', '/tmp/grh-verify/run-paranoid.py', '--parent-pid', '17650',
           '--output-dir', str(out)]
proc = subprocess.run(command, capture_output=True, text=True)
(base / 'controls/paranoid-observer-pending.stdout').write_text(proc.stdout)
(base / 'controls/paranoid-observer-pending.stderr').write_text(proc.stderr)
assert proc.returncode == 1 and not proc.stderr
state = json.loads((out / 'status.json').read_text())
assert state['state'] == 'waiting' and state['accepted'] is False and state['live_original_pids']
assert not (out / 'result.json').exists() and not (base / 'paranoid-runtime-final.json').exists()
results.append({'control': 'actual_live_process_without_wait', 'rc': proc.returncode,
                'status': state, 'final_receipt_created': False})
result = {'checked_at': audit.now(), 'accepted': True,
          'scope': 'Evidence-reader controls only; the full paranoid replay remains pending.',
          'tool_sha256': audit.sha(REPO / 'tools/audit_paranoid_result.py'),
          'control_script_sha256': audit.sha(Path(__file__)), 'controls': results}
(base / 'paranoid-result-controls.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
