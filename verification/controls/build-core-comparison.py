"""Build the unchanged declaration comparator as an isolated native executable."""
from pathlib import Path
import datetime, hashlib, json, os, shlex, subprocess

repo = Path('/home/jake/codex/grh/alpoge-rh-lean-verification')
tc = Path('/tmp/grh-lean-source/lean4-4.33.1/build/release/stage1')
work = Path('/tmp/grh-verify/official-lean433/comparison-build')
work.mkdir(exist_ok=False)
src = repo/'tools/CompareCacheDeclarations.lean'
c, obj, binary = (work/name for name in ('CompareCacheDeclarations.c', 'compare.o', 'compare'))
env = os.environ.copy()
env.update(PATH=f'{tc}/bin:/tmp/grh-tools/local/bin:/usr/local/bin:/usr/bin:/bin',
           LD_LIBRARY_PATH=f'{tc}/lib/lean:/tmp/grh-tools/local/lib',
           LEAN_NUM_THREADS='1', LEAN_ABORT_ON_PANIC='1')
env.pop('LEAN_PATH', None)
base = ['/usr/bin/proccontrol', '-m', 'aslr', '-s', 'disable', str(tc/'bin/lean.real'), '-j1']
# Reuse the already validated platform linker flags, without any checker objects.
old = Path('/tmp/grh-verify/duplicate-replay/check-duplicates.rsp')
args = [str(obj)] + [a for a in shlex.split(old.read_text()) if not a.endswith(('.o', '.o.export'))]
rsp = work/'link.rsp'
rsp.write_text('\n'.join('"'+a+'"' for a in args)+'\n')
commands = [base+['-c', str(c), str(src)],
            ['cc', '-c', '-O3', '-DNDEBUG', '-DLEAN_EXPORTING', '-fPIC', '-ffp-contract=off',
             '-fdata-sections', '-ffunction-sections', '-I', str(tc/'include'), '-o', str(obj), str(c)],
            ['cc', '-o', str(binary), '@'+str(rsp)]]
def sha(p):
    with Path(p).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()
frozen = {str(p):sha(p) for p in [src, Path(__file__), tc/'bin/lean.real', old]}
for cmd in commands:
    print(json.dumps(cmd), flush=True)
    subprocess.run(cmd, env=env, check=True)
assert all(sha(p)==h for p,h in frozen.items())
result = {'built_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),
          'commands':commands, 'frozen_inputs':frozen, 'link_arguments':args,
          'executable':str(binary), 'executable_sha256':sha(binary),
          'scope':'Unchanged CompareCacheDeclarations source; no lean4lean/checker objects linked.'}
(repo/'verification/official-core-comparison-build.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result), flush=True)
