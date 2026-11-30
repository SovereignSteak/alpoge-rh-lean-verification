#!/usr/bin/env python3
"""Package report, website payload, original source, and a labeled run snapshot.

Run from the workspace containing HANDOFF.md and the report repository directory.
The bundle intentionally excludes compiled outputs and the 61 GB proof export.
"""
import argparse
import datetime
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import tempfile
import zipfile


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def copy_journal(source, dest):
    # Capture a fixed byte length and exclude an in-flight final record.
    with source.open('rb') as f:
        data = f.read(source.stat().st_size)
    end = data.rfind(b'\n') + 1
    dest.write_bytes(gzip.compress(data[:end], mtime=0))
    return data[:end]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--workspace', type=Path, default=Path.cwd())
    ap.add_argument('--run-dir', type=Path, required=True)
    ap.add_argument('--output', type=Path, required=True)
    args = ap.parse_args()
    root, run = args.workspace.resolve(), args.run_dir.resolve()
    source_archive = root / 'inputs/lean-original.tar.gz'
    source_archive_sha256 = '9631b4f020199e580ba86178cb56c6e9b09f690c2369a80dc4334aa93f49c7fc'
    if sha(source_archive) != source_archive_sha256:
        raise ValueError('original source archive hash mismatch')
    with tempfile.TemporaryDirectory(prefix='grh-handoff-') as tmp:
        staging = Path(tmp)
        ignore = shutil.ignore_patterns('.git', '__pycache__', '*.pyc', '*.core')
        for directory in ('alpoge-rh-lean-verification', 'website-update'):
            shutil.copytree(root / directory, staging / directory, ignore=ignore)
        shutil.copy2(root / 'HANDOFF.md', staging / 'HANDOFF.md')
        (staging / 'inputs').mkdir()
        shutil.copy2(source_archive, staging / 'inputs/lean-original.tar.gz')
        evidence = staging / 'evidence'
        evidence.mkdir()
        for name in ('identity.json', 'config.json', 'status.json', 'control.json', 'control-history.json',
                     'completion.json', 'runtime-inputs.json', 'final-audit.json', 'progress-audit.json',
                     'progress-audit-rehashed.json', 'progress-audit-rehashed-dispatch.json',
                     'execution-segments.json', 'runner-upgrades.json', 'runner-runtime.json'):
            if (run / name).is_file():
                shutil.copy2(run / name, evidence / name)
        if (run / 'segments').is_dir():
            shutil.copytree(run / 'segments', evidence / 'segments', ignore=ignore)
        if (run / 'duplicate-replay').is_dir():
            shutil.copytree(run / 'duplicate-replay', evidence / 'duplicate-replay', ignore=ignore)
        if (run / 'source-export').is_dir():
            shutil.copytree(run / 'source-export', evidence / 'source-export',
                            ignore=shutil.ignore_patterns('*.ndjson', '*.olean', '__pycache__', '*.pyc', '*.core'))
        for headline_dir in sorted(run.glob('headline-audit*')):
            if headline_dir.is_dir():
                shutil.copytree(headline_dir, evidence / headline_dir.name,
                                ignore=shutil.ignore_patterns('lib', '__pycache__', '*.pyc', '*.core'))
        for preserved in sorted(run.parent.glob('terminal-before-encard-retry-*')):
            if not preserved.is_dir() or not (preserved / 'preservation.json').is_file():
                continue
            destination = evidence / preserved.name
            destination.mkdir()
            preservation = json.loads((preserved / 'preservation.json').read_text())
            shutil.copy2(preserved / 'preservation.json', destination / 'preservation.json')
            for row in preservation['files']:
                archived = Path(row['archive'])
                prefix = Path('runs/parallel') / preserved.name
                relative = archived.relative_to(prefix)
                if relative.is_absolute() or '..' in relative.parts:
                    raise ValueError('unsafe preserved evidence path')
                original = preserved / relative
                preserved_sha256 = row.get('compressed_sha256', row['sha256'])
                if sha(original) != preserved_sha256:
                    raise ValueError('preserved evidence hash mismatch: ' + str(original))
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(original, target)
            for name in ('terminal-audit-no-files.json',
                         'terminal-audit-rehashed-before-retry.json'):
                if (preserved / name).is_file():
                    shutil.copy2(preserved / name, destination / name)
        retry_guard = run.parent / 'retry-encard-1-guard'
        if retry_guard.is_dir():
            shutil.copytree(retry_guard, evidence / retry_guard.name,
                            ignore=shutil.ignore_patterns('*.lock'))
        for name in ('source-manifest.jsonl', 'dependency-manifest.jsonl',
                     'events.jsonl', 'receipts.jsonl'):
            data = copy_journal(run / name, evidence / (name + '.gz'))
            if name == 'receipts.jsonl':
                receipts = [json.loads(line) for line in data.splitlines()]
        with tarfile.open(evidence / 'completed-module-logs.tar.gz', 'w:gz') as tf:
            for name in sorted({r['log'] for r in receipts}):
                path = Path(name)
                if path.is_absolute() or '..' in path.parts:
                    raise ValueError('unexpected log path in receipt')
                tf.add(run / path, arcname=name, recursive=False)
        for name in ('runner.log', 'runner-default.log', 'runner-aslr-fork.log', 'runner-aslr-spawn-batch4.log',
                     'con-leche-build.log', 'con-leche-full.log',
                     'con-leche-driver.log', 'paranoid-build.log', 'paranoid-full.log',
                     'cache-inventory.log', 'cache-download.log', 'cache-extraction.log',
                     'cache-comparison.log', 'cache-declarations.log',
                     'spawn-benchmark.log', 'spawn-controls.log',
                     'allocator-tests.log', 'allocator-trials.log',
                     'duplicate-build.log', 'duplicate-controls.log', 'duplicate-retry.log',
                     'headline-audit-controls.log', 'headline-audit-driver.log',
                     'headline-audit-controls-v3.log', 'headline-audit-controls-v3.stderr',
                     'headline-audit-driver-v2.log', 'export-memory-gate-controls.log',
                     'export-memory-gate-controls.stderr',
                     'headline-audit-driver-v1.log', 'dispatch-controls.log', 'dispatch-upgrade-controls.log',
                     'dispatch-batch8-observation.json', 'comparator-result-controls.log',
                     'comparator-result-driver.log', 'worker-trial-96.json', 'worker-trial-96-workload.json',
                     'paranoid-retry-driver.log', 'paranoid-retry-result-driver.log',
                     'paranoid-retry-reader-controls.log', 'paranoid-retry-observer-pending.log',
                     'free-page-guard.log', 'memory-guard-policy.json', 'xmrig-suspension.json',
                     'core-comparison-build.log', 'core-comparison-driver.log',
                     'lean4export-build.log', 'export-reproduction-controls.log', 'published-export-fingerprint.log'):
            if (run.parent / name).is_file():
                shutil.copy2(run.parent / name, evidence / name)
        for name in ('retry-encard-1-policy.json', 'retry-encard-1-runner.log',
                     'retry-encard-1-memory-watch.json', 'retry-encard-1-low-free-watch.json',
                     'retry-encard-1-finish-watch.json', 'source-export-low-free-watch.json',
                     'source-export-driver.log'):
            if (run.parent / name).is_file():
                shutil.copy2(run.parent / name, evidence / name)
        for name in ('con-leche-full.log', 'paranoid-full.log'):
            if (run.parent / name).is_file():
                shutil.copy2(run.parent / name,
                             staging / 'alpoge-rh-lean-verification/verification' / name)
        snapshot = {
            'created_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'source_archive_sha256': source_archive_sha256,
            'receipt_count_at_snapshot': len(receipts),
            'runner_status': json.loads((evidence / 'status.json').read_text()),
            'compiled_outputs_included': False,
            'note': 'A snapshot is not a final verdict. Running work must remain pending; '
                    'reproduction on another machine starts with a fresh run directory.'}
        (staging / 'SNAPSHOT.json').write_text(json.dumps(snapshot, indent=2) + '\n')
        manifest = []
        for path in sorted(staging.rglob('*')):
            if path.is_file():
                manifest.append(f'{sha(path)}  {path.relative_to(staging).as_posix()}\n')
        (staging / 'SHA256SUMS').write_text(''.join(manifest))
        temp_zip = args.output.with_suffix('.tmp.zip')
        with zipfile.ZipFile(temp_zip, 'w', allowZip64=True) as zf:
            for path in sorted(staging.rglob('*')):
                if path.is_file():
                    compression = zipfile.ZIP_STORED if path.suffix == '.gz' else zipfile.ZIP_DEFLATED
                    zf.write(path, path.relative_to(staging).as_posix(), compress_type=compression)
        with zipfile.ZipFile(temp_zip) as zf:
            if zf.testzip() is not None:
                raise ValueError('zip integrity check failed')
        temp_zip.replace(args.output)
    digest = sha(args.output)
    args.output.with_suffix(args.output.suffix + '.sha256').write_text(f'{digest}  {args.output.name}\n')
    print(json.dumps({'archive': str(args.output), 'bytes': args.output.stat().st_size,
                      'sha256': digest, 'receipt_count': len(receipts)}, indent=2))


if __name__ == '__main__':
    main()
