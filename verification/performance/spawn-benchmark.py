from pathlib import Path
import datetime,json,os,resource,statistics,subprocess,time
out=Path('/home/jake/codex/grh/alpoge-rh-lean-verification/verification/performance')
load=bytearray(512*1024*1024)
for i in range(0,len(load),4096): load[i]=1
rows=[]
with open(os.devnull,'wb') as sink:
 for cycle in range(3):
  for mode in ('popen','posix_spawn'):
   samples=[]
   for i in range(12):
    start=time.monotonic()
    if mode=='popen':
     p=subprocess.Popen(['/usr/bin/true'],cwd='/tmp',stdout=sink,stderr=subprocess.STDOUT);rc=p.wait()
    else:
     pid=os.posix_spawn('/usr/bin/true',['/usr/bin/true'],os.environ,file_actions=[(os.POSIX_SPAWN_DUP2,sink.fileno(),1),(os.POSIX_SPAWN_DUP2,sink.fileno(),2)])
     _,status=os.waitpid(pid,0);rc=os.waitstatus_to_exitcode(status)
    assert rc==0
    samples.append(time.monotonic()-start)
   rows.append({'cycle':cycle,'mode':mode,'seconds':samples,'median':statistics.median(samples),'sum':sum(samples)})
 errors={}
 for mode in ('popen','posix_spawn'):
  try:
   if mode=='popen':subprocess.Popen(['/tmp/grh-nonexistent-executable-control'])
   else:os.posix_spawn('/tmp/grh-nonexistent-executable-control',['/tmp/grh-nonexistent-executable-control'],os.environ)
  except OSError as e:errors[mode]={'type':type(e).__name__,'errno':e.errno}
 result={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'parent_payload_bytes':len(load),'max_rss_kib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,'trials':rows,'missing_executable_errors':errors,'scope':'Process-creation benchmark only. No compiler, checker, or running scheduler changed.'}
 (out/'spawn-benchmark.json').write_text(json.dumps(result,indent=2)+'\n')
 print(json.dumps(result,indent=2))
