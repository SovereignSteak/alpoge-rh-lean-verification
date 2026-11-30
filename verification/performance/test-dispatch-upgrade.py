"""Check a runner-only upgrade against copied current receipts and supplements."""
from pathlib import Path
import copy
import datetime
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[2]
live = Path('/home/jake/codex/grh/runs/parallel/full')
candidate = Path(sys.argv[1]) if len(sys.argv) > 1 else repo / 'tools'
def sha(data): return hashlib.sha256(data).hexdigest()

with tempfile.TemporaryDirectory(prefix='dispatch-upgrade-controls-') as tmp:
    run = Path(tmp)
    for name in ('source-manifest.jsonl', 'dependency-manifest.jsonl', 'config.json', 'status.json'):
        shutil.copy2(live / name, run / name)
    (run / 'logs').symlink_to(live / 'logs', target_is_directory=True)
    shutil.copytree(live / 'duplicate-replay', run / 'duplicate-replay')
    journal = (live / 'receipts.jsonl').read_bytes()
    journal = journal[:journal.rfind(b'\n') + 1]
    (run / 'receipts.jsonl').write_bytes(journal)
    old = json.loads((live / 'identity.json').read_text())
    new = old | {'runner':sha((candidate / 'verify_parallel.py').read_bytes())}
    (run / 'identity.json').write_text(json.dumps(new))
    history = json.loads((live / 'runner-upgrades.json').read_text())
    history.append({'old_identity':old, 'new_identity':new,
                    'previous_runner':str(repo / 'tools/verify_parallel.py'),
                    'receipt_journal_bytes_before_resume':len(journal),
                    'receipt_journal_sha256_before_resume':sha(journal)})
    def write_history(value):
        (run / 'runner-upgrades.json').write_text(json.dumps(value))
    def audit(name, expect_errors):
        result = subprocess.run([sys.executable, str(candidate / 'audit_run.py'), str(run)],
                                capture_output=True, text=True)
        assert result.returncode == 1, result.stderr
        answer = json.loads(result.stdout)
        assert bool(answer['errors']) == expect_errors, answer
        assert answer['module_checks_complete'] is False
        return {'control':name, 'errors':answer['errors'],
                'supplemental_duplicate_replays':answer['supplemental_duplicate_replays'],
                'module_checks_complete':answer['module_checks_complete']}
    write_history(history)
    results = [audit('valid-two-upgrade-chain-preserves-supplement', False)]
    assert results[-1]['supplemental_duplicate_replays'] == 42
    write_history(history[:-1])
    results.append(audit('missing-runner-transition', True))
    bad = copy.deepcopy(history)
    bad[-1]['old_identity']['checker'] = 'altered-checker'
    write_history(bad)
    results.append(audit('changed-proof-input-in-history', True))
    bad = copy.deepcopy(history)
    bad[-1]['receipt_journal_sha256_before_resume'] = '0' * 64
    write_history(bad)
    results.append(audit('changed-preserved-journal', True))
    write_history(history)
    supplemental_path = run / 'duplicate-replay/identity.json'
    supplemental = json.loads(supplemental_path.read_text())
    bad = copy.deepcopy(supplemental)
    bad['main_run_identity']['runner'] = 'unrecorded-runner'
    supplemental_path.write_text(json.dumps(bad))
    results.append(audit('unrecorded-supplemental-runner', True))
    bad = copy.deepcopy(supplemental)
    bad['main_run_identity']['checker'] = 'altered-checker'
    supplemental_path.write_text(json.dumps(bad))
    results.append(audit('changed-supplemental-proof-input', True))

report = {'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(), 'passed':True,
          'candidate_hashes':{name:sha((candidate / name).read_bytes()) for name in
                              ('verify_parallel.py', 'audit_run.py', 'audit_duplicate_replays.py')},
          'controls':results,
          'scope':'Copied receipt and upgrade evidence only; the live runner remains unchanged during these tests.'}
(repo / 'verification/performance/dispatch-upgrade-controls.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
