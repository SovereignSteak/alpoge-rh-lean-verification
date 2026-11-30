from pathlib import Path
from html.parser import HTMLParser
import argparse,ast,datetime,gzip,hashlib,importlib.util,json,subprocess,sys,tarfile,tempfile,zipfile
source_root=Path('/home/jake/codex/grh')
parser=argparse.ArgumentParser(description='Validate the transfer archive; --final additionally requires all final verification evidence.')
parser.add_argument('--final',action='store_true')
parser.add_argument('--archive',type=Path,default=Path.cwd()/'alpoge-rh-lean-verification-handoff.zip')
parser.add_argument('--output',type=Path)
args=parser.parse_args()
archive=args.archive.resolve()
if args.output is None:args.output=archive.with_suffix('.validation.json')
def sha(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):return json.loads(p.read_text())
def module_audit_complete(result,counts):
 assert result['module_checks_complete'] is True and result['files_rehashed'] is True
 assert result['missing_receipts']==0 and not result['errors']
 assert result['counts']==counts and result['supplemental_duplicate_replays']==42
def archived_inputs_match(frozen,repo,evidence):
 for path,digest in frozen.items():
  for prefix,target in [(str(source_root/'alpoge-rh-lean-verification')+'/',repo),(str(source_root/'runs/parallel/full')+'/',evidence)]:
   if path.startswith(prefix):assert sha(target/path[len(prefix):])==digest,path
def load_tool(path):
 spec=importlib.util.spec_from_file_location(path.stem,path)
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
def final_evidence(repo,evidence,progress):
 expected={'source_build':175187,'source_lean':175187,'source_lean4lean':175187,'dependency_lean':11185,'dependency_lean4lean':11185}
 assert progress['counts']==expected and progress['missing_receipts']==0
 status=read(evidence/'status.json')
 assert status['state'] in ('complete','incomplete') and not status.get('running')
 audit=read(evidence/'final-audit.json');module_audit_complete(audit,expected)
 assert audit['runner_updated']==status['updated']
 headline=evidence/'headline-audit';result=read(headline/'result.json')
 tool=load_tool(repo/'tools/run_headline_audit.py')
 assert result['state']=='finished' and result['accepted'] is True and result['input_hashes_unchanged'] is True
 assert result['targets']==list(tool.TARGETS)
 stages={r['stage']:r for r in read(headline/'stages.json')}
 assert set(stages)=={'preflight','compile-targets','bind-statements','direct-axioms'}
 for name,row in stages.items():
  assert row['rc'] in ((0,1) if name=='preflight' else (0,))
  assert sha(headline/row['log'])==row['log_sha256']
 preflight=json.loads((headline/stages['preflight']['log']).read_text())
 assert preflight['files_rehashed'] is True and not preflight['errors'] and preflight['counts']['source_build']==175187
 for name,original in [('AuditTargets.lean',repo/'verification/AuditTargets.lean'),('Check.lean',repo/'verification/Check.lean'),('AuditAxioms.lean',repo/'tools/AuditAxioms.lean')]:
  assert sha(headline/'src'/name)==sha(original)
 main_receipt=None
 with (evidence/'receipts.jsonl').open() as journal:
  for line in journal:
   row=json.loads(line)
   if row['stage']=='build' and row['module']=='Main':main_receipt=row
 assert main_receipt==read(headline/'identity.json')['main_build_receipt']
 printed=tool.printed_axioms((headline/stages['bind-statements']['log']).read_text())
 assert printed==result['printed_axioms']
 core=json.loads((repo/'verification/controls/axiom-closed-theorem.log').read_text().splitlines()[-1])['environment_axioms']
 trace=result['direct_trace']
 assert trace==tool.validate_direct_trace((headline/stages['direct-axioms']['log']).read_text(),printed,core)
 assert len(trace['environment_axioms'])==15
 comparator=repo/'verification/comparator-result';comparison=read(comparator/'result.json')
 comparator_tool=load_tool(repo/'tools/audit_comparator_result.py')
 assert comparison['state']=='finished' and comparison['accepted'] is True and comparison['frozen_inputs_unchanged'] is True
 assert comparison['targets']==comparator_tool.TARGETS
 assert sha(comparator/'comparator-full.log')==comparison['log_sha256']
 verdict=comparator_tool.terminal_verdict((comparator/'comparator-full.log').read_text())
 assert all(comparison[k]==v for k,v in verdict.items())
 assert {r['file']:(r['bytes'],r['sha256']) for r in comparison['exports_rehashed_after_exit']}==comparator_tool.EXPECTED_INPUTS
 archived_inputs_match(comparison['frozen_inputs'],repo,evidence)
 paranoid=read(repo/'verification/paranoid-full.json')
 assert paranoid['state']=='finished' and paranoid['rc']==0 and paranoid['input_metadata_unchanged'] is True and paranoid['checker_unchanged'] is True
 assert sha(repo/'verification/paranoid-full.log')==paranoid['log_sha256']
 runtime=read(repo/'verification/paranoid-runtime-final.json')
 assert runtime['accepted'] is True and runtime['observation_sha256']==sha(repo/'verification/paranoid-runtime-observation.json')
 assert runtime['terminal_receipt_sha256']==sha(repo/'verification/paranoid-full.json')
 assert datetime.datetime.fromisoformat(runtime['checked_at'])>=datetime.datetime.fromisoformat(paranoid['finished'])
 assert runtime['files']==read(repo/'verification/paranoid-runtime-observation.json')['files']
 assert runtime['solution_sha256']==comparator_tool.EXPECTED_INPUTS['solution.ndjson'][1]
 export=evidence/'source-export';export_result=read(export/'result.json');identity=read(export/'identity.json')
 assert identity['run_identity']==read(evidence/'identity.json')
 archived_inputs_match(identity['frozen_inputs'],repo,evidence)
 assert export_result['state']=='finished' and export_result['exporter_rc']==0 and export_result['inputs_unchanged'] is True
 export_tool=load_tool(repo/'tools/run_source_export.py')
 comparison=export_tool.comparison(export_result['local'],read(repo/'verification/export-reproduction/published-fingerprint.json'))
 assert comparison==export_result['comparison'] and comparison['declaration_payload_byte_identical'] is True
 assert read(repo/'verification/export-reproduction/published-fingerprint.json')['tool_sha256']==sha(repo/'tools/fingerprint_export.py')
 for name in ['preflight','postflight']:module_audit_complete(read(export/(name+'.json')),expected)
 return {'statement_and_axiom_audit':'accepted','comparator':'accepted','paranoid':'accepted','fresh_source_export_comparison':comparison}
expected=archive.with_suffix(archive.suffix+'.sha256').read_text().split()[0]
assert sha(archive)==expected
with tempfile.TemporaryDirectory(prefix='grh-handoff-validate-') as tmp:
 stage=Path(tmp)
 with zipfile.ZipFile(archive) as z:
  for name in z.namelist():
   p=Path(name); assert not p.is_absolute() and '..' not in p.parts
  z.extractall(stage)
 manifest=(stage/'SHA256SUMS').read_text().splitlines()
 for line in manifest:
  digest,name=line.split('  ',1);assert sha(stage/name)==digest,name
 repo=stage/'alpoge-rh-lean-verification'
 sys.path.insert(0,str(repo/'tools'))
 snapshot=read(stage/'SNAPSHOT.json')
 assert snapshot['source_archive_sha256']=='9631b4f020199e580ba86178cb56c6e9b09f690c2369a80dc4334aa93f49c7fc'
 assert sha(stage/'inputs/lean-original.tar.gz')==snapshot['source_archive_sha256']
 if args.final:
  assert snapshot['runner_status']['state'] in ('complete','incomplete') and not snapshot['runner_status'].get('running'), 'final archive cannot contain an active verification run'
 for path in repo.rglob('*.py'):ast.parse(path.read_text())
 html=stage/'website-update/apps/site/public/projects/alpoge-rh-lean-verification/index.html';HTMLParser().feed(html.read_text())
 result=json.loads((repo/'verification/con-leche-full.json').read_text());assert result['rc']==0 and result['state']=='finished'
 assert sha(repo/'verification/con-leche-full.log')==result['log_sha256']
 compare=json.loads((repo/'verification/cache-declaration-comparison.json').read_text());assert compare['accepted'] and len(compare['modules'])==10
 assert sum(x['result']['declaration_entries_checked'] for x in compare['modules'])==2955
 cache=json.loads((repo/'verification/dependency-cache.json').read_text());assert cache['matching_files']==26040 and cache['unchanged_local_files']==26070
 rows=[json.loads(line) for line in gzip.decompress((repo/'verification/dependency-cache-manifest.jsonl.gz').read_bytes()).splitlines()]
 mathlib=[r for r in rows if r['module']=='Mathlib' or r['module'].startswith('Mathlib.')]
 assert len(mathlib)==8312 and all(not r['issues'] for r in mathlib)
 core=repo/'verification/official-core-comparison'
 core_result=json.loads((core/'result.json').read_text())
 assert core_result['accepted'] is False and core_result['modules_matching']==2484
 assert core_result['mismatching_modules']==['Leanc'] and core_result['modules_compared']==2485
 assert sha(core/'receipts.jsonl')==core_result['receipts_sha256']
 core_rows=list(map(json.loads,(core/'receipts.jsonl').read_text().splitlines()))
 assert len({r['module'] for r in core_rows})==2485
 official_parts={r['file']:r['sha256'] for r in map(json.loads,gzip.decompress((core/'reference-manifest.jsonl.gz').read_bytes()).splitlines())}
 observed={}
 for row in core_rows:
  log=core/row['log'];assert sha(log)==row['log_sha256'] and json.loads(log.read_text())==row['result']
  for part in row['files']:
   if part['side']=='official':
    relative=Path(part['path']).relative_to('/tmp/grh-verify/official-lean433/reference').as_posix()
    assert relative not in observed;observed[relative]=part['sha256']
 assert observed==official_parts and len(observed)==7451
 assert sum(r['result']['declaration_entries_checked'] for r in core_rows)==537597
 diagnostic=json.loads((core/'leanc-configuration-diagnostic.json').read_text())
 assert diagnostic['rc']==0 and diagnostic['result']['accepted_diagnostic'] is True
 assert sha(repo/'verification/controls/CompareLeancConfiguration.lean')==diagnostic['source_sha256']
 assert sha(core/'leanc-configuration-diagnostic.log')==diagnostic['log_sha256']
 published=repo/'verification/published-artifacts'
 pub_result=json.loads((published/'result.json').read_text())
 pub_data=gzip.decompress((published/'comparison.jsonl.gz').read_bytes())
 assert hashlib.sha256(pub_data).hexdigest()==pub_result['comparison_uncompressed_sha256']
 pub_rows=list(map(json.loads,pub_data.splitlines()))
 assert len(pub_rows)==28873 and not any(r['byte_identical'] for r in pub_rows)
 export=repo/'verification/export-reproduction'
 export_build=json.loads((export/'build.json').read_text())
 export_controls=json.loads((export/'controls.json').read_text())
 assert export_build['rc']==0 and export_build['sources_unchanged']
 assert export_controls['passed'] and export_controls['exporter_sha256']==export_build['executable_sha256']
 assert export_controls['control_driver_sha256']==sha(repo/'verification/controls/export-reproduction-controls.py')
 assert export_controls['fingerprint_tool_sha256']==sha(repo/'tools/fingerprint_export.py')
 export_orchestration=json.loads((export/'orchestration-controls.json').read_text())
 assert export_orchestration['passed'] and export_orchestration['driver_sha256']==sha(repo/'tools/run_source_export.py')
 reference=json.loads((export/'published-fingerprint.json').read_text())
 assert reference['sha256']=='5ea74b912147c5c93cc2b6d70cc727cf908df2f62ac6a20480a3fa02f6be244e'
 assert reference['payload_sha256']=='276e9f4d2dc520e21905f993006d9721719a8861cac653eaebc3f1fb1d534a58'
 assert reference['payload_bytes']==61570595615 and reference['header_bytes']==173
 assert reference['tool_sha256']==sha(repo/'tools/fingerprint_export.py')
 assert sha(export/'upstream.tar.gz')==json.loads((export/'download.json').read_text())['archive_sha256']
 for row in export_controls['commands']:
  assert sha(export/'controls'/Path(row['log']).name)==row['log_sha256']
 for row in export_controls['variants']:
  assert sha(export/'controls'/row['label']/'fixture.ndjson')==row['fingerprint']['sha256']
 evidence=stage/'evidence'
 for preserved in evidence.glob('terminal-before-encard-retry-*'):
  preservation=read(preserved/'preservation.json')
  assert preservation['preservation_before_retry'] is True
  assert len(preservation['files'])==20
  for row in preservation['files']:
   relative=Path(row['archive']).relative_to(Path('runs/parallel')/preserved.name)
   assert not relative.is_absolute() and '..' not in relative.parts
   item=preserved/relative
   if 'compressed_sha256' in row:
    assert item.stat().st_size==row['compressed_bytes'] and sha(item)==row['compressed_sha256']
    digest=hashlib.sha256();total=0
    with gzip.open(item,'rb') as source:
     while chunk:=source.read(1024*1024):
      digest.update(chunk);total+=len(chunk)
    assert total==row['bytes'] and digest.hexdigest()==row['sha256']
   else:
    assert item.stat().st_size==row['bytes'] and sha(item)==row['sha256']
 for name in ['source-manifest.jsonl','dependency-manifest.jsonl','receipts.jsonl']:
  (evidence/name).write_bytes(gzip.decompress((evidence/(name+'.gz')).read_bytes()))
 with tarfile.open(evidence/'completed-module-logs.tar.gz') as tf:tf.extractall(evidence,filter='data')
 audit=subprocess.run([sys.executable,str(repo/'tools/audit_run.py'),str(evidence)],capture_output=True,text=True)
 assert audit.returncode==1,audit.stderr
 progress=json.loads(audit.stdout);assert not progress['errors'],progress
 assert progress['supplemental_duplicate_replays']==42
 assert progress['counts']['dependency_lean']==11185
 assert progress['counts']['dependency_lean4lean']==11185
 duplicate=json.loads((repo/'verification/duplicate-replay-result.json').read_text())
 assert duplicate['state']=='passed' and duplicate['modules']==42 and duplicate['duplicate_proof_bodies']==72
 assert sha(repo/'verification/duplicate-replay/receipts.jsonl')==duplicate['receipts_sha256']
 assert sha(repo/'verification/duplicate-replay/identity.json')==duplicate['identity_sha256']
 assert sha(evidence/'duplicate-replay/receipts.jsonl')==duplicate['receipts_sha256']
 assert sha(repo/'tools/CheckDuplicateTheorems.lean')==duplicate['driver_sha256']
 assert json.loads((repo/'verification/duplicate-replay-controls.json').read_text())['driver_sha256']==duplicate['driver_sha256']
 assert json.loads((repo/'verification/duplicate-replay-native-controls.json').read_text())['executable_sha256']==duplicate['checker_sha256']
 for name in ['duplicate-replay-controls.json','duplicate-replay-native-controls.json','duplicate-replay-audit-controls.json']:
  assert json.loads((repo/'verification'/name).read_text())['passed'] is True
 # Compiled outputs are excluded: this portable audit validates receipts/logs,
 # while the separately recorded final audit must have rehashed live files.
 assert progress['module_checks_complete'] is False
 if not args.final:assert progress['missing_receipts']>0
 assert snapshot['compiled_outputs_included'] is False
 assert not list(stage.rglob('*.olean')), 'compiled Lean outputs unexpectedly included'
 headline_controls=json.loads((repo/'verification/headline-audit-controls.json').read_text())
 assert headline_controls['passed'] and headline_controls['driver_sha256']==sha(repo/'tools/run_headline_audit.py')
 headline=json.loads((evidence/'headline-audit/identity.json').read_text())
 assert headline['run_identity']==json.loads((evidence/'identity.json').read_text())
 prefix='/home/jake/codex/grh/alpoge-rh-lean-verification/'
 upgrade=read(repo/'verification/resource-deferrals/encard-fibre/auditor-upgrade.json')
 assert upgrade['run_identity_sha256']==sha(evidence/'identity.json')
 assert upgrade['retry_aware_controls_sha256']==sha(repo/'verification/duplicate-replay-audit-controls.json')
 assert read(repo/'verification/duplicate-replay-audit-controls.json')['audit_sha256']==sha(repo/'tools/audit_duplicate_replays.py')
 for name,hashes in upgrade['frozen_headline_auditors'].items():
  assert name in ('audit_run.py','audit_duplicate_replays.py')
  assert sha(repo/'verification/headline-audit-result/frozen-runtime'/name)==hashes['headline_frozen_sha256']
  assert sha(repo/'tools'/name)==hashes['retry_aware_sha256']
 for module,digest in upgrade['preserved_original_duplicate_logs'].items():
  assert sha(evidence/'duplicate-replay/original-logs'/(module+'.log'))==digest
 for path,digest in headline['frozen_inputs'].items():
  if path.startswith(prefix):
   relative=Path(path[len(prefix):])
   if relative in (Path('tools/audit_run.py'),Path('tools/audit_duplicate_replays.py')):
    assert sha(repo/'verification/headline-audit-result/frozen-runtime'/relative.name)==digest,path
   else: assert sha(repo/relative)==digest,path
 if not args.final:assert json.loads((evidence/'headline-audit/status.json').read_text())['state']=='waiting'
 assert json.loads((evidence/'headline-audit-v1/SUPERSEDED.json').read_text())['accepted'] is False
 assert json.loads((evidence/'identity.json').read_text())['runner']==sha(repo/'tools/verify_parallel.py')
 dispatch=json.loads((repo/'verification/performance/dispatch-controls.json').read_text())
 assert dispatch['passed'] and dispatch['candidate_sha256']==sha(repo/'tools/verify_parallel.py')
 rehash=json.loads((evidence/'progress-audit-rehashed-dispatch.json').read_text())
 assert rehash['files_rehashed'] and not rehash['errors'] and rehash['supplemental_duplicate_replays']==42
 final_results=final_evidence(repo,evidence,progress) if args.final else None
 result={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'archive_sha256':expected,'bytes':archive.stat().st_size,'manifest_files_verified':len(manifest),'snapshot_created_at':snapshot['created_at'],'receipt_count':snapshot['receipt_count_at_snapshot'],'syntax_and_html_checks':'passed','con_leche_pass_evidence':'consistent','dependency_cache_evidence':'consistent','snapshot_receipt_audit':progress,'final_verification_evidence':final_results,'scope':'Validated final transfer evidence; this archive audit does not rerun Lean or include compiled outputs.' if args.final else 'Validated transfer snapshot. Full source/kernel verification is still incomplete.'}
 args.output.write_text(json.dumps(result,indent=2)+'\n')
 print(json.dumps({k:v for k,v in result.items() if k!='snapshot_receipt_audit'},indent=2))
 print(json.dumps({'snapshot_counts':progress['counts'],'errors':progress['errors']}))
