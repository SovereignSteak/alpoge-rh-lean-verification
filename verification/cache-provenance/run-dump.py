from pathlib import Path
import json,os,subprocess
root=Path('/tmp/grh-verify/lean');manifest=json.loads((root/'lake-manifest.json').read_text());pkgs=[root/'.lake/packages'/p['name'] for p in manifest['packages']]
env=os.environ.copy();env['PATH']='/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1/bin:/tmp/grh-tools/local/bin:/usr/local/bin:/usr/bin:/bin';env['LD_LIBRARY_PATH']='/tmp/grh-tools/local/lib:/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1/lib/lean';env['LEAN_ABORT_ON_PANIC']='1'
env['LEAN_PATH']=':'.join(str(p/'.lake/build/lib/lean') for p in pkgs);env['LEAN_SRC_PATH']=':'.join(map(str,[root/'src']+pkgs+[Path('/tmp/grh-lean-source/lean4-4.33.1/src')]))
cmd=['/usr/bin/proccontrol','-m','aslr','-s','disable','/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1/bin/lean.real','-j1','--root=/tmp/grh-verify','--run','/tmp/grh-verify/cache-audit/DumpCache.lean']
r=subprocess.run(cmd,cwd=root,env=env);raise SystemExit(r.returncode)
