from pathlib import Path
import concurrent.futures,datetime,gzip,hashlib,json,os,subprocess,time
repo=Path('/home/jake/codex/grh/alpoge-rh-lean-verification'); audit=Path('/tmp/grh-verify/cache-audit')
script=repo/'tools/CompareCacheDeclarations.lean'
env=os.environ.copy();env['PATH']='/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1/bin:/tmp/grh-tools/local/bin:/usr/local/bin:/usr/bin:/bin';env['LD_LIBRARY_PATH']='/tmp/grh-tools/local/lib:/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1/lib/lean';env['LEAN_ABORT_ON_PANIC']='1';env.pop('LEAN_PATH',None)
cmd=['/usr/bin/proccontrol','-m','aslr','-s','disable','/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1/bin/lean.real','-j1','--run',str(script)]
def run(name,left,right):
 started=time.monotonic();p=subprocess.run(cmd+[str(left),str(right)],cwd=repo,env=env,capture_output=True,text=True)
 log=audit/'declaration-logs'/f'{name}.log';log.parent.mkdir(exist_ok=True);log.write_text(p.stdout+p.stderr)
 answer=None
 try:answer=json.loads(p.stdout.splitlines()[-1])
 except (ValueError,IndexError):pass
 result={'module':name,'left':str(left),'right':str(right),'rc':p.returncode,'seconds':time.monotonic()-started,'result':answer,'log_sha256':hashlib.sha256(log.read_bytes()).hexdigest()}
 print(json.dumps(result),flush=True);return result
left=audit/'declaration-controls/left/Fixture.olean';right=audit/'declaration-controls/right/Fixture.olean'
controls=[run('control-identical',left,left),run('control-changed',left,right)]
assert controls[0]['rc']==0 and controls[0]['result']['accepted'] is True,controls[0]
assert controls[1]['rc']==1 and controls[1]['result']['accepted'] is False,controls[1]
assert any(d.get('value_equal') is False for d in controls[1]['result']['differences'])
rows=[json.loads(line) for line in gzip.decompress((repo/'verification/dependency-cache-manifest.jsonl.gz').read_bytes()).splitlines()]
rows=[r for r in rows if r['issues']]
def inspect(row):
 file=next(f for f in row['files'] if f['suffix']=='.olean')
 return run(row['module'],Path(file['local']),audit/'restored'/file['fresh'])
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(inspect,rows))
summary={'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'command_prefix':cmd,'comparison_source_sha256':hashlib.sha256(script.read_bytes()).hexdigest(),'controls':controls,'modules':results,'accepted':all(r['rc']==0 and r['result']['accepted'] is True for r in results),'scope':'All stored ConstantInfo fields and module imports across public/server/private parts; expression comparison uses Lean Expr.eqv. Opaque environment extension entries and compiler IR are not compared.'}
(repo/'verification/cache-declaration-comparison.json').write_text(json.dumps(summary,indent=2)+'\n')
raise SystemExit(0 if summary['accepted'] else 1)
