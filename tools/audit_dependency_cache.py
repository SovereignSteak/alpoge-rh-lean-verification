#!/usr/bin/env python3
"""Compare a separately restored official cache against frozen run dependencies.

The expected module/cache-name list must come from the pinned Mathlib source's
Cache.Hashing.getHashMemo, not from the installed artifacts' trace files.
This program only reads dependency files and writes the requested audit output.
"""
import argparse
import collections
import concurrent.futures
import datetime
import gzip
import hashlib
import json
from pathlib import Path


def sha(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ('expected', 'source', 'run-dir', 'downloads', 'restored', 'output'):
        ap.add_argument('--' + name, type=Path, required=True)
    ap.add_argument('--jobs', type=int, default=4)
    args = ap.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    expected = json.loads(args.expected.read_text())
    if len({row['module'] for row in expected}) != len(expected):
        raise ValueError('duplicate expected module')
    baseline = {r['module']: r for r in map(json.loads,
                (args.run_dir / 'dependency-manifest.jsonl').read_text().splitlines())}
    runtime = {r['path']: r for r in json.loads(
        (args.run_dir / 'runtime-inputs.json').read_text())['files']}
    restored = {}
    for path in args.restored.rglob('*.olean'):
        relative = path.relative_to(args.restored).as_posix()
        marker = '.lake/build/lib/lean/'
        if marker not in relative:
            raise ValueError('unexpected restored artifact: ' + relative)
        module = relative.rsplit(marker, 1)[1][:-len('.olean')].replace('/', '.')
        if module in restored:
            raise ValueError('duplicate restored module: ' + module)
        restored[module] = path

    def inspect(row):
        module = row['module']
        original_archive = Path(row['cache_file'])
        archive = args.downloads / original_archive.name
        result = {'module': module, 'cache_name': archive.name,
                  'url': 'https://cache.mathlib.org/mathlib4/f/' + archive.name,
                  'files': [], 'issues': []}
        if not archive.is_file():
            result['issues'].append('missing fresh archive')
        else:
            result['archive_sha256'] = sha(archive)
            result['archive_bytes'] = archive.stat().st_size
            result['original_cache_sha256'] = sha(original_archive) if original_archive.is_file() else None
            result['original_cache_matches'] = result['original_cache_sha256'] == result['archive_sha256']
        local = (args.source / row['artifact']).resolve()
        fresh = restored.get(module)
        if fresh is None:
            result['issues'].append('missing restored artifact')
            return result
        for suffix in ('', '.server', '.private'):
            local_file = Path(str(local) + suffix)
            fresh_file = Path(str(fresh) + suffix)
            record = {'suffix': '.olean' + suffix, 'local': str(local_file),
                      'fresh': str(fresh_file.relative_to(args.restored)),
                      'local_exists': local_file.is_file(), 'fresh_exists': fresh_file.is_file()}
            if not record['local_exists'] and not record['fresh_exists'] and suffix:
                continue
            for kind, file in (('local', local_file), ('fresh', fresh_file)):
                if file.is_file():
                    record[kind + '_sha256'] = sha(file)
                    record[kind + '_bytes'] = file.stat().st_size
            initial = baseline.get(module) if not suffix else runtime.get(str(local_file))
            record['baseline_sha256'] = initial.get('sha256') if initial else None
            record['unchanged_since_inventory'] = (record['baseline_sha256'] is not None and
                record['baseline_sha256'] == record.get('local_sha256'))
            record['matches_official_cache'] = (record['local_exists'] and record['fresh_exists'] and
                record.get('local_sha256') == record.get('fresh_sha256'))
            if not record['unchanged_since_inventory']:
                result['issues'].append(record['suffix'] + ' baseline mismatch or absent')
            if not record['matches_official_cache']:
                result['issues'].append(record['suffix'] + ' differs from official cache')
            result['files'].append(record)
        return result

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(inspect, sorted(expected, key=lambda r: r['module'])))
    data = ''.join(json.dumps(r, sort_keys=True) + '\n' for r in results).encode()
    detail = args.output / 'dependency-cache-manifest.jsonl.gz'
    detail.write_bytes(gzip.compress(data, mtime=0))
    files = [f for r in results for f in r['files']]
    counts = collections.Counter(issue for r in results for issue in r['issues'])
    summary = {
        'checked_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'expected_modules': len(expected), 'restored_modules': len(restored),
        'extra_restored_modules': sorted(set(restored) - {r['module'] for r in expected}),
        'compared_files': len(files),
        'matching_files': sum(f['matches_official_cache'] for f in files),
        'unchanged_local_files': sum(f['unchanged_since_inventory'] for f in files),
        'matching_original_archives': sum(r.get('original_cache_matches', False) for r in results),
        'modules_without_issues': sum(not r['issues'] for r in results),
        'issue_counts': dict(counts),
        'modules_with_issues': [r['module'] for r in results if r['issues']],
        'all_expected_artifacts_match': not counts and len(files) >= len(expected),
        'expected_inventory_sha256': sha(args.expected),
        'dependency_manifest_sha256': sha(args.run_dir / 'dependency-manifest.jsonl'),
        'runtime_inventory_sha256': sha(args.run_dir / 'runtime-inputs.json'),
        'detail_sha256': sha(detail), 'audit_script_sha256': sha(Path(__file__)),
        'scope': 'Artifact provenance comparison with freshly downloaded official cache; '
                 'not a new source build or a kernel replay of these dependencies.'}
    (args.output / 'dependency-cache.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps({k: v for k, v in summary.items() if k != 'modules_with_issues'}, indent=2))
    return 0 if summary['all_expected_artifacts_match'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
