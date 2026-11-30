"""Exercise the pinned exporter before using it on the complete fresh build."""
from pathlib import Path
import datetime, hashlib, importlib.util, json, os, resource, shutil, subprocess, time

repo = Path('/home/jake/codex/grh/alpoge-rh-lean-verification')
work = Path('/tmp/grh-verify/export-reproduction')
out = work/'controls'
out.mkdir(exist_ok=False)
tc = Path('/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1')
build = json.loads((work/'build.json').read_text())
binary = Path(build['executable'])
native = Path('/tmp/grh-lean-source/lean4-4.36.0/build/release/stage1/bin/leanchecker')
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert build['rc'] == 0 and build['sources_unchanged'] and sha(binary)==build['executable_sha256']
spec = importlib.util.spec_from_file_location('fp',repo/'tools/fingerprint_export.py')
fp = importlib.util.module_from_spec(spec); spec.loader.exec_module(fp)
env = os.environ.copy()
env.update(PATH=f'{tc}/bin:/tmp/grh-tools/local/bin:/usr/local/bin:/usr/bin:/bin',
           LD_LIBRARY_PATH=f'{tc}/lib/lean:/tmp/grh-tools/local/lib',
           LEAN_ABORT_ON_PANIC='1', LEAN_NUM_THREADS='1')
env.pop('LEAN_PATH',None)
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
commands = []

def run(label, command, current_env, stdout_file=None):
    begun = time.monotonic()
    log = out/(label+'.log')
    with log.open('wb') as errors:
        if stdout_file:
            with stdout_file.open('wb') as output:
                proc = subprocess.run(command,env=current_env,stdout=output,stderr=errors,cwd=out)
        else:
            proc = subprocess.run(command,env=current_env,stdout=errors,stderr=subprocess.STDOUT,cwd=out)
    row = {'label':label,'command':command,'rc':proc.returncode,'seconds':time.monotonic()-begun,
           'log':str(log),'log_sha256':sha(log),'lean_path':current_env.get('LEAN_PATH')}
    commands.append(row)
    print(json.dumps(row),flush=True)
    return proc.returncode

roots = ['Quot','Quot.mk','Quot.lift','Quot.ind','sourceExportProof','sourceExportSentinel']
variants = []
for label, package, value in [('tree','tree',37),('alternate-package','alternate',37),('changed-definition','tree',38)]:
    directory = out/label;directory.mkdir()
    source = directory/'Fixture.lean'
    source.write_text(f'import Init\ndef sourceExportSentinel : Nat := {value}\ntheorem sourceExportProof : sourceExportSentinel = {value} := rfl\n')
    setup = directory/'setup.json'
    setup.write_text(json.dumps({'name':'Fixture','package':package,'isModule':False,'importArts':{},'plugins':[],'dynlibs':[],'options':{}}))
    artifact = directory/'Fixture.olean'
    cmd = ['/usr/bin/proccontrol','-m','aslr','-s','disable',str(tc/'bin/lean.real'),'-j1','--setup',str(setup),'-o',str(artifact),str(source)]
    assert run(label+'-compile',cmd,env)==0
    export_env = dict(env,LEAN_PATH=str(directory))
    export = directory/'fixture.ndjson'
    cmd = ['/usr/bin/proccontrol','-m','aslr','-s','disable',str(binary),'Fixture','--',*roots]
    assert run(label+'-export',cmd,export_env,export)==0
    native_env = dict(env,LD_LIBRARY_PATH='/tmp/grh-lean-source/lean4-4.36.0/build/release/stage1/lib/lean:/tmp/grh-tools/local/lib')
    assert run(label+'-native',[str(native),'--from-export',str(export)],native_env)==0
    variants.append({'label':label,'source_sha256':sha(source),'artifact_sha256':sha(artifact),'fingerprint':fp.fingerprint(export)})

assert variants[0]['artifact_sha256']!=variants[1]['artifact_sha256']
assert variants[0]['fingerprint']['sha256']==variants[1]['fingerprint']['sha256']
assert variants[0]['fingerprint']['payload_sha256']!=variants[2]['fingerprint']['payload_sha256']
missing = run('missing-target',['/usr/bin/proccontrol','-m','aslr','-s','disable',str(binary),'Fixture','--','missingExportTarget'],
              dict(env,LEAN_PATH=str(out/'tree')),out/'missing-target.ndjson')
assert missing != 0
# Fingerprints distinguish metadata-only changes from declaration changes.
original = out/'tree/fixture.ndjson'
data = original.read_bytes();header,body=data.split(b'\n',1)
meta=json.loads(header);meta['meta']['lean']['githash']='819816b2e0a3bf405af45ae5c7af2491d8f5bee6'
modified=out/'metadata-only.ndjson';modified.write_bytes(json.dumps(meta,separators=(',',':')).encode()+b'\n'+body)
changed_meta=fp.fingerprint(modified)
assert changed_meta['sha256']!=variants[0]['fingerprint']['sha256']
assert changed_meta['payload_sha256']==variants[0]['fingerprint']['payload_sha256']
assert sha(binary)==build['executable_sha256']
result={'finished':datetime.datetime.now(datetime.timezone.utc).isoformat(),'passed':True,
        'control_driver_sha256':sha(__file__),'exporter_sha256':sha(binary),'native_checker_sha256':sha(native),
        'fingerprint_tool_sha256':sha(repo/'tools/fingerprint_export.py'),'variants':variants,'commands':commands,
        'missing_target_rc':missing,'metadata_only_fingerprint':changed_meta,
        'scope':'Small controls: different package metadata preserves identical export bytes; changed definition changes the payload; missing target fails; all three valid exports pass the native kernel. Not a result for the submitted proof.'}
(work/'controls.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result),flush=True)
