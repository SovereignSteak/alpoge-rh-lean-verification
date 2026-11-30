#!/usr/bin/env python3
"""Audit the five main-scheduler fuel retries; this is not a full-run audit."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import shutil


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('output_dir', type=Path)
    args = parser.parse_args()
    run, out = args.run_dir.resolve(), args.output_dir.resolve()
    report = Path(__file__).resolve().parents[2]
    diagnostic_path = report / 'verification/timeout-diagnostics/evidence-audit.json'
    diagnostic = json.loads(diagnostic_path.read_text())
    assert diagnostic['accepted'] and diagnostic['diagnostic_replays_accepted'] == 5
    assert not out.exists(), 'preserve earlier evidence; use a new output directory'
    for name, digest in diagnostic['frozen_inputs'].items():
        assert sha(Path(name)) == digest, ('frozen input changed', name)
    identity = json.loads((run / 'identity.json').read_text())
    config = json.loads((run / 'config.json').read_text())
    assert sha(report / 'tools/verify_parallel.py') == identity['runner']
    assert sha(Path(config['checker'])) == identity['checker']
    expected = {item['module']: item for item in diagnostic['modules']}
    assert len(expected) == 5
    data = (run / 'receipts.jsonl').read_bytes()
    data = data[:data.rfind(b'\n') + 1]
    selected = [row for line in data.splitlines()
                if (row := json.loads(line))['module'] in expected]
    assert len(selected) == 20
    records = {(row['module'], row['stage']): row for row in selected}
    assert len(records) == 20
    modules = []
    logs = {}
    for module, inventory in sorted(expected.items()):
        rows = {stage: records[module, stage]
                for stage in ('build', 'lean', 'lean4lean', 'lean4lean-high')}
        assert all(row['runner_sha256'] == identity['runner'] for row in rows.values())
        assert rows['build']['rc'] == rows['lean']['rc'] == rows['lean4lean-high']['rc'] == 0
        assert rows['lean4lean']['rc'] != 0
        source = Path(config['source']) / 'src' / (module.replace('.', '/') + '.lean')
        artifact = run / 'lib' / (module.replace('.', '/') + '.olean')
        assert sha(source) == rows['build']['input_sha256']
        digest = sha(artifact)
        assert all(row['artifact_sha256'] == digest for row in rows.values())
        for stage, row in rows.items():
            if stage != 'build':
                assert row['input_sha256'] == digest
            relative = Path(row['log'])
            assert not relative.is_absolute() and '..' not in relative.parts
            path = run / relative
            text = path.read_text()
            logs[row['log']] = sha(path)
            if stage in ('lean', 'lean4lean-high'):
                result = json.loads(text.splitlines()[-1])
                assert result['accepted'] is True and result['module'] == module
                assert result['engine'] == stage and result['declarations'] == row['declarations']
            if stage == 'lean4lean':
                assert 'deterministic timeout' in text
        assert rows['lean']['declarations'] == inventory['stored_entries']
        assert rows['lean4lean-high']['declarations'] == inventory['safe_declaration_additions']
        modules.append({'module': module, 'source_sha256': sha(source),
                        'artifact_sha256': digest, 'finished': rows['lean4lean-high']['finished'],
                        'safe_declaration_additions': rows['lean4lean-high']['declarations'],
                        'main_retry_receipt': rows['lean4lean-high']})
    out.mkdir(parents=True)
    for name, digest in logs.items():
        destination = out / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(run / name, destination)
        assert sha(destination) == digest
    (out / 'receipts.json').write_text(json.dumps(selected, indent=2) + '\n')
    result = {'checked_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'accepted': True, 'main_scheduler_retries_accepted': len(modules),
              'safe_declaration_additions': sum(m['safe_declaration_additions'] for m in modules),
              'scope': 'Five main-scheduler retry receipts and their original build/native/default records. '
                       'Sources, artifacts, logs, and previously frozen checker/runtime inputs were rehashed. '
                       'Imported artifacts still require the full final file audit; whole-project completion is not claimed.',
              'script_sha256': sha(Path(__file__)), 'diagnostic_evidence_sha256': sha(diagnostic_path),
              'receipt_journal_prefix_bytes': len(data),
              'receipt_journal_prefix_sha256': hashlib.sha256(data).hexdigest(),
              'selected_receipts_sha256': sha(out / 'receipts.json'),
              'identity': identity, 'log_sha256': logs,
              'previously_frozen_inputs_rehashed': diagnostic['frozen_inputs'], 'modules': modules}
    (out / 'evidence-audit.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'accepted': True, 'main_scheduler_retries_accepted': len(modules),
                      'last_retry_finished': max(m['finished'] for m in modules),
                      'evidence': str(out / 'evidence-audit.json')}))


if __name__ == '__main__':
    main()
