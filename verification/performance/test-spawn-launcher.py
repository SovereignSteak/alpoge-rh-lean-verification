from pathlib import Path
import collections,datetime,fcntl,hashlib,importlib.util,json,os,resource,signal,subprocess,tempfile,time
spec=importlib.util.spec_from_file_location('candidate','/tmp/grh-verify/verify_parallel-v2.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
root=Path('/tmp/grh-verify/lean');base=Path('/tmp/grh-verify/spawn-controls');base.mkdir(exist_ok=True);os.chdir(root)
env=os.environ.copy();tc=Path('/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1');env['PATH']=str(tc/'bin')+':/tmp/grh-tools/local/bin:/usr/local/bin:/usr/bin:/bin';env['LD_LIBRARY_PATH']=str(tc/'lib/lean')+':/tmp/grh-tools/local/lib';env['LEAN_ABORT_ON_PANIC']='1';env['LEAN_NUM_THREADS']='1'
results=[]
def run(name,cmd,env=env):
 log=base/(name+'.log');start=time.monotonic()
 with log.open('w') as f:
  proc=m.SpawnedProcess(cmd,env,f)
  was_running=proc.poll() is None
  while proc.poll() is None:time.sleep(.05)
 text=log.read_text();row={'name':name,'command':cmd,'rc':proc.returncode,'seconds':time.monotonic()-start,'initially_running':was_running,'output':text,'log_sha256':m.sha(log)};results.append(row);print(json.dumps(row),flush=True);return row
with tempfile.TemporaryFile() as inherited:
 fd=fcntl.fcntl(inherited.fileno(),fcntl.F_DUPFD,4096);os.set_inheritable(fd,True)
 child="import os,json,sys; closed=False\ntry:os.fstat(4096)\nexcept OSError:closed=True\nprint(json.dumps({'cwd':os.getcwd(),'env':os.environ.get('GRH_LAUNCH_CONTROL'),'fd_closed':closed}));print('stderr-marker',file=sys.stderr)"
 control_env=env|{'GRH_LAUNCH_CONTROL':'preserved'}
 row=run('process-semantics',['/usr/local/bin/python3.12','-c',child],control_env);os.close(fd);assert row['rc']==0
 answer=next(json.loads(line) for line in row['output'].splitlines() if line.startswith('{'))
 assert answer=={'cwd':str(root),'env':'preserved','fd_closed':True};assert 'stderr-marker' in row['output']
row=run('nonzero-exit',['/bin/sh','-c','exit 7']);assert row['rc']==7
row=run('signal-exit',['/bin/sh','-c','kill -TERM $$']);assert row['rc']==-signal.SIGTERM
with (base/'missing-executable.log').open('w') as f:
 try:m.SpawnedProcess(['/tmp/grh-nonexistent-executable-control'],env,f)
 except FileNotFoundError:results.append({'name':'missing-executable','error':'FileNotFoundError'})
 else:raise AssertionError('missing executable accepted')
with (base/'aslr-child.log').open('w') as f:
 proc=m.SpawnedProcess(['/bin/sleep','2'],env,f)
 query=subprocess.check_output(['/usr/bin/proccontrol','-m','aslr','-q','-p',str(proc.pid)],text=True)
 while proc.poll() is None:time.sleep(.05)
 assert 'force disabled' in query and proc.returncode==0
 results.append({'name':'aslr-inheritance','output':query,'rc':proc.returncode})
new_mem=m.available_gib();values=list(map(int,subprocess.check_output(['/sbin/sysctl','-n','vm.stats.vm.v_free_count','vm.stats.vm.v_inactive_count','hw.pagesize'],text=True).split()));old_mem=sum(values[:2])*values[2]/2**30;assert abs(new_mem-old_mem)<4
results.append({'name':'memory-query','new_gib':new_mem,'command_gib':old_mem})
with tempfile.TemporaryDirectory(prefix='grh-migration-control-') as t:
 t=Path(t);prior=t/'prior.py';prior.write_text('prior scheduler fixture');(t/'receipts.jsonl').write_text('preserved journal fixture\n')
 old={'runner':m.sha(prior),'compiler':'fixed','checker':'fixed','source_manifest':'fixed','dependency_manifest':'fixed'};new=old|{'runner':'new runner'}
 for label,other,previous in [('missing-previous',new,None),('changed-source',new|{'source_manifest':'changed'},prior),('changed-checker',new|{'checker':'changed'},prior)]:
  try:m.record_runner_upgrade(t,old,other,previous)
  except RuntimeError:results.append({'name':'migration-'+label,'rejected':True})
  else:raise AssertionError(label)
 m.record_runner_upgrade(t,old,new,prior);hist=json.loads((t/'runner-upgrades.json').read_text());assert len(hist)==1 and hist[0]['receipt_journal_sha256_before_resume']==m.sha(t/'receipts.jsonl')
 results.append({'name':'migration-runner-only','accepted':True})
check_env=env|{'LEAN_PATH':'/tmp/grh-verify/replay-controls'};checker='/tmp/grh-verify/lean4lean-67f63b0c/.lake/build/bin/check-exact'
for engine in ['lean','lean4lean']:
 for target in ['Valid','Invalid']:
  row=run(engine+'-'+target,[checker,engine,target],check_env)
  expected=0 if target=='Valid' else (1 if engine=='lean' else -6)
  assert row['rc']==expected,row
  if target=='Valid':assert json.loads(row['output'].splitlines()[-1])['accepted'] is True
# Compile representative submitted modules into isolated outputs with unchanged options.
run_dir=Path('/home/jake/codex/grh/runs/parallel/full');records=[json.loads(line) for line in (run_dir/'receipts.jsonl').read_text().splitlines()]
passed=[r for r in records if r['stage']=='build' and r['rc']==0]
selected=[]
for prefix in ['GroundTheory.LocalFields.','Formalism.','GroundTheory.HeightsAndTheta.']:
 candidates=[r for r in passed if r['module'].startswith(prefix)]
 if candidates:selected.append(min(candidates,key=lambda r:abs(r['seconds']-25)))
assert len(selected)==3
manifest=json.loads((root/'lake-manifest.json').read_text());package_dirs=[root/'.lake/packages'/p['name']/'.lake/build/lib/lean' for p in manifest['packages']]
build_env=env|{'LEAN_PATH':':'.join(map(str,[run_dir/'lib']+package_dirs))}
for i,original in enumerate(selected):
 module=original['module'];setup=base/f'build-{i}.json';artifact=base/f'build-{i}.olean'
 opts={'autoImplicit':False,'relaxedAutoImplicit':False,'maxSynthPendingDepth':3,'pp.unicode.fun':True,'maxHeartbeats':4000000}
 if module.startswith(('GroundTheory.LocalFields.','GroundTheory.GlobalFields.')):opts['synthInstance.maxHeartbeats']=400000
 setup.write_text(json.dumps({'name':module,'package':'tree','isModule':False,'importArts':{},'dynlibs':[],'plugins':[],'options':opts}))
 row=run(f'build-{i}',[str(tc/'bin/lean.real'),'-j1','--tstack=400000','--setup',str(setup),'-o',str(artifact),str(root/'src'/(module.replace('.','/')+'.lean'))],build_env)
 row['module']=module;row['artifact_sha256']=m.sha(artifact) if artifact.exists() else None;row['baseline_sha256']=original['artifact_sha256'];row['byte_identical']=row['artifact_sha256']==row['baseline_sha256'];assert row['rc']==0 and row['byte_identical'],row
 print(json.dumps({'build_identity':row}),flush=True)
summary={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'candidate_sha256':m.sha(Path('/tmp/grh-verify/verify_parallel-v2.py')),'passed':True,'results':results}
out=Path('/home/jake/codex/grh/alpoge-rh-lean-verification/verification/performance/spawn-controls.json');out.write_text(json.dumps(summary,indent=2)+'\n')
print('All launcher, migration, replay and compilation controls passed',flush=True)
