#!/usr/local/bin/python3.12
"""Audit the completed ARC experiment as scheduling evidence only."""
import datetime
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/jake/codex/grh')
REPORT = ROOT / 'alpoge-rh-lean-verification'
TRIAL = REPORT / 'verification/performance/arc-free-target-trial'


def read(path):
    return json.loads(path.read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


identity = read(TRIAL / 'identity.json')
baseline = read(TRIAL / 'baseline.json')
result = read(TRIAL / 'result.json')
controls_path = REPORT / 'verification/performance/arc-free-target-trial-controls.json'
controls = read(controls_path)
observations_raw = (TRIAL / 'observations.jsonl').read_bytes()
events_raw = (TRIAL / 'events.jsonl').read_bytes()
assert observations_raw.endswith(b'\n') and events_raw.endswith(b'\n')
samples = [json.loads(line) for line in observations_raw.splitlines()]
events = [json.loads(line) for line in events_raw.splitlines()]
assert [e['event'] for e in events] == ['before_change', 'applied', 'restoration']
assert events[0]['old'] == identity['old'] == 2446584
assert events[0]['target'] == identity['trial_target'] == 29360128
assert events[1]['target'] == identity['trial_target']
assert events[-1]['restored'] and events[-1]['observed'] == identity['old']
assert events[-1]['old'] == identity['old']
start = datetime.datetime.fromisoformat(events[1]['time'])
end = datetime.datetime.fromisoformat(events[-1]['time'])
assert 300 <= (end - start).total_seconds() < 360
assert result['error'] is None and result['restoration_verified']
assert result['helper_pins_unchanged'] and result['policy_unchanged']
assert result['original_identities_matched']
assert len(samples) == result['samples'] and len(samples) >= 60
assert controls['accepted'] and len(controls['cases']) == 7
script = REPORT / 'verification/controls/trial-arc-free-target.py'
assert sha(script) == identity['script_sha256'] == controls['trial_script_sha256']
assert sha(REPORT / 'verification/controls/test-arc-free-target-trial.py') == controls['controls_sha256']
assert sha(ROOT / 'runs/parallel/memory-guard-policy.json') == identity['policy_sha256']
assert all(sha(Path(p)) == h for p, h in identity['helper_pins'].items())
previous = start
for sample in samples:
    timestamp = datetime.datetime.fromisoformat(sample['time'])
    assert previous <= timestamp <= end
    previous = timestamp
    assert sample['identities_match'] and sample['identities'] == identity['expected_processes']
    assert sample['policy_unchanged'] and sample['source_state'] == 'running'
    assert sample['guard_state'] == 'guarding'
    assert sample['arc'][identity['key']] == identity['trial_target']
    assert sample['memory']['free_gib'] >= 90
    for key, value in sample['counts'].items():
        if 'fail' in key or 'blocked' in key:
            assert value == baseline['counts'].get(key, 0)
delta = {k: v - baseline['counts'].get(k, 0) for k, v in samples[-1]['counts'].items()}
assert delta == result['count_deltas'] and delta['build_pass'] > 0
assert min(s['memory']['free_gib'] for s in samples) == result['minimum_sampled_free_gib']
assert min(s['arc']['kstat.zfs.misc.arcstats.size'] / 2**30 for s in samples) == result['minimum_sampled_arc_gib']
assert max(len(s['workers']) for s in samples) == result['maximum_sampled_workers']
actual = int(subprocess.check_output(['/sbin/sysctl', '-n', identity['key']], text=True))
assert actual == identity['old']
files = [TRIAL / name for name in ['identity.json', 'baseline.json', 'result.json',
                                 'events.jsonl', 'observations.jsonl']]
files += [controls_path, script, Path(__file__),
          REPORT / 'verification/controls/test-arc-free-target-trial.py']
report = {'finished': datetime.datetime.now(datetime.timezone.utc).isoformat(),
          'accepted': True, 'scope': 'Completed resource experiment and restoration only; no proof verdict.',
          'duration_seconds': (end - start).total_seconds(),
          'samples': len(samples), 'count_deltas': delta,
          'baseline_arc_gib': baseline['arc']['kstat.zfs.misc.arcstats.size'] / 2**30,
          'last_sample_arc_gib': samples[-1]['arc']['kstat.zfs.misc.arcstats.size'] / 2**30,
          'minimum_sampled_free_gib': result['minimum_sampled_free_gib'],
          'maximum_sampled_workers': result['maximum_sampled_workers'],
          'live_original_setting_verified': actual,
          'inputs_sha256': {str(p.relative_to(ROOT)): sha(p) for p in files},
          'qualifications': ['Five-second snapshots do not bound intervening memory use.',
                             'Different module mixes prevent a causal throughput or completion-time claim.',
                             'Runtime ZFS setting restored; the cache refills gradually afterward.',
                             'Full source verification and both pending full-export verdicts remain separate.'],
          'references': ['https://openzfs.github.io/openzfs-docs/Performance%20and%20Tuning/Module%20Parameters.html#zfs-arc-free-target',
                         'https://docs.freebsd.org/en/books/handbook/zfs/']}
(TRIAL / 'evidence-audit.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report))
