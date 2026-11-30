from pathlib import Path
import datetime,hashlib,json,os,subprocess
repo=Path('/home/jake/codex/grh/alpoge-rh-lean-verification');tc=Path('/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1');env=os.environ.copy();env['PATH']=str(tc/'bin')+':/tmp/grh-tools/local/bin:/usr/local/bin:/usr/bin:/bin';env['LD_LIBRARY_PATH']=str(tc/'lib/lean')+':/tmp/grh-tools/local/lib';env['LEAN_PATH']='/tmp/grh-verify/axiom-controls';env['LEAN_ABORT_ON_PANIC']='1';cmd=['/usr/bin/proccontrol','-m','aslr','-s','disable',str(tc/'bin/lean.real'),'-j1','--run',str(repo/'tools/AuditAxioms.lean'),'AxiomFixture'];results=[]
for name,expected in [('controlAllowed',0),('controlForbiddenUse',1),('missingTarget',1)]:
 p=subprocess.run(cmd+[name],cwd=repo,env=env,capture_output=True,text=True);text=p.stdout+p.stderr;log=repo/'verification/controls'/('axiom-'+name+'.log');log.write_text(text);row={'target':name,'exit_code':p.returncode,'output':text,'log_sha256':hashlib.sha256(log.read_bytes()).hexdigest()};assert p.returncode==expected,row
 if name!='missingTarget':
  result=json.loads(p.stdout.splitlines()[-1]);assert result['cached_axiom_extension_used'] is False
  assert result['targets'][0]['axioms']==(['propext'] if expected==0 else ['controlForbidden'])
  assert result['accepted']==(expected==0)
 else:assert 'failed to trace' in text
 results.append(row);print(json.dumps(row),flush=True)
summary={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'passed':True,'source_sha256':hashlib.sha256((repo/'tools/AuditAxioms.lean').read_bytes()).hexdigest(),'controls':results,'scope':'Controls only; the full Main axiom trace must run after the fresh source build completes.'};(repo/'verification/axiom-audit-controls.json').write_text(json.dumps(summary,indent=2)+'\n')
(repo/'verification/controls/AxiomFixture.lean').write_bytes(Path('/tmp/grh-verify/axiom-controls/AxiomFixture.lean').read_bytes())
