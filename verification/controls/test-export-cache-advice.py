#!/usr/bin/env python3
"""Test cache advice on a temporary file, without touching any proof input."""
import datetime
import hashlib
import json
import mmap
import os
from pathlib import Path
import random
import tempfile

repo = Path(__file__).resolve().parents[2]
out = repo / 'verification/performance/export-cache-advice-control.json'
if out.exists():
    raise ValueError('preserve previous control evidence')
if not hasattr(os, 'posix_fadvise'):
    raise RuntimeError('Python has no posix_fadvise binding on this host')


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def identity(path):
    stat = path.stat()
    return {'dev': stat.st_dev, 'inode': stat.st_ino, 'bytes': stat.st_size,
            'mtime_ns': stat.st_mtime_ns}


with tempfile.TemporaryDirectory(prefix='grh-cache-advice-control-', dir='/tmp/grh-verify') as temporary:
    path = Path(temporary) / 'fixture.bin'
    generator = random.Random(20261122)
    with path.open('wb') as stream:
        for _ in range(64):
            stream.write(generator.randbytes(1024 * 1024))
        stream.flush()
        os.fsync(stream.fileno())
    before, digest = identity(path), sha(path)
    with path.open('rb', buffering=0) as first, path.open('rb', buffering=0) as second:
        os.lseek(first.fileno(), 1234, os.SEEK_SET)
        os.lseek(second.fileno(), 5678, os.SEEK_SET)
        with mmap.mmap(second.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
            assert hashlib.sha256(mapped).hexdigest() == digest
            os.posix_fadvise(first.fileno(), 0, 32 * 1024**2, os.POSIX_FADV_DONTNEED)
            assert os.lseek(first.fileno(), 0, os.SEEK_CUR) == 1234
            assert os.lseek(second.fileno(), 0, os.SEEK_CUR) == 5678
            assert hashlib.sha256(mapped).hexdigest() == digest
            assert identity(path) == before and sha(path) == digest
    result = {'checked_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'accepted': True, 'scope': 'Temporary-file cache-advice control only; no proof input touched, no memory-recovery guarantee.',
              'fixture_bytes': before['bytes'], 'fixture_sha256': digest,
              'advice': 'POSIX_FADV_DONTNEED', 'advised_offset': 0, 'advised_bytes': 32 * 1024**2,
              'both_descriptors_read_only': True, 'both_descriptor_offsets_unchanged': True,
              'mapped_bytes_unchanged': True, 'file_bytes_and_metadata_unchanged': True,
              'control_script_sha256': sha(Path(__file__)),
              'manual': 'https://man.freebsd.org/cgi/man.cgi?query=posix_fadvise&sektion=2&format=html'}
out.write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
