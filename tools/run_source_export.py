#!/usr/bin/env python3
"""Export the fully audited fresh build and compare raw and payload hashes.

Run only after both complete module replay and the headline audit. This produces
an unsandboxed FreeBSD export; it does not satisfy the canonical Linux protocol.
"""
import argparse
import datetime
import json
import math
import os
from pathlib import Path
import re
import resource
import shutil
import subprocess
import sys

from fingerprint_export import fingerprint
from run_headline_audit import TARGETS, complete_build_receipts, sha, save
from verify_parallel import available_gib

PUBLISHED_SHA = '5ea74b912147c5c93cc2b6d70cc727cf908df2f62ac6a20480a3fa02f6be244e'
TARGETS_SHA = '9eeb2e5e55be4a78f6e4983fc950dba915b45ad8aeb7a02a32341927a89e05e8'


def free_gib():
    """Immediately free pages, excluding inactive/reclaimable memory."""
    if sys.platform.startswith('freebsd'):
        from guard_source_memory import memory
        return memory()['free_gib']
    if sys.platform.startswith('linux'):
        for line in Path('/proc/meminfo').read_text().splitlines():
            if line.startswith('MemFree:'):
                return int(line.split()[1]) / 2**20
    raise RuntimeError('cannot measure immediately free memory on this platform')


def require_memory(observed, minimum_available, minimum_free):
    values = [observed['available_gib'], observed['free_gib'], minimum_available, minimum_free]
    if not all(math.isfinite(value) for value in values) or min(values) < 0:
        raise ValueError('invalid memory measurement or threshold')
    if minimum_available <= 0 or minimum_free <= 0:
        raise ValueError('memory thresholds must be positive')
    if observed['available_gib'] < minimum_available or observed['free_gib'] < minimum_free:
        raise ValueError('insufficient available or immediately free memory; do not start the exporter yet')
    return observed


def memory_gate(args):
    return require_memory({'observed_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                           'available_gib': available_gib(), 'free_gib': free_gib()},
                          args.minimum_available_gib, args.minimum_free_gib)


def ready(run):
    identity = json.loads((run/'identity.json').read_text())
    if identity['source_modules'] != 175187:
        raise ValueError('not the complete submission inventory')
    status = json.loads((run/'status.json').read_text())
    if status['state'] not in ('complete','incomplete') or status.get('running'):
        raise ValueError('source build/replay scheduler has not finished')
    complete_build_receipts(run, identity)
    headline = run/'headline-audit'
    if json.loads((headline/'identity.json').read_text())['run_identity'] != identity:
        raise ValueError('headline audit belongs to a different run')
    result = json.loads((headline/'result.json').read_text())
    if result.get('accepted') is not True or result.get('targets') != list(TARGETS):
        raise ValueError('headline statement/axiom audit has not accepted all targets')
    return identity


def comparison(local, published):
    raw = local['bytes']==published['bytes'] and local['sha256']==published['sha256']
    payload = (local['payload_bytes']==published['payload_bytes']
               and local['payload_sha256']==published['payload_sha256'])
    a = json.loads(json.dumps(local['metadata']))
    b = json.loads(json.dumps(published['metadata']))
    local_git = a['meta']['lean'].pop('githash')
    published_git = b['meta']['lean'].pop('githash')
    return {'raw_byte_identical':raw,'declaration_payload_byte_identical':payload,
            'metadata_equal_except_git_stamp':a==b, 'local_git_stamp':local_git,
            'published_git_stamp':published_git,
            'only_metadata_line_differs':payload and local['header_utf8']!=published['header_utf8']}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('run_dir',type=Path)
    ap.add_argument('--build-receipt',type=Path,required=True)
    ap.add_argument('--controls',type=Path,required=True)
    ap.add_argument('--targets',type=Path,required=True)
    ap.add_argument('--published-fingerprint',type=Path,required=True)
    ap.add_argument('--output-dir',type=Path,required=True)
    ap.add_argument('--minimum-available-gib',type=float,default=160)
    ap.add_argument('--minimum-free-gib',type=float,default=192,
                    help='immediately free memory required both before auditing and before export')
    args = ap.parse_args()
    run, out = args.run_dir.resolve(), args.output_dir.resolve()
    if out.exists():
        raise ValueError('use a new output directory')
    identity = ready(run)
    memory_before_audit = memory_gate(args)
    repo = Path(__file__).resolve().parents[1]
    build = json.loads(args.build_receipt.read_text())
    binary = Path(build['executable'])
    controls = json.loads(args.controls.read_text())
    if not (build['rc']==0 and build['sources_unchanged'] and controls['passed'] is True
            and sha(binary)==build['executable_sha256']==controls['exporter_sha256']):
        raise ValueError('exporter build/control identity failed')
    for name,digest in build['upstream_inputs'].items():
        if sha(Path(build['cwd'])/name) != digest:
            raise ValueError('upstream exporter input changed: '+name)
    if sha(args.targets)!=TARGETS_SHA:
        raise ValueError('target list differs from pinned published inventory')
    targets = args.targets.read_text().split()
    if len(targets)!=len(set(targets)) or not set(TARGETS)<=set(targets):
        raise ValueError('missing or repeated export targets')
    published = json.loads(args.published_fingerprint.read_text())
    if published['sha256']!=PUBLISHED_SHA or published['bytes']!=61570595788:
        raise ValueError('published reference identity differs')
    fp_source = repo/'tools/fingerprint_export.py'
    if sha(fp_source)!=published['tool_sha256'] or sha(fp_source)!=controls['fingerprint_tool_sha256']:
        raise ValueError('fingerprinting implementation changed since controls/reference')
    if shutil.disk_usage(out.parent).free < 100*1024**3:
        raise ValueError('less than 100 GiB free for separate export')
    config = json.loads((run/'config.json').read_text())
    tc, source = Path(config['toolchain']), Path(config['source'])
    packages = [source/'.lake/packages'/p['name']/'.lake/build/lib/lean'
                for p in json.loads((source/'lake-manifest.json').read_text())['packages']]
    env = os.environ.copy()
    env.update(PATH=f'{tc}/bin:/tmp/grh-tools/local/bin:/usr/local/bin:/usr/bin:/bin',
               LD_LIBRARY_PATH=f'{tc}/lib/lean:/tmp/grh-tools/local/lib',
               LEAN_PATH=':'.join(map(str,[run/'lib',*packages])),
               LEAN_NUM_THREADS='1',LEAN_ABORT_ON_PANIC='1')
    prefix = ['/usr/bin/proccontrol','-m','aslr','-s','disable'] if sys.platform.startswith('freebsd') else []
    command = prefix+[str(binary),'Main','--',*targets]
    runtime_listing = subprocess.check_output(['ldd',str(binary)],env=env,text=True)
    runtime_paths = [Path(p) for p in re.findall(r'=> (/[^\s]+)',runtime_listing)]
    if not runtime_paths:
        raise ValueError('exporter shared libraries were not identified')
    frozen_paths = [Path(__file__),fp_source,repo/'tools/run_headline_audit.py',repo/'tools/verify_parallel.py',
                    repo/'tools/guard_source_memory.py',repo/'tools/audit_comparator_result.py',
                    repo/'tools/audit_run.py',repo/'tools/audit_duplicate_replays.py',binary,
                    args.build_receipt,args.controls,args.targets,args.published_fingerprint,
                    run/'identity.json',run/'receipts.jsonl',run/'headline-audit/result.json',*runtime_paths]
    frozen = {str(p.resolve()):sha(p) for p in frozen_paths}
    out.mkdir()
    (out/'runtime-ldd.log').write_text(runtime_listing)
    save(out/'identity.json',{'started':datetime.datetime.now(datetime.timezone.utc).isoformat(),
         'pid':os.getpid(),'run_identity':identity,'command':command,'lean_path':env['LEAN_PATH'],
         'memory_requirements': {'available_gib': args.minimum_available_gib, 'free_gib': args.minimum_free_gib},
         'memory_before_audit': memory_before_audit,
         'frozen_inputs':frozen,'scope':'Unsandboxed fresh source export; raw and payload byte comparisons only.'})

    def audit(label):
        p = subprocess.run([sys.executable,str(repo/'tools/audit_run.py'),str(run),'--verify-files'],
                           capture_output=True,text=True)
        (out/(label+'.log')).write_text(p.stdout+p.stderr)
        result = json.loads(p.stdout)
        if p.returncode!=0 or result['module_checks_complete'] is not True or result['errors']:
            raise ValueError('complete module audit failed: '+label)
        save(out/(label+'.json'),result)

    try:
        audit('preflight')
        save(out/'memory-before-export.json',memory_gate(args))
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
        export = out/'solution.ndjson'
        with export.open('wb') as output,(out/'exporter.log').open('wb') as log:
            p = subprocess.Popen(command,env=env,stdout=output,stderr=log,cwd=out)
            save(out/'status.json',{'state':'running','pid':p.pid,'driver_pid':os.getpid()})
            rc = p.wait()
        if rc!=0:
            raise ValueError('exporter exited with code '+str(rc))
        local = fingerprint(export)
        audit('postflight')
        if any(sha(p)!=h for p,h in frozen.items()):
            raise ValueError('frozen export input changed')
        result = {'state':'finished','finished':datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  'exporter_rc':rc,'inputs_unchanged':True,'local':local,
                  'comparison':comparison(local,published),'scope':'Raw and declaration-payload byte comparison; not a canonical sandboxed build.'}
        save(out/'result.json',result)
        save(out/'status.json',{'state':'finished','comparison':result['comparison']})
        print(json.dumps(result),flush=True)
        return 0 if result['comparison']['declaration_payload_byte_identical'] else 1
    except Exception as e:
        save(out/'status.json',{'state':'stopped','error':str(e),'accepted':False})
        raise


if __name__ == '__main__':
    raise SystemExit(main())
