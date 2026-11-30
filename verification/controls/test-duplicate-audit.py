from pathlib import Path
import datetime,hashlib,json,shutil,sys,tempfile
repo=Path('/home/jake/codex/grh/alpoge-rh-lean-verification');live=Path('/home/jake/codex/grh/runs/parallel/full');sys.path.insert(0,str(repo/'tools'))
from audit_duplicate_replays import audit_duplicates
identity=json.loads((live/'duplicate-replay/identity.json').read_text())['main_run_identity'];primary={};prior={}
for line in (live/'receipts.jsonl').read_text().splitlines():
 r=json.loads(line);key=(r['stage'],r['module'])
 if key in primary:prior.setdefault(key,[]).append(primary[key])
 primary[key]=r
with tempfile.TemporaryDirectory(prefix='duplicate-audit-controls-') as tmp:
 run=Path(tmp);shutil.copytree(live/'duplicate-replay',run/'duplicate-replay');di=json.loads((run/'duplicate-replay/identity.json').read_text())
 for r in di['original_failures']:
  p=run/r['log'];p.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(live/r['log'],p)
 rows=[json.loads(x) for x in (run/'duplicate-replay/receipts.jsonl').read_text().splitlines()]
 def write(items):(run/'duplicate-replay/receipts.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in items))
 def check(name,expected,verify=False,prior_override=None):
  accepted,errors=audit_duplicates(run,identity,primary,verify,prior_records=prior if prior_override is None else prior_override);r={'name':name,'accepted_count':len(accepted),'errors':errors};assert bool(errors)==expected,r;return r
 results=[check('valid-complete-evidence',False,True)];assert results[0]['accepted_count']==42
 missing_prior=dict(prior);missing_prior[('lean4lean','Init.Data.Array.Int')]=[]
 results.append(check('missing-original-journal-receipt',True,prior_override=missing_prior))
 bad=json.loads(json.dumps(rows));bad[0]['inputs'][0]['sha256']='0'*64;write(bad);results.append(check('altered-artifact',True));write(rows)
 log=run/'duplicate-replay'/rows[0]['log'];content=log.read_bytes();log.write_bytes(content+b'\n');results.append(check('altered-log',True));log.write_bytes(content)
 original=run/'duplicate-replay/original-logs/Std.Data.DTreeMap.Internal.Balancing.log';content=original.read_bytes();original.write_bytes(content+b'\n');results.append(check('altered-preserved-original-log',True));original.write_bytes(content)
 bad=json.loads(json.dumps(rows));bad[0]['checker_sha256']='0'*64;write(bad);results.append(check('changed-checker',True));write(rows)
 write(rows[1:]);results.append(check('missing-receipt',True));write(rows)
 bad=json.loads(json.dumps(rows));bad[0]['accepted']=False;bad[0]['rc']=1;write(bad);results.append(check('failed-retry-under-success-status',True));write(rows)
 p=run/'duplicate-replay/identity.json';bad=json.loads(p.read_text());bad['main_run_identity']['checker']='other';p.write_text(json.dumps(bad));results.append(check('changed-primary-identity',True))
 report={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'passed':True,'audit_sha256':hashlib.sha256((repo/'tools/audit_duplicate_replays.py').read_bytes()).hexdigest(),'controls':results,'scope':'Evidence-integrity controls on copies of actual supplemental receipts; proof controls are recorded separately.'}
 (repo/'verification/duplicate-replay-audit-controls.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
