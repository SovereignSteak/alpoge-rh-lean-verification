from pathlib import Path
import datetime,hashlib,importlib.util,json,os,resource,time
repo=Path('/home/jake/codex/grh/alpoge-rh-lean-verification');base=Path('/tmp/grh-verify/allocator-probe');root=Path('/tmp/grh-verify/lean');tc=Path('/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1');run=Path('/home/jake/codex/grh/runs/parallel/full')
spec=importlib.util.spec_from_file_location('runner',repo/'tools/verify_parallel.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.chdir(root)
env=os.environ.copy();env.pop('LD_PRELOAD',None);env['PATH']=str(tc/'bin')+':/tmp/grh-tools/local/bin:/usr/local/bin:/usr/bin:/bin';env['LD_LIBRARY_PATH']=str(tc/'lib/lean')+':/tmp/grh-tools/local/lib';env['LEAN_ABORT_ON_PANIC']='1';env['LEAN_NUM_THREADS']='1';lib=base/'build/libmimalloc.so.3.4';rows=[]
def trial(name,command,mode,custom_env):
 e=custom_env.copy()
 if mode=='mimalloc':e['LD_PRELOAD']=str(lib)
 log=base/(name+'-'+mode+'.log');start=time.monotonic()
 with log.open('w') as handle:
  proc=m.SpawnedProcess(command,e,handle)
  pid,status,usage=os.wait4(proc.pid,0);assert pid==proc.pid;proc.returncode=os.waitstatus_to_exitcode(status)
 result={'name':name,'mode':mode,'command':command,'rc':proc.returncode,'wall_seconds':time.monotonic()-start,'user_seconds':usage.ru_utime,'system_seconds':usage.ru_stime,'max_rss_kib':usage.ru_maxrss,'log_sha256':m.sha(log),'output':log.read_text()};rows.append(result);print(json.dumps(result),flush=True);return result
checker='/tmp/grh-verify/lean4lean-67f63b0c/.lake/build/bin/check-exact';check_env=env|{'LEAN_PATH':'/tmp/grh-verify/replay-controls'}
for engine in ['lean','lean4lean']:
 for target in ['Valid','Invalid']:
  r=trial(engine+'-'+target,[checker,engine,target],'mimalloc',check_env);expected=0 if target=='Valid' else 1 if engine=='lean' else -6;assert r['rc']==expected,r
  if target=='Valid':assert json.loads(r['output'].splitlines()[-1])['accepted'] is True
old=json.loads((repo/'verification/performance/spawn-controls.json').read_text());selected=[r for r in old['results'] if r.get('byte_identical')];assert len(selected)==3
packages=json.loads((root/'lake-manifest.json').read_text())['packages'];env['LEAN_PATH']=':'.join(map(str,[run/'lib']+[root/'.lake/packages'/p['name']/'.lake/build/lib/lean' for p in packages]))
for i,item in enumerate(selected):
 for mode in (['baseline','mimalloc'] if i%2==0 else ['mimalloc','baseline']):
  command=item['command'].copy();artifact=base/(f'build-{i}-{mode}.olean');command[command.index('-o')+1]=str(artifact)
  r=trial('build-'+str(i),command,mode,env);r['module']=item['module'];r['artifact_sha256']=m.sha(artifact) if artifact.exists() else None;r['reference_sha256']=item['baseline_sha256'];r['byte_identical']=r['artifact_sha256']==r['reference_sha256'];assert r['rc']==0 and r['byte_identical'],r
  print(json.dumps({'artifact_identity':r}),flush=True)
report={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'allocator_library':str(lib),'allocator_sha256':m.sha(lib),'mimalloc_commit':'acf2fdd329f9dc2a7ffe3f12a133fe7175e39378','compiler_sha256':m.sha(tc/'bin/lean.real'),'checker_sha256':m.sha(Path(checker)),'controls_passed':True,'trials':rows,'scope':'Isolated performance and correctness controls. The live verification run has not changed allocator.'}
(repo/'verification/performance/allocator-trials.json').write_text(json.dumps(report,indent=2)+'\n')
