#!/usr/local/bin/python3.12
"""Small allocator-option controls only; never launches the full proof."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

BASE = Path('/home/jake/codex/grh')
EVIDENCE = BASE / 'alpoge-rh-lean-verification/verification'
OUT = EVIDENCE / 'performance/generic-collect-controls/attempt-2'
TOOLCHAIN = Path('/tmp/grh-lean-source/lean4-4.36.0/build/release/stage1')

def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()

def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def main():
    OUT.mkdir(exist_ok=False)
    original = json.loads((EVIDENCE / 'export-proof-controls.json').read_text())
    selected = [row for row in original if row['engine'] in ('lean436', 'paranoid')]
    assert len(selected) == 4
    frozen = {str(Path(__file__).resolve()): sha(__file__),
              str(EVIDENCE / 'export-proof-controls.json'): sha(EVIDENCE / 'export-proof-controls.json')}
    for row in selected:
        command = row['command']
        assert sha(command[0]) == row['checker_sha256']
        assert sha(command[-1]) == row['input_sha256']
        assert Path(command[-1]).stat().st_size < 4 * 1024 * 1024
        frozen[command[0]] = row['checker_sha256']
        frozen[command[-1]] = row['input_sha256']
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('MIMALLOC_')}
    overrides = dict(LEAN_ABORT_ON_PANIC='1', LEAN_NUM_THREADS='1',
                     LD_LIBRARY_PATH='/tmp/grh-tools/local/lib:' + str(TOOLCHAIN / 'lib/lean'))
    env.update(overrides)
    started = now()
    results = []
    logs = {}
    for mode in ('default', 'tuned'):
        current = env.copy()
        if mode == 'tuned':
            current['MIMALLOC_GENERIC_COLLECT'] = '1000000'
        for row in selected:
            name = mode + '-' + row['engine'] + '-' + row['name']
            command = row['command']
            t = time.monotonic()
            result = subprocess.run(command, env=current, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, timeout=30)
            log = OUT / (name + '.log')
            log.write_bytes(result.stdout)
            accepted = b'Lean default kernel accepts the solution\n'
            assert result.returncode == row['expected_rc'], name
            if row['name'] == 'valid':
                assert result.stdout == accepted, name
            else:
                assert b'declaration type mismatch' in result.stdout and accepted not in result.stdout, name
            logs[(mode, row['engine'], row['name'])] = result.stdout
            results.append(dict(name=name, command=command, rc=result.returncode,
                                expected_rc=row['expected_rc'], seconds=time.monotonic()-t,
                                input_sha256=row['input_sha256'], checker_sha256=row['checker_sha256'],
                                log=log.name, log_sha256=sha(log)))
        for row in [r for r in selected if r['name'] == 'valid']:
            verbose = current.copy()
            verbose['MIMALLOC_VERBOSE'] = '1'
            result = subprocess.run(row['command'], env=verbose, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, timeout=30)
            name = mode + '-' + row['engine'] + '-option'
            log = OUT / (name + '.log')
            log.write_bytes(result.stdout)
            expected = 10000 if mode == 'default' else 1000000
            values = re.findall(rb"option 'generic_collect': (\d+)", result.stdout)
            assert result.returncode == 0 and values and all(int(v) == expected for v in values), name
            assert b'Lean default kernel accepts the solution\n' in result.stdout, name
            results.append(dict(name=name, command=row['command'], rc=result.returncode,
                                observed_generic_collect=[int(v) for v in values], expected=expected,
                                log=log.name, log_sha256=sha(log)))
    for row in selected:
        assert logs[('default', row['engine'], row['name'])] == logs[('tuned', row['engine'], row['name'])]
    assert all(sha(path) == expected for path, expected in frozen.items())
    record = dict(started=started, finished=now(), controls_passed=True,
                  scope='Small valid and invalid fixture controls and option-recognition probes only. No full-proof run, performance improvement, or peak-memory guarantee is established.',
                  full_proof_started=False, live_processes_modified=False,
                  common_environment_overrides=overrides, other_mimalloc_environment_removed_in_controls=True,
                  candidate_environment={'MIMALLOC_GENERIC_COLLECT': '1000000'},
                  baseline_generic_collect=10000, byte_identical_control_transcripts=True,
                  frozen_inputs_unchanged=True, frozen_sha256=frozen, controls=results)
    (OUT / 'controls.json').write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps({'output':str(OUT), 'controls_passed':True, 'cases':len(results),
                      'controls_sha256':sha(OUT / 'controls.json')}))

if __name__ == '__main__':
    main()
