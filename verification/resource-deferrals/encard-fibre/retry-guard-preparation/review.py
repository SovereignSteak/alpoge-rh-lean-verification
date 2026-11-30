"""Check a prepared retry policy. Never launch jobs or modify live controls."""
import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path('/home/jake/codex/grh')
OUT = Path(__file__).resolve().parent
RUN = ROOT / 'runs/parallel/full'
TOOLS = ROOT / 'alpoge-rh-lean-verification/tools'
LIVE_POLICY = ROOT / 'runs/parallel/memory-guard-policy.json'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_new(name, value):
    with (OUT / name).open('x') as stream:
        json.dump(value, stream, indent=2)
        stream.write('\n')


guard_path = TOOLS / 'guard_source_memory_v5.py'
runner_path = TOOLS / 'verify_parallel.py'
assert sha(guard_path) == '7471dbcec179ed752758e814240d0dc067bdcafd34e57857367053b8aa1e8f75'
assert sha(runner_path) == '46d6b96e77c2dc0ff7a37dbe108e44a5266cae65559ef3bc1e661b3b735986e1'
original_policy_hash = sha(LIVE_POLICY)
assert original_policy_hash == 'ed6d7243b3d51277c67b72b8fd3f7bc34ef2ab277c4df30b3e3670a2a2b20caf'
sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location('retry_guard_review', guard_path)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
policy = json.loads((OUT / 'policy.json').read_text())
initial = json.loads((OUT / 'initial-control.json').read_text())
guard.validate_policy(policy)
assert policy['hold'] is True
assert all(policy[key] == 0 for key in ('recovery_jobs', 'small_recovery_jobs', 'middle_recovery_jobs'))
assert initial == guard.decide(policy, 256, True)[1]
cases = []
for manual_hold in (True, False):
    for prior_held in (True, False):
        for free in (0, 80, 93.99, 94, 98, 100, 102, 111.99, 112, 192, 256, 448):
            candidate = policy | {'hold': manual_hold}
            held, control = guard.decide(candidate, free, prior_held)
            assert control['jobs'] in (0, 1)
            assert control['check_jobs'] == 1 and control['launch_batch'] == 1
            assert control['memory_reserve_gib'] == 200
            if manual_hold or free < 94 or (prior_held and free < 112):
                assert held and control['jobs'] == 0
            elif free >= 112:
                assert not held and control['jobs'] == 1
            cases.append({'manual_hold': manual_hold, 'prior_held': prior_held,
                          'free_gib': free, 'held': held, 'control': control})
assert len(cases) == 48
assert sha(LIVE_POLICY) == original_policy_hash
config = json.loads((RUN / 'config.json').read_text())
status = json.loads((RUN / 'status.json').read_text())
source_identity = guard.process_identity(status['pid'])
assert status['pid'] == 17368 and status['state'] == 'running' and source_identity is not None
observed_memory = guard.memory()
controls = {
    'checked_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'accepted': True, 'case_count': len(cases), 'cases': cases,
    'initial_control_matches_manual_hold': True,
    'active_policy_unchanged': True,
    'pins': {str(path): sha(path) for path in
             (guard_path, runner_path, Path(__file__), OUT / 'policy.json', OUT / 'initial-control.json')},
    'scope': 'Static scheduling controls only. No retry was launched and no live policy or control file was changed.'
}
save_new('controls.json', controls)
runner_argv = ['/usr/local/bin/python3.12', '-B', str(runner_path)]
for flag, key in (('--source', 'source'), ('--toolchain', 'toolchain'), ('--checker', 'checker'), ('--run-dir', 'run_dir')):
    runner_argv.extend((flag, config[key]))
runner_argv.extend(('--jobs', '1', '--check-jobs', '1', '--memory-reserve-gib', '200', '--launcher', 'posix_spawn', '--retry-failed'))
working_policy = ROOT / 'runs/parallel/retry-encard-1-policy.json'
guard_output = ROOT / 'runs/parallel/retry-encard-1-guard'
review = {
    'recorded_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'retry_started': False, 'ready_to_launch': False,
    'reason': 'The original source scheduler is still live. The retry must wait for its terminal state, no remaining workers, sufficient memory, and the guard handover.',
    'source_observation': {'pid': status['pid'], 'state': status['state'], 'identity': source_identity, 'updated': status['updated']},
    'memory_observation': observed_memory,
    'guard_code_findings': [
        'The guard binds to one source PID/start identity and exits when that identity disappears.',
        'Normal source exit does not reset the last control to zero workers.',
        'Guard startup requires the new scheduler status to be running; indexing is rejected.',
        'The guard lock is per output directory. A new directory alone does not prove an old guard has stopped.',
        'The scheduler retains an existing control.json. With jobs zero, it can index and report running without launching workers.',
        'The unchanged runner identity does not require the old --previous-runner argument.'
    ],
    'required_handover': [
        'Confirm the original scheduler is terminal and no source workers remain. Confirm its guard has exited and no other guard owns this run.',
        'Preserve the terminal config, status, completion, identity, manifests, journal and reusable failure/high-retry logs before startup rewrites or reuses them.',
        'Recheck unchanged proof/checker/runtime inputs, available memory, and live headline/export activity. Use at least 192 GiB immediately free as an initial review floor, with more if concurrent work or prior growth requires it.',
        'Only after the old guard is confirmed stopped, copy the prepared initial-control.json atomically to run/control.json. Copy policy.json to a separate working policy path, retaining hold true.',
        'Start the unchanged scheduler with --retry-failed using the recorded argument template. Wait for its new PID/start identity and running state while jobs remains zero.',
        'Start the unchanged V5 guard in a fresh output directory using the working held policy. Verify it owns the new scheduler and reports manual_hold with zero workers.',
        'Update monitor identities for the new source/guard PIDs and for any already terminal whole-proof checks. Recheck memory and other heavy jobs before releasing the working policy hold.',
        'Run at most one retry worker at a time. Preserve interruption history and validate actual acceptance, unchanged inputs and final per-module coverage. Do not infer completion from the five high-pass counter if later retries overlap normal and high receipts.'
    ],
    'runner_argv_template': runner_argv,
    'guard_argv_template': ['/usr/local/bin/python3.12', '-B', str(guard_path), '--run-dir', str(RUN), '--policy', str(working_policy), '--output-dir', str(guard_output)],
    'templates_executed': False,
    'prepared_policy_must_be_copied_not_edited_in_place': True,
    'policy_is_not_a_192_gib_admission_gate': True,
    'memory_qualification': 'The initial memory review floor is not a bound on the replay peak and does not guarantee OOM prevention. The guard retains its existing 94/112 GiB hysteresis; all recovery tiers are disabled in this prepared policy.',
    'controls_sha256': sha(OUT / 'controls.json'),
    'active_policy_sha256_before_and_after': original_policy_hash,
    'scope': 'Prepared, unapplied retry scheduling policy and handover review. No proof engine, source, scheduler, live guard, live policy, or live control was modified.'
}
assert sha(LIVE_POLICY) == original_policy_hash
save_new('review.json', review)
print(json.dumps({'review': str(OUT / 'review.json'), 'review_sha256': sha(OUT / 'review.json'),
                  'controls_sha256': sha(OUT / 'controls.json'), 'cases': len(cases),
                  'retry_started': False, 'ready_to_launch': False, 'active_policy_unchanged': True}))
