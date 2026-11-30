#!/usr/bin/env python3
"""Compare receipt-backed fresh builds with Sutherland's published file hashes.

Different build paths can change serialized linter messages. A path's presence
does not establish that it is the only difference, and this is not kernel replay.
"""
import argparse
import datetime
import gzip
import hashlib
import json
from pathlib import Path

MANIFEST_SHA256 = '375cbee2fc3fc0f5088ef2e6dc9a5ac5530924310dc62422ec65aac9dc4c1d25'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('run_dir', type=Path)
    ap.add_argument('--published-manifest', type=Path, required=True)
    ap.add_argument('--output-dir', type=Path, required=True)
    args = ap.parse_args()
    run, out = args.run_dir.resolve(), args.output_dir.resolve()
    if out.exists():
        raise ValueError('use a new output directory; preserve prior comparisons')
    manifest = args.published_manifest.read_bytes()
    if digest(manifest) != MANIFEST_SHA256:
        raise ValueError('published manifest hash differs from the verification record')
    published = {}
    for line in manifest.decode().splitlines():
        expected, name = line.split(maxsplit=1)
        path = Path(name)
        if len(expected) != 64 or path.is_absolute() or '..' in path.parts or path.suffix != '.olean':
            raise ValueError('unexpected published manifest entry')
        module = '.'.join(path.with_suffix('').parts)
        if module in published:
            raise ValueError(f'duplicate published module: {module}')
        published[module] = expected
    identity = json.loads((run/'identity.json').read_text())
    source_data = (run/'source-manifest.jsonl').read_bytes()
    if digest(source_data) != identity['source_manifest']:
        raise ValueError('source manifest differs from the run identity')
    sources = {row['module'] for row in map(json.loads, source_data.splitlines())}
    if sources != set(published) or len(sources) != 175187:
        raise ValueError('published and submitted module inventories differ')
    data = (run/'receipts.jsonl').read_bytes()
    data = data[:data.rfind(b'\n')+1]
    builds = {}
    for line in data.splitlines():
        row = json.loads(line)
        if row['stage'] == 'build':
            builds[row['module']] = row
    builds = {m:r for m,r in builds.items() if r['rc']==0}
    config = json.loads((run/'config.json').read_text())
    local_prefix = str(Path(config['source'])/'src').encode()
    published_prefix = b'/home/ubuntu/grh/src/lean/src'
    rows = []
    for module, receipt in sorted(builds.items()):
        if module not in sources:
            raise ValueError(f'build receipt for an unknown module: {module}')
        path = run/'lib'/(module.replace('.','/')+'.olean')
        before = path.stat()
        artifact = path.read_bytes()
        after = path.stat()
        actual = digest(artifact)
        if (before.st_ino,before.st_size,before.st_mtime_ns) != (after.st_ino,after.st_size,after.st_mtime_ns):
            raise ValueError(f'artifact changed during comparison: {module}')
        if actual != receipt['artifact_sha256']:
            raise ValueError(f'artifact no longer matches its successful receipt: {module}')
        rows.append({'module':module,'local_sha256':actual,'published_sha256':published[module],
                     'byte_identical':actual==published[module],'bytes':len(artifact),
                     'local_source_path_present':local_prefix in artifact,
                     'published_source_path_present':published_prefix in artifact})
    identical = [r for r in rows if r['byte_identical']]
    different = [r for r in rows if not r['byte_identical']]
    unexplained = [r for r in different if not r['local_source_path_present']]
    out.mkdir(parents=True)
    (out/'published-manifest.sha256.gz').write_bytes(gzip.compress(manifest,mtime=0))
    details = ''.join(json.dumps(r)+'\n' for r in rows).encode()
    (out/'comparison.jsonl.gz').write_bytes(gzip.compress(details,mtime=0))
    report = {'observed_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'run_identity':identity,'published_manifest_sha256':MANIFEST_SHA256,
              'published_record':'https://math.mit.edu/~drew/grh/',
              'published_record_updated':'2026-11-21 12:55 UTC',
              'receipt_snapshot_bytes':len(data),'receipt_snapshot_sha256':digest(data),
              'submitted_modules':len(sources),'successful_fresh_builds_compared':len(rows),
              'not_yet_compared':len(sources)-len(rows),'byte_identical':len(identical),
              'nonidentical_with_local_source_path':len(different)-len(unexplained),
              'nonidentical_without_local_source_path':len(unexplained),
              'first_nonidentical_without_local_source_path':[r['module'] for r in unexplained[:20]],
              'all_compared_artifacts_match_build_receipts':True,
              'comparison_uncompressed_sha256':digest(details),
              'scope':'Partial byte comparison of completed fresh source builds, not kernel acceptance. '
                      'A local path in a differing file is not proof that path metadata is its only difference.'}
    (out/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()
