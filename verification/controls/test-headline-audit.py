"""Exercise the headline-audit gates with real Lean output and altered evidence."""
from pathlib import Path
import ast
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
from run_headline_audit import TARGETS, printed_axioms, validate_direct_trace, complete_build_receipts, memory_ready

tc = Path('/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1')
env = os.environ.copy()
env.update(LEAN_NUM_THREADS='1', LEAN_ABORT_ON_PANIC='1')
env['PATH'] = str(tc / 'bin') + ':/tmp/grh-tools/local/bin:/usr/local/bin:/usr/bin:/bin'
env['LD_LIBRARY_PATH'] = str(tc / 'lib/lean') + ':/tmp/grh-tools/local/lib'
base = ['/usr/bin/proccontrol', '-m', 'aslr', '-s', 'disable', str(tc / 'bin/lean.real'), '-j1']
results = []

for name, values, ready in [
    ('ample-free-memory', (280, 210, 160, 192), True),
    ('exact-free-threshold', (192, 192, 160, 192), True),
    ('inactive-pages-do-not-satisfy-free-floor', (280, 80, 160, 192), False),
    ('available-floor-still-applies', (210, 200, 240, 192), False),
]:
    assert memory_ready(*values) is ready
    results.append({'control': name, 'ready': ready})
for name, values in [
    ('negative-observation', (280, -1, 160, 192)),
    ('nan-observation', (float('nan'), 210, 160, 192)),
    ('infinite-threshold', (280, 210, 160, float('inf'))),
    ('zero-threshold', (280, 210, 160, 0)),
]:
    try:
        memory_ready(*values)
    except ValueError:
        results.append({'control': name, 'rejected': True})
    else:
        raise AssertionError(name)

def audit_functions(path):
    return {node.name: ast.dump(node) for node in ast.parse(path.read_text()).body
            if isinstance(node, ast.FunctionDef) and node.name in
            ('printed_axioms', 'validate_direct_trace', 'complete_build_receipts')}

assert audit_functions(repo / 'tools/run_headline_audit.py') == audit_functions(
    repo / 'verification/performance/run_headline_audit-v2.py')
results.append({'control': 'statement-axiom-and-build-evidence-functions-unchanged', 'accepted': True})


def rejected(name, action):
    try:
        action()
    except (ValueError, KeyError) as e:
        results.append({'control': name, 'rejected': True, 'diagnostic': str(e)})
    else:
        raise AssertionError(f'{name} was incorrectly accepted')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


with tempfile.TemporaryDirectory(prefix='headline-audit-controls-') as tmp:
    root = Path(tmp)
    env['LEAN_PATH'] = str(root)
    fixture = 'import Init\n'
    for index, target in enumerate(TARGETS):
        proof = 'Classical.choice ⟨True.intro⟩' if index == 0 else 'True.intro'
        fixture += f'theorem {target} : True := {proof}\n'
    for target in TARGETS:
        fixture += f'example : True := {target}\n#print axioms {target}\n'
    (root / 'HeadlineControl.lean').write_text(fixture)
    (repo / 'verification/controls/HeadlineControl.lean').write_text(fixture)
    valid = subprocess.run(base + ['-o', 'HeadlineControl.olean', 'HeadlineControl.lean'],
                           cwd=root, env=env, capture_output=True, text=True)
    output = valid.stdout + valid.stderr
    (repo / 'verification/controls/headline-valid.log').write_text(output)
    assert valid.returncode == 0, output
    printed = printed_axioms(output)
    assert printed[TARGETS[0]] == ['Classical.choice'] and all(not printed[t] for t in TARGETS[1:])
    results.append({'control': 'actual-five-bindings-and-printed-axioms', 'accepted': True})
    trace = subprocess.run(base + ['--run', str(repo / 'tools/AuditAxioms.lean'), 'HeadlineControl', *TARGETS],
                           cwd=root, env=env, capture_output=True, text=True)
    (repo / 'verification/controls/headline-direct.log').write_text(trace.stdout + trace.stderr)
    assert trace.returncode == 0, trace.stdout + trace.stderr
    core = json.loads((repo / 'verification/controls/axiom-closed-theorem.log').read_text())['environment_axioms']
    direct = validate_direct_trace(trace.stdout, printed, core, module='HeadlineControl')
    results.append({'control': 'actual-direct-trace-agrees', 'accepted': True})
    (root / 'WrongBinding.lean').write_text('import HeadlineControl\nexample : False := riemannHypothesis\n')
    wrong = subprocess.run(base + ['WrongBinding.lean'], cwd=root, env=env, capture_output=True, text=True)
    (repo / 'verification/controls/headline-wrong-binding.log').write_text(wrong.stdout + wrong.stderr)
    assert wrong.returncode != 0 and 'type mismatch' in (wrong.stdout + wrong.stderr).lower()
    results.append({'control': 'actual-wrong-statement-binding', 'rejected': True, 'rc': wrong.returncode})
    rejected('missing-printed-target', lambda: printed_axioms(output.replace(TARGETS[-1], 'otherTarget')))
    rejected('repeated-printed-target', lambda: printed_axioms(output + output))
    rejected('forbidden-printed-axiom', lambda: printed_axioms(output.replace('Classical.choice', 'sorryAx')))
    def trace_case(name, mutate):
        bad = copy.deepcopy(direct)
        mutate(bad)
        rejected(name, lambda: validate_direct_trace(json.dumps(bad), printed, core, module='HeadlineControl'))
    trace_case('trace-missing-target', lambda x: x['targets'].pop())
    trace_case('trace-cached-extension-used', lambda x: x.update(cached_axiom_extension_used=True))
    trace_case('trace-claims-wrong-module', lambda x: x.update(module='Main'))
    trace_case('trace-disagrees-with-printed-axioms', lambda x: x['targets'][0].update(axioms=[]))
    trace_case('trace-forbidden-axiom-under-success-flag', lambda x: x['targets'][0].update(axioms=['sorryAx']))
    trace_case('trace-extra-environment-axiom', lambda x: x['environment_axioms'].append({'name': 'extra', 'module': 'Main'}))

    run = root / 'receipt-fixture'
    (run / 'lib').mkdir(parents=True)
    main = run / 'lib/Main.olean'
    main.write_bytes(b'evidence-audit fixture, not a Lean proof')
    sources = [{'module': name, 'sha256': name + '-source'} for name in ('Main', 'Dependency')]
    manifest = run / 'source-manifest.jsonl'
    manifest.write_text(''.join(json.dumps(r) + '\n' for r in sources))
    identity = {'source_modules': 2, 'source_manifest': sha(manifest)}
    rows = [{'stage': 'build', 'module': r['module'], 'rc': 0, 'input_sha256': r['sha256'],
             'artifact_sha256': sha(main)} for r in sources]
    def write(items):
        (run / 'receipts.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in items))
    write(rows)
    complete_build_receipts(run, identity)
    results.append({'control': 'complete-build-evidence-fixture', 'accepted': True})
    write(rows[:1])
    rejected('Main-file-with-incomplete-build-coverage', lambda: complete_build_receipts(run, identity))
    bad = copy.deepcopy(rows)
    bad[1]['rc'] = 1
    write(bad)
    rejected('failed-build-receipt', lambda: complete_build_receipts(run, identity))
    bad = copy.deepcopy(rows)
    bad[1]['input_sha256'] = 'changed'
    write(bad)
    rejected('changed-source-receipt', lambda: complete_build_receipts(run, identity))
    write(rows)
    main.write_bytes(b'changed artifact')
    rejected('changed-Main-artifact', lambda: complete_build_receipts(run, identity))

    # This real run is still incomplete. The nonwaiting CLI must stop before
    # compiling or asserting anything about the submitted headline proofs.
    actual = Path('/home/jake/codex/grh/runs/parallel/full')
    gate = subprocess.run([sys.executable, str(repo / 'tools/run_headline_audit.py'), str(actual),
                           '--output-dir', str(root / 'not-ready'), '--minimum-available-gib', '1',
                           '--minimum-free-gib', '1'],
                          env=env, capture_output=True, text=True)
    (repo / 'verification/controls/headline-not-ready.log').write_text(gate.stdout + gate.stderr)
    gate_status = json.loads((root / 'not-ready/status.json').read_text())
    waiting = json.loads(gate.stdout.splitlines()[0])
    assert waiting['source_process_live'] is True, waiting
    assert str(actual) in waiting['source_process_evidence']
    results.append({'control': 'actual-running-scheduler-identity', 'accepted': True})
    assert gate.returncode != 0 and gate_status['accepted'] is False and not (root / 'not-ready/stages.json').exists()
    results.append({'control': 'actual-incomplete-run-stops-before-audit', 'rejected': True})

report = {'checked_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'passed': True,
          'driver_sha256': sha(repo / 'tools/run_headline_audit.py'), 'controls': results,
          'scope': 'Control fixtures and orchestration gates only; the submitted Main has not been audited by this test.'}
(repo / 'verification/headline-audit-controls.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report, indent=2))
