#!/usr/bin/env python3
"""Check exporter launch gates without starting the full exporter."""
import datetime
import json
from pathlib import Path
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(repo / 'tools'))
import run_source_export as export

base = repo / 'verification/export-reproduction'
cases = []
for name, observed, limits, accepted in [
    ('ample_free_memory', {'available_gib': 280, 'free_gib': 210}, (160, 192), True),
    ('threshold_boundary', {'available_gib': 192, 'free_gib': 192}, (160, 192), True),
    ('inactive_pages_cannot_replace_free_pages', {'available_gib': 280, 'free_gib': 80}, (160, 192), False),
    ('independent_available_requirement', {'available_gib': 210, 'free_gib': 200}, (240, 192), False),
    ('negative_measurement', {'available_gib': 280, 'free_gib': -1}, (160, 192), False),
    ('nan_measurement', {'available_gib': float('nan'), 'free_gib': 210}, (160, 192), False),
    ('infinite_threshold', {'available_gib': 280, 'free_gib': 210}, (160, float('inf')), False),
    ('zero_threshold', {'available_gib': 280, 'free_gib': 210}, (160, 0), False),
]:
    try:
        export.require_memory(observed, *limits)
    except ValueError as error:
        assert not accepted, name
        cases.append({'case': name, 'rejected': True, 'reason': str(error)})
    else:
        assert accepted, name
        cases.append({'case': name, 'accepted': True})

# Reuse actual previously exported fixtures; neither checker nor exporter changed.
fixtures = base / 'controls'
reference = export.fingerprint(fixtures / 'tree/fixture.ndjson')
comparisons = {
    'identical': export.comparison(reference, export.fingerprint(fixtures / 'alternate-package/fixture.ndjson')),
    'metadata_only': export.comparison(reference, export.fingerprint(fixtures / 'metadata-only.ndjson')),
    'changed_definition': export.comparison(reference, export.fingerprint(fixtures / 'changed-definition/fixture.ndjson')),
}
original = json.loads((base / 'orchestration-controls.json').read_text())
assert comparisons == original['comparison_controls']
workspace = repo.parent
with tempfile.TemporaryDirectory(prefix='grh-export-gate-control-') as temporary:
    out = Path(temporary) / 'source-export'
    command = [sys.executable, str(repo / 'tools/run_source_export.py'),
               str(workspace / 'runs/parallel/full'),
               '--build-receipt', str(base / 'build.json'), '--controls', str(base / 'controls.json'),
               '--targets', str(base / 'export-targets.txt'),
               '--published-fingerprint', str(base / 'published-fingerprint.json'),
               '--output-dir', str(out)]
    proc = subprocess.run(command, capture_output=True, text=True)
    assert proc.returncode != 0 and 'source build/replay scheduler has not finished' in proc.stderr
    assert not out.exists()
    (base / 'memory-gate-incomplete-control.stdout').write_text(proc.stdout)
    (base / 'memory-gate-incomplete-control.stderr').write_text(proc.stderr)

actual = {'available_gib': export.available_gib(), 'free_gib': export.free_gib()}
assert actual['free_gib'] > 0
result = {'checked_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'passed': True,
          'driver_sha256': export.sha(repo / 'tools/run_source_export.py'),
          'previous_driver_sha256': export.sha(base / 'run_source_export-v1.py'),
          'guard_helper_sha256': export.sha(repo / 'tools/guard_source_memory.py'),
          'control_script_sha256': export.sha(Path(__file__)), 'memory_cases': cases,
          'actual_memory_observation': actual, 'comparison_controls': comparisons,
          'actual_incomplete_run_rejected': True, 'full_export_started': False,
          'scope': 'Resource and readiness controls only; no full-source export or proof verdict.'}
export.save(base / 'memory-gate-controls.json', result)
export.save(base / 'orchestration-controls.json', {
    'checked_at': result['checked_at'], 'passed': True,
    'driver_sha256': result['driver_sha256'], 'comparison_controls': comparisons,
    'actual_incomplete_run_gate': 'source build/replay scheduler has not finished',
    'memory_gate_controls_sha256': export.sha(base / 'memory-gate-controls.json'),
    'previous_controls_sha256': export.sha(base / 'orchestration-controls-v1.json'),
    'scope': 'Current driver controls: actual exported comparison fixtures, resource gates, '
             'and rejection of the unfinished source scheduler. No full-source export started.'})
print(json.dumps(result))
