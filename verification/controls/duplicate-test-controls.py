import sys,subprocess,json,hashlib,datetime
sys.path.insert(0,'/tmp/grh-verify/duplicate-replay');from environment import *
results=[]
for mode,expected in [('valid',0),('collision',0),('bad-header',1),('non-theorem',1),('bad-body',None)]:
 e=env.copy();e['DUPLICATE_CONTROL']=mode
 cmd=base+[str(repo/'verification/controls/DuplicateReplayControls.lean')]
 r=subprocess.run(cmd,env=e,capture_output=True,text=True)
 log=repo/'verification/controls'/('duplicate-'+mode+'.log');log.write_text(r.stdout+r.stderr)
 row={'control':mode,'command':cmd,'rc':r.returncode,'log':log.name,'log_sha256':hashlib.sha256(log.read_bytes()).hexdigest(),'output':r.stdout+r.stderr}
 print(json.dumps(row),flush=True);results.append(row)
 if expected is None:
  assert r.returncode!=0,row
  assert 'type mismatch' in (r.stdout+r.stderr).lower() or 'PANIC' in r.stderr,row
 else:assert r.returncode==expected,row
 if mode=='bad-header':assert 'duplicate theorem header differs' in row['output']
 if mode=='non-theorem':assert 'non-theorem duplicate' in row['output']
 if expected==0:
  result=json.loads(r.stdout.splitlines()[-1]);assert result['accepted'] is True;assert result['declarations']==(2 if mode=='collision' else 1)
record={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'passed':True,'driver_sha256':hashlib.sha256((repo/'tools/CheckDuplicateTheorems.lean').read_bytes()).hexdigest(),'controls':results,'initial_attempt':'duplicate-initial-syntax.log records a control-fixture syntax error corrected before these tests; no checker result was obtained in that attempt.'}
(repo/'verification/duplicate-replay-controls.json').write_text(json.dumps(record,indent=2)+'\n')
