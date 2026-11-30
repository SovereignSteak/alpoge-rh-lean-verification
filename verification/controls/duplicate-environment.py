import os,json
from pathlib import Path
repo=Path('/home/jake/codex/grh/alpoge-rh-lean-verification');tc=Path('/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1');source=Path('/tmp/grh-verify/lean');env=os.environ.copy();env['PATH']=str(tc/'bin')+':/tmp/grh-tools/local/bin:/usr/local/bin:/usr/bin:/bin';env['LD_LIBRARY_PATH']=str(tc/'lib/lean')+':/tmp/grh-tools/local/lib';env['LEAN_NUM_THREADS']='1';env['LEAN_ABORT_ON_PANIC']='1'
packages=[source/'.lake/packages'/p['name']/'.lake/build/lib/lean' for p in json.loads((source/'lake-manifest.json').read_text())['packages']]
env['LEAN_PATH']=':'.join(map(str,[Path('/tmp/grh-verify/duplicate-replay'),Path('/tmp/grh-verify/replay-controls'),Path('/home/jake/codex/grh/runs/parallel/full/lib'),Path('/tmp/grh-verify/lean4lean-67f63b0c/.lake/build/lib/lean')]+packages))
base=['/usr/bin/proccontrol','-m','aslr','-s','disable',str(tc/'bin/lean.real'),'-j1','--tstack=400000']
