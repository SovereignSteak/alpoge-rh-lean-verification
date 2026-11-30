#!/usr/bin/env python3
"""Audit a verify_parallel run's receipt coverage; optionally rehash its files.

An unfinished run produces a useful progress report and exits 1. A successful
module audit is distinct from the headline statement audit and export checks.
"""
import argparse
import collections
import hashlib
import json
from pathlib import Path
from audit_duplicate_replays import audit_duplicates


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def read_rows(path):
    with path.open('rb') as f:
        for line in f:
            if not line.endswith(b'\n'):
                raise ValueError(f'incomplete journal line in {path}')
            yield json.loads(line)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('run_dir', type=Path)
    ap.add_argument('--verify-files', action='store_true')
    args = ap.parse_args()
    run = args.run_dir.resolve()
    identity = json.loads((run / 'identity.json').read_text())
    config = json.loads((run / 'config.json').read_text())
    status = json.loads((run / 'status.json').read_text())
    errors = []
    history_file = run / 'runner-upgrades.json'
    upgrades = json.loads(history_file.read_text()) if history_file.exists() else []
    known_runners = {identity['runner']}
    legacy_bytes = None
    journal = (run / 'receipts.jsonl').read_bytes()
    previous_new = None
    for upgrade in upgrades:
        old, new = upgrade['old_identity'], upgrade['new_identity']
        boundary = upgrade['receipt_journal_bytes_before_resume']
        if legacy_bytes is None:
            legacy_bytes = boundary
        if previous_new is not None and old != previous_new:
            errors.append('runner upgrade identity chain is broken')
        if {k:v for k,v in old.items() if k != 'runner'} != {k:v for k,v in new.items() if k != 'runner'}:
            errors.append('runner upgrade changed proof input identity')
        if boundary > len(journal) or not journal[:boundary].endswith(b'\n'):
            errors.append('runner upgrade has an invalid receipt boundary')
        if hashlib.sha256(journal[:boundary]).hexdigest() != upgrade['receipt_journal_sha256_before_resume']:
            errors.append('receipts before runner upgrade changed')
        if args.verify_files and sha(Path(upgrade['previous_runner'])) != old['runner']:
            errors.append('preserved previous runner source changed')
        known_runners.update((old['runner'], new['runner']))
        previous_new = new
    if previous_new is not None and previous_new != identity:
        errors.append('latest runner upgrade does not match current identity')
    for key, file in [('source_manifest', 'source-manifest.jsonl'),
                      ('dependency_manifest', 'dependency-manifest.jsonl')]:
        if sha(run / file) != identity[key]:
            errors.append(f'{file} hash differs from run identity')
    sources = {r['module']: r for r in read_rows(run / 'source-manifest.jsonl')}
    deps = {r['module']: r for r in read_rows(run / 'dependency-manifest.jsonl')}
    if len(sources) != identity['source_modules'] or len(deps) != identity['dependency_modules']:
        errors.append('inventory counts differ from run identity')
    records = {}
    prior_records = collections.defaultdict(list)
    offset = 0
    for line in journal.splitlines(keepends=True):
        if not line.endswith(b'\n'):
            raise ValueError('incomplete receipt journal line')
        record = json.loads(line)
        runner = record.get('runner_sha256')
        if runner is not None and runner not in known_runners:
            errors.append('receipt names an unrecorded runner version')
        if config.get('launcher') and runner is None and (legacy_bytes is None or offset >= legacy_bytes):
            errors.append('new receipt lacks its runner version')
        key = (record['stage'], record['module'])
        if key in records:
            prior_records[key].append(records[key])
        records[key] = record
        offset += len(line)
    # Only a validated runner-only history may carry earlier supplemental evidence forward.
    prior_identities = [u['old_identity'] for u in upgrades] if not errors else []
    supplemental, supplemental_errors = audit_duplicates(run, identity, records, args.verify_files,
                                                        prior_identities=prior_identities,
                                                        prior_records=prior_records)
    errors.extend(supplemental_errors)
    counts = collections.Counter()
    missing = []
    artifacts = {}
    for module in sources.keys() | deps.keys():
        is_source = module in sources
        artifact_hash = None if is_source else deps[module]['sha256']
        stages = ('build', 'lean', 'lean4lean') if is_source else ('lean', 'lean4lean')
        for stage in stages:
            record = records.get((stage, module))
            if stage == 'lean4lean' and (record is None or record['rc'] != 0):
                record = records.get(('lean4lean-high', module), record)
            if stage == 'lean4lean' and (record is None or record['rc'] != 0) and module in supplemental:
                extra = supplemental[module]
                record = {'stage': extra['stage'], 'rc': 0,
                          'artifact_sha256': extra['inputs'][0]['sha256'],
                          'log': str(Path('duplicate-replay') / extra['log']),
                          'declarations': extra['result']['declarations']}
            if record is None or record['rc'] != 0:
                missing.append([stage, module])
                continue
            if stage == 'build':
                if record['input_sha256'] != sources[module]['sha256']:
                    errors.append(f'source receipt mismatch: {module}')
                artifact_hash = record['artifact_sha256']
            elif artifact_hash is None or record['artifact_sha256'] != artifact_hash:
                errors.append(f'replay artifact differs from build/dependency: {stage} {module}')
            if stage != 'build':
                log = (run / record['log']).read_text(errors='replace')
                try:
                    result = json.loads(log.splitlines()[-1])
                    assert result['module'] == module
                    assert result['engine'] == record['stage']
                    assert result['accepted'] is True
                    assert result['declarations'] == record['declarations']
                except (ValueError, IndexError, KeyError, AssertionError):
                    errors.append(f'invalid acceptance log: {stage} {module}')
            counts[('source' if is_source else 'dependency') + '_' + stage] += 1
        if artifact_hash is not None:
            artifacts[module] = artifact_hash
    if args.verify_files:
        for module, info in sources.items():
            if sha(Path(config['source']) / info['path']) != info['sha256']:
                errors.append(f'source changed: {module}')
        for module, digest in artifacts.items():
            path = run / 'lib' / (module.replace('.', '/') + '.olean') if module in sources else Path(deps[module]['path'])
            if not path.is_file() or sha(path) != digest:
                errors.append(f'artifact changed: {module}')
        if sha(Path(config['checker'])) != identity['checker']:
            errors.append('checker executable changed')
        runtime_file = run / 'runtime-inputs.json'
        if runtime_file.exists():
            for info in json.loads(runtime_file.read_text())['files']:
                path = Path(info['path'])
                if not path.is_file() or sha(path) != info['sha256']:
                    errors.append(f'runtime/companion input changed: {path}')
        else:
            errors.append('runtime and module companion inventory is missing')
        runner_runtime = run / 'runner-runtime.json'
        if runner_runtime.exists():
            for info in json.loads(runner_runtime.read_text())['files']:
                path = Path(info['path'])
                if not path.is_file() or sha(path) != info['sha256']:
                    errors.append(f'scheduler runtime changed: {path}')
            runner_path = Path(__file__).with_name('verify_parallel.py')
            if sha(runner_path) != identity['runner']:
                errors.append('current runner source differs from run identity')
    terminal = status['state'] in ('complete', 'incomplete') and not status.get('running')
    complete = not missing and not errors and terminal and args.verify_files
    print(json.dumps({'module_checks_complete': complete,
                      'files_rehashed': args.verify_files,
                      'runner_state': status['state'], 'runner_updated': status['updated'],
                      'supplemental_duplicate_replays': len(supplemental),
                      'counts': dict(counts), 'missing_receipts': len(missing),
                      'first_missing': sorted(missing)[:10],
                      'errors': errors}, indent=2))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
