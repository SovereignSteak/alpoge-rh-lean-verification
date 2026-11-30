import datetime,hashlib,json,os,resource,subprocess,time
from pathlib import Path
base=Path('/home/jake/codex/grh/alpoge-rh-lean-verification/verification')
work=Path('/home/jake/codex/grh/runs/parallel')
bin=Path('/tmp/grh-lean-source/lean4-4.36.0/build/release/stage1/bin')
def sha(p):
 with open(p,'rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def now():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def save(p,obj):
 q=p.with_suffix('.tmp');q.write_text(json.dumps(obj,indent=2)+'\n');q.replace(p)
env=os.environ.copy();env['LEAN_ABORT_ON_PANIC']='1';env['LEAN_NUM_THREADS']='1'
env['LD_LIBRARY_PATH']='/tmp/grh-tools/local/lib:/tmp/grh-lean-source/lean4-4.36.0/build/release/stage1/lib/lean'
controls=[]
for engine,checker,flags in [('lean436',bin/'leanchecker',['--from-export']),('paranoid',bin/'leanchecker-paranoid',['--from-export']),('con-leche',Path('/tmp/grh-verify/con-leche-5dc36dc1/.lake/build/bin/con-leche'),['--verified','--jobs=4'])]:
 for name,input,expected in [('valid',Path('/tmp/grh-verify/comparator-smoke/Solution.export'),0),('invalid',Path('/tmp/grh-verify/paranoid-controls/AddFalse.ndjson'),1)]:
  log=base/(engine+'-proof-control-'+name+'.log')
  command=[str(checker)]+flags+[str(input)]
  start=time.monotonic()
  with log.open('w') as f: result=subprocess.run(command,env=env,stdout=f,stderr=subprocess.STDOUT)
  record={'engine':engine,'name':name,'command':command,'rc':result.returncode,'expected_rc':expected,'seconds':time.monotonic()-start,'log':log.name,'input_sha256':sha(input),'checker_sha256':sha(checker)}
  controls.append(record);print(json.dumps(record),flush=True);save(base/'export-proof-controls.json',controls)
  if result.returncode!=expected:raise RuntimeError('unexpected control outcome; full paranoid run not started')
checker=bin/'leanchecker-paranoid';checker_hash=sha(checker)
inputs=json.loads((base/'export-inputs.json').read_text())
entry=next(e for e in inputs if e['file']=='solution.ndjson');input=Path('/tmp/grh-verify')/entry['file'];s=input.stat()
if (s.st_size,s.st_mtime_ns)!=(entry['bytes'],entry['mtime_ns']):raise RuntimeError('input changed after SHA-256 audit')
command=[str(checker),'--from-export',str(input)]
log=work/'paranoid-full.log';receipt=base/'paranoid-full.json'
record={'state':'running','started':now(),'command':command,'checker_sha256':checker_hash,'lean_commit':'611c117bfaf7b7ae1cfcf246ce6fba31e8f509e9','input':entry,'log':log.name,'LEAN_ABORT_ON_PANIC':'1','LEAN_NUM_THREADS':'1'}
start=time.monotonic()
with log.open('w') as f:
 proc=subprocess.Popen(command,env=env,stdout=f,stderr=subprocess.STDOUT)
 record['pid']=proc.pid;save(receipt,record);print(json.dumps(record),flush=True);rc=proc.wait()
unchanged=(input.stat().st_size,input.stat().st_mtime_ns)==(entry['bytes'],entry['mtime_ns'])
record.update(state='finished',finished=now(),rc=rc,seconds=time.monotonic()-start,input_metadata_unchanged=unchanged,checker_unchanged=sha(checker)==checker_hash,max_rss_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,log_sha256=sha(log))
save(receipt,record);(base/'paranoid-full.log').write_bytes(log.read_bytes());print(json.dumps(record),flush=True)
raise SystemExit(0 if rc==0 and unchanged and record['checker_unchanged'] else 1)
