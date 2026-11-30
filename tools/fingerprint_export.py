#!/usr/bin/env python3
"""Fingerprint an NDJSON export without changing any bytes.

The first metadata line and remaining payload have separate hashes, so a compiler
Git-stamp difference cannot be mistaken for either a full byte match or a change
to exported declarations. This does not check the proof or validate later JSON.
"""
import argparse
import datetime
import hashlib
import json
from pathlib import Path


def fingerprint(path):
    path = Path(path)
    before = path.stat()
    whole, payload = hashlib.sha256(), hashlib.sha256()
    size = 0
    with path.open('rb') as stream:
        header = stream.readline(1024*1024+1)
        if not header.endswith(b'\n') or len(header)>1024*1024:
            raise ValueError('missing or oversized metadata line')
        metadata = json.loads(header)
        if set(metadata) != {'meta'}:
            raise ValueError('first line is not export metadata')
        whole.update(header)
        size += len(header)
        while chunk := stream.read(8*1024*1024):
            size += len(chunk)
            whole.update(chunk)
            payload.update(chunk)
    after = path.stat()
    if (before.st_ino,before.st_size,before.st_mtime_ns) != (after.st_ino,after.st_size,after.st_mtime_ns):
        raise ValueError('export changed during fingerprinting')
    if size != before.st_size:
        raise ValueError('incomplete export read')
    return {'file':str(path.resolve()), 'bytes':size, 'sha256':whole.hexdigest(),
            'header_bytes':len(header), 'header_utf8':header.decode('utf-8'), 'metadata':metadata,
            'payload_bytes':size-len(header), 'payload_sha256':payload.hexdigest(),
            'mtime_ns':after.st_mtime_ns, 'inode':after.st_ino}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('export', type=Path)
    ap.add_argument('--expected-sha256')
    ap.add_argument('--output', type=Path, required=True)
    args = ap.parse_args()
    if args.output.exists():
        raise ValueError('preserve prior fingerprints; use a new output path')
    result = fingerprint(args.export)
    if args.expected_sha256 and result['sha256'] != args.expected_sha256:
        raise ValueError('full export differs from expected hash')
    result.update(observed_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  tool_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  scope='Full raw-file and payload hashes; no bytes modified, no proof checked.')
    args.output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))


if __name__ == '__main__':
    main()
