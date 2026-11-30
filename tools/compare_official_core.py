#!/usr/bin/env python3
"""Compare installed core declarations with the isolated official 4.33.1 release.

This is a declaration comparison, not a kernel replay or byte identity claim.
All input files are hashed before and after each comparison. Each module runs in
its own process, so imported compacted regions remain alive until process exit.
"""
import argparse
import concurrent.futures
import datetime
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

ARCHIVE_SHA = '890afd185370f85666025b883914ab4f4b339136f8c96167b69cfb62aecaf235'
MANIFEST_SHA = '462602f63570b76d4fc538da674b50cbc835f32854a98e95f1518e751d2a4014'
SCOPE = ('Stored ConstantInfo fields, imports, module flags, and declaration inventories '
         'across public/server/private parts. Expressions use Lean Expr.eqv. '
         'Opaque environment extensions and compiler IR are excluded; this is not kernel replay.')


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def write(path, value):
    temp = Path(str(path)+'.tmp')
    temp.write_text(json.dumps(value, indent=2)+'\n')
    temp.replace(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--reference-root', required=True, type=Path)
    ap.add_argument('--run-dir', required=True, type=Path)
    ap.add_argument('--toolchain', required=True, type=Path)
    ap.add_argument('--output-dir', required=True, type=Path)
    ap.add_argument('--controls-dir', required=True, type=Path)
    ap.add_argument('--jobs', type=int, default=4)
    args = ap.parse_args()
    repo = Path(__file__).resolve().parents[1]
    out = args.output_dir.resolve()
    out.mkdir(parents=True, exist_ok=False)
    (out/'logs').mkdir()
    reference = args.reference_root.resolve()
    build_file = repo/'verification/official-core-comparison-build.json'
    build = json.loads(build_file.read_text())
    binary = Path(build['executable'])
    if sha(binary) != build['executable_sha256']:
        raise ValueError('comparison executable changed')
    for file, digest in build['frozen_inputs'].items():
        if sha(file) != digest:
            raise ValueError('comparison build input changed: '+file)
    raw_manifest = gzip.decompress((reference/'reference-manifest.jsonl.gz').read_bytes())
    if hashlib.sha256(raw_manifest).hexdigest() != MANIFEST_SHA:
        raise ValueError('reference manifest changed')
    download = json.loads((reference/'download.json').read_text())
    if download['sha256'] != ARCHIVE_SHA or sha(reference/'lean-4.33.1-linux.tar.zst') != ARCHIVE_SHA:
        raise ValueError('official release archive hash differs')
    ref_files = {}
    for row in map(json.loads, raw_manifest.splitlines()):
        rel = Path(row['file'])
        if rel.is_absolute() or '..' in rel.parts or row['file'] in ref_files:
            raise ValueError('unsafe or repeated reference file')
        ref_files[row['file']] = row
    modules = {str(Path(f).with_suffix('')).replace('/', '.') for f in ref_files if f.endswith('.olean')}
    if len(ref_files) != 7451 or len(modules) != 2485:
        raise ValueError('unexpected official inventory')
    run = args.run_dir.resolve()
    run_identity = json.loads((run/'identity.json').read_text())
    if sha(run/'dependency-manifest.jsonl') != run_identity['dependency_manifest']:
        raise ValueError('dependency manifest does not match source run')
    deps = {r['module']:r for r in map(json.loads, (run/'dependency-manifest.jsonl').read_text().splitlines())}
    local = (args.toolchain/'lib/lean').resolve()
    installed = {m for m,r in deps.items() if Path(r['path']).is_relative_to(local)}
    if modules != installed:
        raise ValueError('installed core inventory differs from official release')
    env = os.environ.copy()
    env.update(LD_LIBRARY_PATH=f'{local}:/tmp/grh-tools/local/lib', LEAN_NUM_THREADS='1', LEAN_ABORT_ON_PANIC='1')
    env.pop('LEAN_PATH', None)
    command = ['/usr/bin/proccontrol', '-m', 'aslr', '-s', 'disable', str(binary)]
    ldd = subprocess.check_output(['/usr/bin/ldd', str(binary)], env=env, text=True)
    runtime = [Path(s) for s in re.findall(r'=> (/[^\s]+)', ldd)]
    if not runtime:
        raise ValueError('no runtime libraries recorded')
    frozen_paths = [Path(__file__).resolve(), build_file, binary, run/'dependency-manifest.jsonl',
                    repo/'tools/CompareCacheDeclarations.lean', *runtime]
    frozen = {str(p):sha(p) for p in frozen_paths}
    identity = {'started':now(), 'pid':os.getpid(), 'command_prefix':command, 'jobs':args.jobs,
                'archive_sha256':ARCHIVE_SHA, 'reference_manifest_sha256':MANIFEST_SHA,
                'source_run_identity':run_identity, 'frozen_inputs':frozen, 'scope':SCOPE}
    write(out/'identity.json', identity)
    for name in ('download.json', 'extraction.json', 'reference-manifest.jsonl.gz'):
        shutil.copyfile(reference/name, out/name)
    (out/'runtime-ldd.log').write_text(ldd)

    def compare(name, left, right, expected=None):
        begun = time.monotonic()
        files = []
        for side, base in [('local',left), ('official',right)]:
            for suffix in ('', '.server', '.private'):
                path = Path(str(base)+suffix)
                if path.exists():
                    digest = sha(path)
                    if side == 'official' and expected is not None:
                        rel = path.relative_to(reference/'reference').as_posix()
                        if rel not in ref_files or digest != ref_files[rel]['sha256']:
                            raise ValueError('reference artifact changed: '+rel)
                    if side == 'local' and suffix == '' and expected is not None and digest != expected:
                        raise ValueError('local artifact differs from replay baseline: '+name)
                    files.append({'side':side, 'path':str(path), 'sha256':digest})
        p = subprocess.run(command+[str(left),str(right)], env=env, capture_output=True, text=True)
        log = out/'logs'/(name+'.log')
        log.write_text(p.stdout+p.stderr)
        answer = None
        try:
            answer = json.loads(p.stdout)
        except ValueError:
            pass
        unchanged = all(sha(f['path'])==f['sha256'] for f in files)
        accepted = (p.returncode == 0 and unchanged and isinstance(answer,dict)
                    and answer.get('accepted') is True and answer.get('differences') == [])
        return {'module':name, 'finished':now(), 'rc':p.returncode, 'seconds':time.monotonic()-begun,
                'accepted':accepted, 'result':answer, 'files':files, 'files_unchanged':unchanged,
                'log':str(log.relative_to(out)), 'log_sha256':sha(log)}

    left = args.controls_dir/'left/Fixture.olean'
    right = args.controls_dir/'right/Fixture.olean'
    controls = [compare('control-identical',left,left), compare('control-changed',left,right)]
    write(out/'controls.json', controls)
    if not controls[0]['accepted'] or controls[1]['rc'] != 1 or controls[1]['result']['accepted'] is not False:
        raise ValueError('compiled comparator controls failed')
    if not any(d.get('value_equal') is False for d in controls[1]['result']['differences']):
        raise ValueError('changed declaration body was not detected')

    def inspect(module):
        return compare(module, Path(deps[module]['path']),
                       reference/'reference'/(module.replace('.','/')+'.olean'), deps[module]['sha256'])

    results = []
    with (out/'receipts.jsonl').open('w') as journal, concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = {pool.submit(inspect,m):m for m in sorted(modules)}
        for future in concurrent.futures.as_completed(futures):
            row = future.result()
            results.append(row)
            journal.write(json.dumps(row)+'\n')
            journal.flush()
            write(out/'status.json', {'state':'running','updated':now(), 'total':len(modules),
                                     'compared':len(results), 'accepted':sum(r['accepted'] for r in results)})
    unchanged = all(sha(p)==h for p,h in frozen.items())
    accepted = len(results)==len(modules) and all(r['accepted'] for r in results) and unchanged
    result = {'finished':now(), 'accepted':accepted, 'modules_compared':len(results),
              'modules_matching':sum(r['accepted'] for r in results), 'inputs_unchanged':unchanged,
              'declaration_entries_compared':sum(r['result']['declaration_entries_checked'] for r in results if r['result']),
              'mismatching_modules':[r['module'] for r in results if not r['accepted']],
              'receipts_sha256':sha(out/'receipts.jsonl'), 'identity_sha256':sha(out/'identity.json'), 'scope':SCOPE}
    write(out/'result.json', result)
    write(out/'status.json', {'state':'complete',**result})
    print(json.dumps(result), flush=True)
    return 0 if accepted else 1


if __name__ == '__main__':
    raise SystemExit(main())
