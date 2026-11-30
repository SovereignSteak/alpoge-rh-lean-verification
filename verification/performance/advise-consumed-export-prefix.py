#!/usr/bin/env python3
"""One cache-advice observation on an already-consumed proof-file prefix.

Uses a separate read-only descriptor. Does not attach to, signal, restart, or
change a verifier. A successful advisory call is not a proof verdict or evidence
of any particular amount of memory recovery. Post-exit full input hashing remains
required by the existing result observer.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

repo = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(repo / 'tools'))
import guard_source_memory as guard_tool
from audit_comparator_result import EXPECTED_INPUTS, now, process_identity, save, sha

base = repo / 'verification'
out = base / 'performance/export-cache-advice.json'
if out.exists():
    raise ValueError('this one-time observation already has evidence')
control_path = base / 'performance/export-cache-advice-control.json'
control = json.loads(control_path.read_text())
assert control['accepted'] and control['file_bytes_and_metadata_unchanged']
assert control['control_script_sha256'] == sha(base / 'controls/test-export-cache-advice.py')
receipt = json.loads((base / 'paranoid-full.json').read_text())
observation = json.loads((base / 'paranoid-runtime-observation.json').read_text())
assert receipt['state'] == 'running' and receipt['attempt'] == 2 and receipt['pid'] == observation['pid'] == 12259
original = observation['process_identity']
assert process_identity(12259) == original
path = Path('/tmp/grh-verify/solution.ndjson')
assert receipt['command'] == [observation['files'][0]['path'], '--from-export', str(path)]
assert (receipt['input']['bytes'], receipt['input']['sha256']) == EXPECTED_INPUTS[path.name]


def file_identity():
    stat = path.stat()
    return {'dev': stat.st_dev, 'inode': stat.st_ino, 'bytes': stat.st_size, 'mtime_ns': stat.st_mtime_ns}


def reader_offset():
    listing = subprocess.check_output(['procstat', '-f', '12259'], text=True)
    rows = [line.split() for line in listing.splitlines() if line.split()[-1:] == [str(path)]]
    if len(rows) != 1:
        raise ValueError('expected exactly one live proof input descriptor')
    row = rows[0]
    if row[0] != '12259' or not row[2].isdigit() or row[5] != 'r-------':
        raise ValueError('proof input descriptor is not the expected read-only file')
    return int(row[7]), listing


def memory():
    counters = subprocess.check_output(['sysctl', '-n', 'kstat.zfs.misc.arcstats.size',
        'kstat.zfs.misc.arcstats.data_size', 'kstat.zfs.misc.arcstats.metadata_size'], text=True).split()
    return guard_tool.memory() | dict(zip(['arc_bytes', 'arc_data_bytes', 'arc_metadata_bytes'], map(int, counters)))


before = file_identity()
assert (before['bytes'], before['mtime_ns']) == (receipt['input']['bytes'], receipt['input']['mtime_ns'])
offset, listing = reader_offset()
length = 32 * 1024**3
assert offset >= length + 1024**3 and offset <= before['bytes']
sources = ['/usr/src/sys/kern/vfs_syscalls.c',
           '/usr/src/sys/contrib/openzfs/module/os/freebsd/zfs/zfs_vnops_os.c',
           '/usr/src/sys/contrib/openzfs/module/zfs/dmu.c',
           '/usr/src/sys/contrib/openzfs/module/zfs/dbuf.c']
record = {'started': now(), 'state': 'prepared', 'scope': __doc__,
          'script_sha256': sha(Path(__file__)), 'control_sha256': sha(control_path),
          'advice': 'POSIX_FADV_DONTNEED', 'advised_offset': 0, 'advised_bytes': length,
          'reader_pid': 12259, 'reader_identity': original, 'reader_offset_before': offset,
          'reader_descriptors_before': listing, 'input_before': before,
          'last_full_input_hash': receipt['input'], 'memory_before': memory(),
          'inspected_local_filesystem_sources': {source: sha(source) for source in sources},
          'manual': control['manual'], 'post_exit_full_rehash_still_required': True}
save(out, record)
fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
try:
    opened = os.fstat(fd)
    assert (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) == (
        before['dev'], before['inode'], before['bytes'], before['mtime_ns'])
    assert process_identity(12259) == original
    started = time.monotonic()
    os.posix_fadvise(fd, 0, length, os.POSIX_FADV_DONTNEED)
    record.update(state='observing', advice_returned_success=True, advice_seconds=time.monotonic()-started,
                  caller_fd_read_only=True, caller_fd_offset_unchanged=os.lseek(fd, 0, os.SEEK_CUR) == 0,
                  input_metadata_unchanged=file_identity() == before, memory_immediately_after=memory())
    assert record['caller_fd_offset_unchanged'] and record['input_metadata_unchanged']
    save(out, record)
finally:
    os.close(fd)
record['samples'] = []
for index in range(7):
    live = process_identity(12259) == original
    current_offset, current_listing = reader_offset() if live else (None, None)
    sample = {'time': now(), 'memory': memory(), 'original_reader_live': live, 'reader_offset': current_offset}
    record['samples'].append(sample)
    save(out, record)
    if index in (0, 6):
        print(json.dumps(sample), flush=True)
    if not live:
        break
    assert current_offset >= offset
    if index < 6:
        time.sleep(5)
record.update(state='finished', finished=now(), input_after=file_identity(),
              input_contents_rehashed_after_advice=False,
              interpretation='Advisory cache operation completed. Concurrent work prevents attributing all memory changes to it; full proof and post-exit integrity verdicts remain pending.')
assert record['input_after'] == before
save(out, record)
print(json.dumps({key: value for key, value in record.items() if key not in ('reader_descriptors_before', 'samples')}), flush=True)
