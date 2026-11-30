#!/usr/bin/env python3
"""Retry recorded duplicate-name failures without changing the active scheduler.

The supplemental journal and logs retain a distinct engine identity. They must
be audited alongside, rather than substituted for, the original failed receipts.
"""
import argparse
import concurrent.futures
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def save(path, value):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, indent=2) + '\n')
    temp.replace(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('run_dir', type=Path)
    ap.add_argument('--checker', type=Path, required=True)
    ap.add_argument('--build-receipt', type=Path, required=True)
    ap.add_argument('--output-dir', type=Path, required=True)
    ap.add_argument('--jobs', type=int, default=4)
    args = ap.parse_args()
    run, out, checker = args.run_dir.resolve(), args.output_dir.resolve(), args.checker.resolve()
    if out.exists():
        raise ValueError('use a new output directory; earlier attempts must be retained')
    if not 1 <= args.jobs <= 16:
        raise ValueError('jobs must be between 1 and 16')
    config = json.loads((run / 'config.json').read_text())
    build = json.loads(args.build_receipt.read_text())
    if sha(checker) != build['executable_sha256']:
        raise ValueError('checker does not match its build receipt')
    driver = Path(__file__).with_name('CheckDuplicateTheorems.lean')
    if sha(driver) != build['driver_sha256']:
        raise ValueError('driver source differs from build receipt')
    for item in build['linked_existing_inputs']:
        if sha(item['path']) != item['sha256']:
            raise ValueError('linked checking-engine input changed')
    original = {}
    journal = (run / 'receipts.jsonl').read_bytes()
    for line in journal[:journal.rfind(b'\n') + 1].splitlines():
        row = json.loads(line)
        original[row['stage'], row['module']] = row
    failures = []
    for (stage, module), row in sorted(original.items()):
        if stage == 'lean4lean' and row['rc'] != 0:
            log = run / row['log']
            if 'constant has already been declared' in log.read_text():
                failures.append(row | {'original_log_sha256': sha(log)})
    if not failures:
        raise ValueError('no duplicate-name failures to retry')
    deps = {r['module']: r for r in map(json.loads, (run / 'dependency-manifest.jsonl').read_text().splitlines())}
    source = Path(config['source'])
    tc = Path(config['toolchain'])
    packages = [source / '.lake/packages' / p['name'] / '.lake/build/lib/lean'
                for p in json.loads((source / 'lake-manifest.json').read_text())['packages']]
    env = os.environ.copy()
    env.update(LEAN_NUM_THREADS='1', LEAN_ABORT_ON_PANIC='1')
    env['PATH'] = str(tc / 'bin') + ':' + env.get('PATH', '')
    env['LD_LIBRARY_PATH'] = str(tc / 'lib/lean') + ':' + env.get('LD_LIBRARY_PATH', '')
    env['LEAN_PATH'] = ':'.join(map(str, [run / 'lib'] + packages))
    prefix = ['/usr/bin/proccontrol', '-m', 'aslr', '-s', 'disable'] if os.uname().sysname == 'FreeBSD' else []
    out.mkdir(parents=True)
    (out / 'logs').mkdir()
    identity = {'started': now(), 'runner_sha256': sha(__file__), 'driver_sha256': sha(driver),
                'checker_sha256': sha(checker), 'checker': str(checker),
                'main_run_identity': json.loads((run / 'identity.json').read_text()),
                'build_receipt_sha256': sha(args.build_receipt),
                'modules': [r['module'] for r in failures], 'original_failures': failures,
                'jobs': args.jobs, 'environment': {k: env[k] for k in
                    ('PATH', 'LD_LIBRARY_PATH', 'LEAN_PATH', 'LEAN_NUM_THREADS', 'LEAN_ABORT_ON_PANIC')}}
    save(out / 'identity.json', identity)

    def retry(row):
        module = row['module']
        artifact = Path(deps[module]['path']) if module in deps else run / 'lib' / (module.replace('.', '/') + '.olean')
        paths = [p for p in [artifact, Path(str(artifact) + '.server'), Path(str(artifact) + '.private')] if p.is_file()]
        before = [{'path': str(p), 'sha256': sha(p)} for p in paths]
        if before[0]['sha256'] != row['artifact_sha256']:
            raise ValueError(f'artifact changed since original failed replay: {module}')
        log = out / 'logs' / (module + '.log')
        command = prefix + [str(checker), module]
        started, clock = now(), time.monotonic()
        with log.open('w') as f:
            result = subprocess.run(command, cwd=source, env=env, stdout=f, stderr=subprocess.STDOUT)
        rc = result.returncode
        output = log.read_text(errors='replace')
        answer = None
        if rc == 0:
            answer = json.loads(output.splitlines()[-1])
            if not (answer['accepted'] is True and answer['engine'] == 'lean4lean-duplicates'
                    and answer['module'] == module and answer['duplicates']
                    and isinstance(answer['declarations'], int)):
                raise ValueError(f'invalid acceptance log: {module}')
        unchanged = all(sha(p['path']) == p['sha256'] for p in before)
        return {'module': module, 'stage': 'lean4lean-duplicates', 'command': command,
                'started': started, 'finished': now(), 'seconds': time.monotonic() - clock,
                'rc': rc, 'accepted': rc == 0 and unchanged, 'inputs': before,
                'inputs_unchanged': unchanged, 'checker_sha256': identity['checker_sha256'],
                'log': str(log.relative_to(out)), 'log_sha256': sha(log), 'result': answer}

    rows = []
    save(out / 'status.json', {'state': 'running', 'pid': os.getpid(), 'total': len(failures), 'finished': 0})
    with (out / 'receipts.jsonl').open('w', buffering=1) as receipts:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
            for future in concurrent.futures.as_completed([pool.submit(retry, r) for r in failures]):
                row = future.result()
                rows.append(row)
                receipts.write(json.dumps(row) + '\n')
                print(json.dumps({k: row[k] for k in ('module', 'rc', 'accepted', 'seconds')}), flush=True)
                save(out / 'status.json', {'state': 'running', 'pid': os.getpid(), 'total': len(failures),
                     'finished': len(rows), 'passed': sum(r['accepted'] for r in rows), 'updated': now()})
    unchanged = sha(checker) == identity['checker_sha256'] and sha(driver) == identity['driver_sha256']
    accepted = len(rows) == len(failures) and all(r['accepted'] for r in rows) and unchanged
    save(out / 'status.json', {'state': 'finished', 'total': len(failures), 'finished': len(rows),
         'passed': sum(r['accepted'] for r in rows), 'accepted': accepted,
         'driver_and_checker_unchanged': unchanged, 'updated': now()})
    return 0 if accepted else 1


if __name__ == '__main__':
    raise SystemExit(main())
