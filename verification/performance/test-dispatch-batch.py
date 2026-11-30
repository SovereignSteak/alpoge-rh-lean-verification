"""Test scheduler dispatch using explicitly synthetic compiler/checker fixtures.

No generated artifact in this test is a Lean proof. Real proof commands remain
byte-for-byte unchanged, checked by restricting the candidate's source diff.
"""
from pathlib import Path
import collections
import datetime
import hashlib
import json
import subprocess
import sys
import tempfile
import time

repo = Path(__file__).resolve().parents[2]
old = repo / 'verification/performance/verify_parallel-v2.py'
if not old.exists(): old = repo / 'tools/verify_parallel.py'
candidate = Path(sys.argv[1]) if len(sys.argv) > 1 else repo / 'tools/verify_parallel.py'
expected = old.read_text().replace(
    "'memory_reserve_gib': args.memory_reserve_gib}",
    "'memory_reserve_gib': args.memory_reserve_gib, 'launch_batch': 4}").replace(
    'for _ in range(min(slots, 4)):',
    "for _ in range(min(slots, max(1, int(control['launch_batch'])))):")
assert expected == candidate.read_text(), 'candidate changes more than dispatch batch size'
results = []
with tempfile.TemporaryDirectory(prefix='dispatch-controls-') as tmp:
    root = Path(tmp)
    source, tc = root / 'source', root / 'toolchain'
    (source / 'src').mkdir(parents=True)
    (tc / 'bin').mkdir(parents=True)
    (tc / 'lib/lean').mkdir(parents=True)
    (source / 'lake-manifest.json').write_text('{"packages": []}')
    for i in range(24):
        (source / f'src/Part{i}.lean').write_text('-- Synthetic dispatch fixture\n')
    (source / 'src/Main.lean').write_text(''.join(f'import Part{i}\n' for i in range(24)))
    compiler = tc / 'bin/lean'
    compiler.write_text('''#!/usr/local/bin/python3.12
import pathlib,sys,time
if '--version' in sys.argv:
    print('SYNTHETIC scheduler control, not Lean'); raise SystemExit(0)
time.sleep(0.05)
pathlib.Path(sys.argv[sys.argv.index('-o')+1]).write_bytes(b'SYNTHETIC artifact, not a proof')
''')
    compiler.chmod(0o755)
    checker = root / 'checker'
    checker.write_text('''#!/usr/local/bin/python3.12
import json,sys,time
time.sleep(0.05)
print(json.dumps({'module':sys.argv[2], 'engine':sys.argv[1], 'accepted':True, 'declarations':1}))
''')
    checker.chmod(0o755)
    for batch, cap in [(4, 8), (8, 8), (8, 3)]:
        run = root / f'batch{batch}-cap{cap}'
        run.mkdir()
        (run / 'control.json').write_text(json.dumps(
            {'jobs':cap, 'check_jobs':2, 'memory_reserve_gib':0, 'launch_batch':batch}))
        command = [sys.executable, str(candidate), '--source', str(source),
                   '--toolchain', str(tc), '--checker', str(checker), '--run-dir', str(run),
                   '--launcher', 'posix_spawn']
        began = time.monotonic()
        proc = subprocess.run(command, capture_output=True, text=True, timeout=90)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        elapsed = time.monotonic() - began
        rows = [json.loads(line) for line in (run / 'receipts.jsonl').read_text().splitlines()]
        assert len(rows) == 75 and all(row['rc'] == 0 for row in rows)
        assert collections.Counter(row['stage'] for row in rows) == {'build':25, 'lean':25, 'lean4lean':25}
        active, peak, built = set(), 0, set()
        for event in map(json.loads, (run / 'events.jsonl').read_text().splitlines()):
            key = (event['stage'], event['module'])
            if event['event'] == 'start':
                assert key not in active
                if event['stage'] != 'build':
                    assert event['module'] in built
                elif event['module'] == 'Main':
                    assert len(built) == 24
                active.add(key)
                peak = max(peak, len(active))
                assert peak <= cap
            else:
                active.remove(key)
                if event['stage'] == 'build': built.add(event['module'])
        assert not active and len(built) == 25
        results.append({'launch_batch':batch, 'worker_cap':cap, 'seconds':elapsed,
                        'peak_active':peak, 'synthetic_receipts':len(rows),
                        'dependency_order_preserved':True, 'worker_cap_respected':True})
report = {'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(), 'passed':True,
          'old_runner_sha256':hashlib.sha256(old.read_bytes()).hexdigest(),
          'candidate_sha256':hashlib.sha256(candidate.read_bytes()).hexdigest(),
          'exact_diff_confined_to_dispatch_limit':True, 'trials':results,
          'scope':'Synthetic orchestration controls only; no Lean proof result or real-workload speedup is claimed.'}
(repo / 'verification/performance/dispatch-controls.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
