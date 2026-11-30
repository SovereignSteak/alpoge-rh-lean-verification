#!/usr/bin/env python3
"""Controls for the retry evidence reader; no full-proof verdict."""
import copy, json, sys
from pathlib import Path
repo=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(repo/'tools'))
import audit_paranoid_result as audit
base=repo/'verification'
old=base/'paranoid-attempt-1'
observation=json.loads((old/'paranoid-runtime-observation.json').read_text())
actual=json.loads((old/'paranoid-full.json').read_text())
solution=Path('/tmp/grh-verify/solution.ndjson')
valid=(base/'paranoid-proof-control-valid.log').read_text()
invalid=(base/'paranoid-proof-control-invalid.log').read_text()
fixture=actual|{'state':'finished','rc':0,'finished':audit.now()}
audit.validate_terminal(fixture,observation,valid,solution)
cases=[{'case':'synthetic_success_with_small_valid_log','accepted':True}]
def reject(name,record,log=valid,seen=observation):
 try:audit.validate_terminal(record,seen,log,solution)
 except (ValueError,KeyError) as error:cases.append({'case':name,'rejected':True,'reason':str(error)})
 else:raise AssertionError(name)
reject('actual_OS_terminated_attempt',actual,(old/'paranoid-full.log').read_text())
for name,changes in [('pending',{'state':'running'}),('nonzero',{'rc':1}),('signal',{'rc':-9}),('changed_input',{'input_metadata_unchanged':False}),('changed_checker',{'checker_unchanged':False}),('different_pid',{'pid':-1}),('different_binary',{'checker_sha256':'0'*64}),('wrong_command',{'command':[]}),('bad_time',{'finished':actual['started']})]:
 reject(name,fixture|changes)
for name,log in [('empty',''),('actual_invalid_proof',invalid),('duplicated',valid+valid),('contradictory',valid+'Quotient post-check rejects the solution: mismatch\n')]:reject(name,fixture,log)
changed=copy.deepcopy(fixture);changed['input']['sha256']='0'*64
reject('different_solution',changed)
result={'checked_at':audit.now(),'accepted':True,'scope':'Reader controls only; no verdict on the full retry.','tool_sha256':audit.sha(repo/'tools/audit_paranoid_result.py'),'control_script_sha256':audit.sha(Path(__file__)),'cases':cases}
audit.save(base/'paranoid-retry-result-controls.json',result)
print(json.dumps(result))
