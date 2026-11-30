#!/usr/bin/env python3
"""Audit the completed diagnostic retries without altering their failed wrapper receipt."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / 'verification/timeout-diagnostics'
TC = Path('/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1')


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    identity = json.loads((OUT / 'identity.json').read_text())
    receipts = json.loads((OUT / 'receipts.json').read_text())
    status = json.loads((OUT / 'status.json').read_text())
    assert status['state'] == 'failed'
    assert len(receipts) == len(identity['inputs']) == 5
    helper = REPO / 'verification/controls/InspectModuleDeclarations.lean'
    native_source = Path('/tmp/grh-lean-source/lean4-4.33.1/src/Lean/Replay.lean')
    independent_source = Path('/tmp/grh-verify/lean4lean-67f63b0c/Lean4Lean/Replay.lean')
    extra = [Path(__file__), helper, TC / 'bin/lean.real', native_source, independent_source]
    frozen = dict(identity['frozen_inputs'])
    frozen.update({str(p): sha(p) for p in extra})
    assert all(sha(path) == digest for path, digest in frozen.items())
    env = dict(os.environ, PATH=str(TC / 'bin') + ':' + os.environ['PATH'],
               LD_LIBRARY_PATH=str(TC / 'lib/lean') + ':/tmp/grh-tools/local/lib', LEAN_NUM_THREADS='1')
    rows = []
    for item, receipt in zip(identity['inputs'], receipts, strict=True):
        module = item['module']
        assert receipt['module'] == module and receipt['rc'] == 0
        log = OUT / receipt['log']
        assert sha(log) == receipt['log_sha256']
        assert sha(item['artifact']) == receipt['artifact_sha256'] == item['build']['artifact_sha256']
        answer = json.loads(log.read_text().splitlines()[-1])
        assert answer['accepted'] is True and answer['module'] == module and answer['engine'] == 'lean4lean-high'
        command = ['/usr/bin/proccontrol', '-m', 'aslr', '-s', 'disable',
                   str(TC / 'bin/lean'), '--run', str(helper), item['artifact']]
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        stem = module.rsplit('.', 1)[1]
        stdout, stderr = OUT / (stem + '-inventory.log'), OUT / (stem + '-inventory-errors.log')
        stdout.write_text(result.stdout)
        stderr.write_text(result.stderr)
        assert result.returncode == 0 and not result.stderr
        inventory = json.loads(result.stdout)
        declarations = inventory['declarations']
        assert inventory['parts'] == 1 and inventory['stored_entries'] == len(declarations)
        assert len({d['name'] for d in declarations}) == len(declarations)
        # These five modules contain only ordinary declarations; no grouped inductive additions.
        assert all(d['kind'] in {'definition', 'theorem', 'opaque', 'axiom'} for d in declarations)
        safe = [d for d in declarations if not d['unsafe'] and not d['partial']]
        skipped = [d for d in declarations if d['unsafe'] or d['partial']]
        assert all(not d['references_skipped'] for d in safe)
        assert item['native']['declarations'] == len(declarations)
        assert answer['declarations'] == len(safe)
        if stem == 'SmallLoop':
            assert len(skipped) == 1 and skipped[0]['name'] == 'PI.PC.loop._unsafe_rec'
            assert skipped[0]['partial'] is True and skipped[0]['unsafe'] is False
        else:
            assert not skipped
        rows.append({'module': module, 'checker_result': answer, 'retry_log_sha256': sha(log),
                     'inventory_command': command, 'inventory_rc': result.returncode,
                     'inventory_log': stdout.name, 'inventory_log_sha256': sha(stdout),
                     'inventory_stderr': stderr.name, 'inventory_stderr_sha256': sha(stderr),
                     'stored_entries': len(declarations), 'safe_declaration_additions': len(safe),
                     'excluded_partial_or_unsafe': skipped,
                     'safe_declarations_reference_excluded_entries': False})
    assert all(sha(path) == digest for path, digest in frozen.items())
    result = {
        'checked_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'accepted': True, 'diagnostic_replays_accepted': 5,
        'stored_entries': sum(r['stored_entries'] for r in rows),
        'safe_declaration_additions': sum(r['safe_declaration_additions'] for r in rows),
        'original_wrapper_state': status['state'],
        'wrapper_failure_reason': 'It incorrectly required the native wrapper stored-entry count to equal lean4lean declaration additions.',
        'scope': identity['scope'], 'scheduler_completion_credited': False,
        'identity_sha256': sha(OUT / 'identity.json'), 'receipts_sha256': sha(OUT / 'receipts.json'),
        'original_status_sha256': sha(OUT / 'status.json'),
        'frozen_inputs': frozen, 'frozen_inputs_unchanged': True, 'modules': rows,
    }
    (OUT / 'evidence-audit.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({key: value for key, value in result.items() if key not in {'modules', 'frozen_inputs'}}))


if __name__ == '__main__':
    main()
