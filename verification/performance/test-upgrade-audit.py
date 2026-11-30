from pathlib import Path
import datetime,hashlib,json,subprocess,sys,tempfile
repo=Path('/home/jake/codex/grh/alpoge-rh-lean-verification');candidate=Path('/tmp/grh-verify/verify_parallel-v2.py')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
with tempfile.TemporaryDirectory(prefix='grh-upgrade-audit-') as tmp:
 r=Path(tmp);(r/'source-manifest.jsonl').write_text(json.dumps({'module':'Valid','path':'src/Valid.lean','sha256':'source','imports':[]})+'\n');(r/'dependency-manifest.jsonl').write_text('')
 old={'runner':sha(repo/'verification/performance/verify_parallel-v1.py'),'compiler':'control','checker':'control','source_manifest':sha(r/'source-manifest.jsonl'),'dependency_manifest':sha(r/'dependency-manifest.jsonl'),'source_modules':1,'dependency_modules':0};new=old|{'runner':sha(candidate)}
 (r/'identity.json').write_text(json.dumps(new));(r/'config.json').write_text(json.dumps({'launcher':'posix_spawn'}));(r/'status.json').write_text(json.dumps({'state':'complete','updated':'control fixture'}))
 before=(json.dumps({'stage':'build','module':'Valid','rc':0,'input_sha256':'source','artifact_sha256':'artifact'})+'\n').encode();after=[]
 for stage in ['lean','lean4lean']:
  log=stage+'.log';(r/log).write_text(json.dumps({'module':'Valid','engine':stage,'accepted':True,'declarations':1})+'\n');after.append({'stage':stage,'module':'Valid','rc':0,'artifact_sha256':'artifact','log':log,'declarations':1,'runner_sha256':new['runner']})
 history=[{'old_identity':old,'new_identity':new,'previous_runner':str(repo/'verification/performance/verify_parallel-v1.py'),'receipt_journal_bytes_before_resume':len(before),'receipt_journal_sha256_before_resume':hashlib.sha256(before).hexdigest()}]
 def write_journal(prefix=before,rows=after):(r/'receipts.jsonl').write_bytes(prefix+''.join(json.dumps(x)+'\n' for x in rows).encode())
 def run(label):
  result=subprocess.run([sys.executable,str(repo/'tools/audit_run.py'),str(r)],capture_output=True,text=True);assert result.returncode==1,result.stderr; data=json.loads(result.stdout);return {'control':label,'errors':data['errors'],'missing_receipts':data['missing_receipts']}
 (r/'runner-upgrades.json').write_text(json.dumps(history));write_journal();results=[run('consistent-history')];assert results[-1]['errors']==[] and results[-1]['missing_receipts']==0
 write_journal(before.replace(b'"source"',b'"tamper"'));results.append(run('modified-prefix'));assert any('before runner upgrade changed' in x for x in results[-1]['errors'])
 write_journal();bad=[dict(x) for x in after];bad[0].pop('runner_sha256');write_journal(rows=bad);results.append(run('missing-runner-version'));assert any('lacks its runner version' in x for x in results[-1]['errors'])
 write_journal();history[0]['new_identity']=new|{'checker':'changed'};(r/'runner-upgrades.json').write_text(json.dumps(history));results.append(run('changed-proof-input'));assert any('changed proof input' in x for x in results[-1]['errors'])
 report={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'passed':True,'audit_script_sha256':sha(repo/'tools/audit_run.py'),'scope':'Isolated receipt fixtures test upgrade bookkeeping only; they are not proof-checking results.','controls':results}
 (repo/'verification/performance/upgrade-audit-controls.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
