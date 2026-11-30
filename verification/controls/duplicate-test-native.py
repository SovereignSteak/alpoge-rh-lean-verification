import sys,subprocess,json,hashlib,datetime
sys.path.insert(0,'/tmp/grh-verify/duplicate-replay');from environment import *
cmd=['/usr/bin/proccontrol','-m','aslr','-s','disable','/tmp/grh-verify/duplicate-replay/check-duplicates'];rows=[]
for target in ['Valid','Invalid','Mathlib.Analysis.Normed.Operator.Mul']:
 r=subprocess.run(cmd+[target],env=env,capture_output=True,text=True)
 log=repo/'verification/controls'/('duplicate-native-'+target.replace('.','_')+'.log');log.write_text(r.stdout+r.stderr)
 row={'target':target,'rc':r.returncode,'command':cmd+[target],'log':log.name,'log_sha256':hashlib.sha256(log.read_bytes()).hexdigest(),'output':r.stdout+r.stderr};print(json.dumps(row),flush=True);rows.append(row)
 if target=='Invalid':assert r.returncode!=0 and ('mismatch' in row['output'] or 'PANIC' in row['output']),row
 else:assert r.returncode==0 and json.loads(r.stdout.splitlines()[-1])['accepted'] is True,row
record={'time':datetime.datetime.now(datetime.timezone.utc).isoformat(),'passed':True,'executable_sha256':hashlib.sha256(Path(cmd[-1]).read_bytes()).hexdigest(),'controls':rows}
(repo/'verification/duplicate-replay-native-controls.json').write_text(json.dumps(record,indent=2)+'\n')
