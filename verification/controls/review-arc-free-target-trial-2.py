#!/usr/local/bin/python3.12
"""Review the preserved early stop; never rerun the ARC mutation."""
import datetime
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/jake/codex/grh')
REPORT = ROOT / 'alpoge-rh-lean-verification'
OUT = REPORT / 'verification/performance/arc-free-target-trial-2'

def read(name):
    return json.loads((OUT / name).read_text())

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

identity, baseline, result = map(read, ['identity.json', 'baseline.json', 'result.json'])
samples = [json.loads(s) for s in (OUT / 'observations.jsonl').read_text().splitlines()]
events = [json.loads(s) for s in (OUT / 'events.jsonl').read_text().splitlines()]
key = identity['key']
live = subprocess.run(['/sbin/sysctl', '-n', key], text=True, capture_output=True,
                      check=True, timeout=20)
live_target = int(live.stdout.strip())
failures = []
def check(condition, description):
    if not condition:
        failures.append(description)

check(len(samples) == result['samples'] == 3, 'three preserved samples')
check(result['error'] == "RuntimeError('Trial stop condition; inspect last observation')", 'early-stop result')
check(0 < result['elapsed_seconds'] < identity['maximum_seconds'], 'bounded early duration')
check(identity['old'] == live_target == 2446584, 'original live target restored')
check([e['event'] for e in events] == ['before_change', 'applied', 'restoration'], 'event order')
check(events[-1]['restored'] and events[-1]['observed'] == identity['old'], 'recorded restoration')
check(result['restoration_verified'], 'result restoration')
check(all(s['identities_match'] and s['identities'] == identity['expected_processes']
          and s['policy_unchanged'] and s['source_state'] == 'running'
          and s['guard_state'] == 'guarding'
          and s['arc'][key] == identity['trial_target'] for s in samples), 'identity/policy/state/target samples')
check(all(s['memory']['free_gib'] >= 90 for s in samples[:-1])
      and samples[-1]['memory']['free_gib'] < 90, 'free-memory stop trigger')
deltas = {k: v - baseline['counts'].get(k, 0) for k, v in samples[-1]['counts'].items()}
check(deltas == result['count_deltas'], 'count deltas')
check(all(s['counts'].get(k, 0) == v for s in samples
          for k, v in baseline['counts'].items() if 'fail' in k or 'blocked' in k), 'no new recorded failures')
check(min(s['memory']['free_gib'] for s in samples) == result['minimum_sampled_free_gib'], 'minimum free memory')
pins = {str(REPORT / 'verification/controls/trial-arc-free-target.py'): identity['script_sha256'],
        str(ROOT / 'runs/parallel/memory-guard-policy.json'): identity['policy_sha256'],
        **identity['helper_pins']}
check(all(sha(Path(p)) == h for p, h in pins.items()), 'current helper/script/policy pins')
check(result['helper_pins_unchanged'] and result['policy_unchanged'], 'recorded pins')
evidence = {p.name: sha(p) for p in OUT.iterdir()
            if p.is_file() and p.name not in ('early-stop-review.json',)}
review = {
    'observed_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'state': 'early_stop_restored' if not failures else 'review_failed',
    'evidence_verified': not failures, 'errors': failures,
    'full_five_minute_trial_completed': False, 'proof_acceptance': False,
    'stop_trigger': 'sampled free memory below 90 GiB',
    'elapsed_seconds': result['elapsed_seconds'],
    'minimum_sampled_free_gib': result['minimum_sampled_free_gib'],
    'count_deltas': deltas, 'live_arc_free_target': live_target,
    'restoration_required': live_target != identity['old'],
    'evidence_sha256': evidence, 'current_pins': pins,
    'review_script_sha256': sha(Path(__file__)),
    'decision': 'Retain original settings; do not adopt or repeat this trial now.',
    'scope': 'The early stop and restoration are verified. No proof verdict or causal performance conclusion; snapshots do not bound intervening memory use. Original full-duration trial evidence remains separate.'
}
with (OUT / 'early-stop-review.json').open('x') as stream:
    json.dump(review, stream, indent=2)
    stream.write('\n')
print(json.dumps(review))
raise SystemExit(bool(failures))
