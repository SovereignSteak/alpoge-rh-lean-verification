#!/usr/bin/env python3
"""Immediate diagnostic retries; do not replace the scheduler's own receipts."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[2]
RUN = REPO.parent / 'runs/parallel/full'
OUT = REPO / 'verification/timeout-diagnostics'
sys.path.insert(0, str(REPO / 'tools'))
from verify_parallel import available_gib

PREFIX = 'Formalism.PeriodIntegrals.UnitaryGroupMassFormula.'
MODULES = [PREFIX + 'DyadicPrimeIntervals.Run' + str(i) for i in range(1, 5)]
MODULES += [PREFIX + 'ChebyshevPrimeBounds.SmallLoop']
SCOPE = ('Immediate diagnostic replays of five timed-out source modules. '
         'Separate from the scheduler receipts required for overall completion. '
         'Module/source/runtime hashes are checked here; imported artifacts rely '
         'on the active run inventories and its separate full file audit.')


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def sha(path):
    with Path(path).open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def save(name, value):
    target = OUT / name
    temp = target.with_suffix(target.suffix + '.tmp')
    temp.write_text(json.dumps(value, indent=2) + '\n')
    temp.replace(target)


def main():
    config = json.loads((RUN / 'config.json').read_text())
    identity = json.loads((RUN / 'identity.json').read_text())
    checker = Path(config['checker'])
    source, tc = Path(config['source']), Path(config['toolchain'])
    assert sha(checker) == identity['checker']
    assert sha(REPO / 'tools/verify_parallel.py') == identity['runner']
    pattern = '"module": "(' + '|'.join(map(re.escape, MODULES)) + ')"'
    rows = subprocess.check_output(['rg', pattern, str(RUN / 'receipts.jsonl')], text=True)
    receipts = {(r['stage'], r['module']): r for r in map(json.loads, rows.splitlines())}
    inputs = []
    for module in MODULES:
        build, native, failed = [receipts[(stage, module)] for stage in ('build', 'lean', 'lean4lean')]
        artifact = RUN / 'lib' / (module.replace('.', '/') + '.olean')
        src = source / 'src' / (module.replace('.', '/') + '.lean')
        failure_log = RUN / failed['log']
        assert build['rc'] == native['rc'] == 0 and failed['rc'] == 1
        assert 'deterministic timeout' in failure_log.read_text().lower()
        assert sha(artifact) == build['artifact_sha256'] == native['artifact_sha256'] == failed['artifact_sha256']
        assert sha(src) == build['input_sha256']
        inputs.append({'module': module, 'source': str(src), 'artifact': str(artifact),
                       'build': build, 'native': native, 'default_failure': failed,
                       'default_failure_log_sha256': sha(failure_log)})
    env = os.environ.copy()
    env.update(PATH=str(tc / 'bin') + ':' + env.get('PATH', ''),
               LD_LIBRARY_PATH=str(tc / 'lib/lean') + ':/tmp/grh-tools/local/lib',
               LEAN_NUM_THREADS='1', LEAN_ABORT_ON_PANIC='1')
    packages = json.loads((source / 'lake-manifest.json').read_text())['packages']
    env['LEAN_PATH'] = ':'.join(map(str, [RUN / 'lib'] + [
        source / '.lake/packages' / p['name'] / '.lake/build/lib/lean' for p in packages]))
    listing = subprocess.check_output(['ldd', str(checker)], env=env, text=True)
    libraries = [Path(p).resolve() for p in re.findall(r'=> (/[^\s]+)', listing)]
    assert libraries
    frozen_paths = [Path(__file__), REPO / 'tools/verify_parallel.py', REPO / 'tools/CheckExact.lean',
                    checker, RUN / 'identity.json', RUN / 'config.json', *libraries]
    for item in inputs:
        frozen_paths.extend([Path(item['source']), Path(item['artifact']), RUN / item['default_failure']['log']])
    frozen = {str(p.resolve()): sha(p) for p in frozen_paths}
    OUT.mkdir(exist_ok=False)
    (OUT / 'runtime-ldd.log').write_text(listing)
    save('identity.json', {'started': now(), 'driver_pid': os.getpid(), 'run_identity': identity,
         'inputs': inputs, 'frozen_inputs': frozen, 'lean_path': env['LEAN_PATH'],
         'fuel': {'whnf': 100000000000, 'whnfEager': 100000000000, 'lazyDelta': 100000000000},
         'concurrency': 1, 'minimum_available_gib': 180, 'scope': SCOPE})
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    results = []
    try:
        for item in inputs:
            while available_gib() < 180:
                save('status.json', {'state': 'waiting', 'reason': 'available_memory', 'updated': now()})
                time.sleep(5)
            assert all(sha(p) == digest for p, digest in frozen.items())
            module = item['module']
            command = ['/usr/bin/proccontrol', '-m', 'aslr', '-s', 'disable',
                       str(checker), 'lean4lean-high', module]
            log = OUT / (module.rsplit('.', 1)[1] + '.log')
            started = time.monotonic()
            with log.open('wb') as output:
                proc = subprocess.Popen(command, cwd=source, env=env, stdout=output, stderr=subprocess.STDOUT)
                save('status.json', {'state': 'running', 'module': module, 'pid': proc.pid,
                     'driver_pid': os.getpid(), 'updated': now()})
                rc = proc.wait()
            row = {'module': module, 'command': command, 'rc': rc,
                   'seconds': time.monotonic() - started, 'finished': now(), 'log': log.name,
                   'log_sha256': sha(log), 'artifact_sha256': sha(item['artifact']),
                   'cumulative_child_max_rss_kib': resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss}
            results.append(row)
            save('receipts.json', results)
            assert rc == 0, module + ' retry failed'
            answer = json.loads(log.read_text().splitlines()[-1])
            assert answer['module'] == module and answer['engine'] == 'lean4lean-high'
            assert answer['accepted'] is True and answer['declarations'] == item['native']['declarations']
            assert all(sha(p) == digest for p, digest in frozen.items())
            row['result'] = answer
            row['frozen_inputs_unchanged'] = True
            save('receipts.json', results)
            print(json.dumps(row), flush=True)
        result = {'state': 'passed', 'finished': now(), 'modules': len(results),
                  'declarations': sum(r['result']['declarations'] for r in results),
                  'identity_sha256': sha(OUT / 'identity.json'), 'receipts_sha256': sha(OUT / 'receipts.json'),
                  'scope': SCOPE, 'scheduler_receipts_unchanged_by_this_driver': True}
        save('result.json', result)
        save('status.json', result)
        print(json.dumps(result), flush=True)
        return 0
    except Exception as error:
        save('status.json', {'state': 'failed', 'error': str(error), 'updated': now(), 'scope': SCOPE})
        raise


if __name__ == '__main__':
    raise SystemExit(main())
