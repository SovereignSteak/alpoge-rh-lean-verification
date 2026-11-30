import sys,subprocess,json,hashlib,shlex,datetime
sys.path.insert(0,'/tmp/grh-verify/duplicate-replay');from environment import *
work=Path('/tmp/grh-verify/duplicate-replay');old=Path('/tmp/grh-verify/lean4lean-67f63b0c/.lake/build');src=repo/'tools/CheckDuplicateTheorems.lean';c=work/'CheckDuplicateTheorems.c';obj=work/'CheckDuplicateTheorems.o';binary=work/'check-duplicates';rsp=work/'check-duplicates.rsp'
args=shlex.split((old/'bin/check-exact.rsp').read_text());assert args[0]==str(old/'ir/CheckExact.c.o.export');args[0]=str(obj);rsp.write_text('\n'.join('"'+x+'"' for x in args)+'\n')
commands=[base+['-c',str(c),str(src)],['cc','-c','-o',str(obj),str(c),'-I',str(tc/'include'),'-fstack-clash-protection','-ffp-contract=off','-fdata-sections','-ffunction-sections','-fPIC','-fvisibility=hidden','-Wno-unused-command-line-argument','-O3','-DNDEBUG','-DLEAN_EXPORTING'],['cc','-o',str(binary),'@'+str(rsp)]]
def sha(p):
 with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
inputs=[{'path':a,'sha256':sha(a)} for a in args[1:] if Path(a).is_file()]
for cmd in commands:
 print(json.dumps(cmd),flush=True);subprocess.run(cmd,env=env,check=True)
receipt={'time':datetime.datetime.now(datetime.timezone.utc).isoformat(),'commands':commands,'driver_sha256':sha(src),'executable':str(binary),'executable_sha256':sha(binary),'linked_existing_inputs':inputs,'original_checker_sha256':sha(old/'bin/check-exact'),'toolchain':str(tc),'note':'Only the new driver object is compiled. Existing lean4lean checking-engine and dependency objects are linked unchanged.'}
(repo/'verification/duplicate-replay-build.json').write_text(json.dumps(receipt,indent=2)+'\n')
print(json.dumps(receipt),flush=True)
