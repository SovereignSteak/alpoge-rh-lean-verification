"""Validate supplemental duplicate-theorem receipts; never alter primary evidence."""
import hashlib
import json
from pathlib import Path


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def audit_duplicates(run, main_identity, primary_records, verify_files=False,
                     prior_identities=(), prior_records=None):
    out = run / 'duplicate-replay'
    if not out.is_dir():
        return {}, []
    accepted, errors = {}, []
    try:
        identity = json.loads((out / 'identity.json').read_text())
        status = json.loads((out / 'status.json').read_text())
        referred = identity['main_run_identity']
        same_proof_inputs = ({k: v for k, v in referred.items() if k != 'runner'}
                             == {k: v for k, v in main_identity.items() if k != 'runner'})
        if referred != main_identity and (not same_proof_inputs or referred not in prior_identities):
            errors.append('supplemental replay refers to a different primary run identity')
        originals = {r['module']: r for r in identity['original_failures']}
        if len(originals) != len(identity['modules']) or set(originals) != set(identity['modules']):
            errors.append('supplemental replay module inventory is inconsistent')
        prior_records = prior_records or {}
        rows = []
        with (out / 'receipts.jsonl').open() as f:
            for line in f:
                if not line.endswith('\n'):
                    raise ValueError('incomplete supplemental journal line')
                rows.append(json.loads(line))
        seen = set()
        for row in rows:
            module = row['module']
            if module in seen or module not in originals:
                raise ValueError('duplicate or unexpected supplemental module')
            seen.add(module)
            original = originals[module]
            key = ('lean4lean', module)
            primary = primary_records.get(key)
            original_receipt = {k: v for k, v in original.items() if k != 'original_log_sha256'}
            if original_receipt not in [primary, *prior_records.get(key, ())]:
                raise ValueError(f'original failure receipt differs: {module}')
            if (primary is None or primary['rc'] == 0
                    or primary['artifact_sha256'] != original['artifact_sha256']
                    or primary['input_sha256'] != original['input_sha256']):
                raise ValueError(f'latest duplicate failure differs: {module}')
            latest_log = run / primary['log']
            if 'constant has already been declared' not in latest_log.read_text():
                raise ValueError(f'latest duplicate failure log differs: {module}')
            original_log = run / original['log']
            if sha(original_log) != original['original_log_sha256']:
                if Path(module).name != module:
                    raise ValueError(f'unsafe original duplicate module name: {module}')
                original_log = out / 'original-logs' / (module + '.log')
            if (original['rc'] == 0 or sha(original_log) != original['original_log_sha256']
                    or 'constant has already been declared' not in original_log.read_text()):
                raise ValueError(f'original duplicate failure log differs: {module}')
            if row['stage'] != 'lean4lean-duplicates' or row['checker_sha256'] != identity['checker_sha256']:
                raise ValueError(f'supplemental checking engine differs: {module}')
            inputs = row['inputs']
            if not inputs or inputs[0]['sha256'] != original['artifact_sha256']:
                raise ValueError(f'supplemental artifact differs from primary artifact: {module}')
            log_path = Path(row['log'])
            if log_path.is_absolute() or '..' in log_path.parts:
                raise ValueError('unsafe supplemental log path')
            log = out / log_path
            if sha(log) != row['log_sha256']:
                raise ValueError(f'supplemental log hash mismatch: {module}')
            if row['rc'] != 0 or not row['accepted']:
                continue
            answer = json.loads(log.read_text().splitlines()[-1])
            if not (answer == row['result'] and answer['module'] == module
                    and answer['engine'] == row['stage'] and answer['accepted'] is True
                    and isinstance(answer['declarations'], int) and answer['declarations'] > 0
                    and answer['duplicates'] and row['inputs_unchanged'] is True):
                raise ValueError(f'invalid supplemental acceptance log: {module}')
            originals_seen, aliases_seen = set(), set()
            for duplicate in answer['duplicates']:
                name, alias = duplicate['original'], duplicate['audit_name']
                if (name in originals_seen or alias in aliases_seen
                        or name == alias or not alias.startswith('_verificationDuplicateTheorem.')):
                    raise ValueError(f'invalid duplicate-name inventory: {module}')
                originals_seen.add(name)
                aliases_seen.add(alias)
            if verify_files:
                for item in inputs:
                    if sha(item['path']) != item['sha256']:
                        raise ValueError(f'supplemental artifact changed: {module}')
            accepted[module] = row
        if status['state'] == 'finished':
            if status['finished'] != len(rows) or status['total'] != len(originals):
                errors.append('supplemental terminal counts disagree with receipts')
            if status['accepted'] and (len(accepted) != len(originals)
                    or not status['driver_and_checker_unchanged']):
                errors.append('supplemental success claim is not supported')
        if verify_files:
            for path, digest in [
                (identity['checker'], identity['checker_sha256']),
                (Path(__file__).with_name('CheckDuplicateTheorems.lean'), identity['driver_sha256']),
                (Path(__file__).with_name('retry_duplicate_replays.py'), identity['runner_sha256'])]:
                if sha(path) != digest:
                    errors.append(f'supplemental runtime or driver changed: {path}')
    except (ValueError, KeyError, IndexError, OSError, TypeError) as e:
        errors.append(f'supplemental replay audit: {e}')
    return accepted, errors
