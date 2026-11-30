#!/usr/bin/env python3
"""Gate new source workers using free pages; never signal existing workers.

Version 5 adds an optional intermediate cap of at most four workers, starting
one per scheduler iteration and at least 6 GiB above the stop floor. Omit
middle_recovery_jobs or set it to zero for version 4 admission. Set
recovery_jobs to zero to disable all recovery tiers and restore binary holds.

This is a scheduling guard, not a proof checker or a guarantee against OOM.
The unchanged source scheduler also enforces its free+inactive reserve.
Edit policy.json, not the owned scheduler control.json, while this is running.
"""
import argparse
import ctypes
import fcntl
import json
import math
import os
from pathlib import Path
import sys
import time

from audit_comparator_result import now, process_identity, save, sha


def memory():
    if not sys.platform.startswith('freebsd'):
        raise RuntimeError('this guard uses FreeBSD page counters')
    query = ctypes.CDLL(None, use_errno=True).sysctlbyname
    query.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                      ctypes.c_void_p, ctypes.c_size_t]
    query.restype = ctypes.c_int
    counters = {}
    for name in ('hw.pagesize', 'vm.stats.vm.v_free_count', 'vm.stats.vm.v_inactive_count',
                 'vm.stats.vm.v_laundry_count'):
        value = ctypes.c_uint64()
        size = ctypes.c_size_t(ctypes.sizeof(value))
        if query(name.encode(), ctypes.byref(value), ctypes.byref(size), None, 0):
            raise OSError(ctypes.get_errno(), name)
        if size.value not in (4, 8):
            raise ValueError('unexpected counter width')
        counters[name] = int.from_bytes(bytes(value)[:size.value], sys.byteorder)
    page = counters['hw.pagesize']
    return {kind + '_gib': counters['vm.stats.vm.v_' + kind + '_count'] * page / 2**30
            for kind in ('free', 'inactive', 'laundry')}


def validate_policy(policy):
    for key in ('jobs', 'check_jobs', 'launch_batch'):
        if type(policy[key]) is not int or policy[key] < 1:
            raise ValueError('invalid positive integer: ' + key)
    if policy['jobs'] > 64 or policy['check_jobs'] > policy['jobs'] or policy['launch_batch'] > 4:
        raise ValueError('policy exceeds reviewed worker/batch bounds')
    for key in ('stop_free_gib', 'resume_free_gib', 'memory_reserve_gib'):
        if not isinstance(policy[key], (int, float)) or not math.isfinite(policy[key]):
            raise ValueError('invalid memory threshold: ' + key)
    if not 64 <= policy['stop_free_gib'] < policy['resume_free_gib'] <= 256:
        raise ValueError('invalid free-page hysteresis thresholds')
    if not 160 <= policy['memory_reserve_gib'] <= 400 or type(policy['hold']) is not bool:
        raise ValueError('invalid reserve or hold flag')
    if type(policy['recovery_jobs']) is not int or not 0 <= policy['recovery_jobs'] <= min(8, policy['jobs']):
        raise ValueError('invalid recovery worker cap')
    recovery_free = policy['recovery_free_gib']
    if not isinstance(recovery_free, (int, float)) or not math.isfinite(recovery_free):
        raise ValueError('invalid recovery free-memory threshold')
    if not policy['stop_free_gib'] + 8 <= recovery_free < policy['resume_free_gib']:
        raise ValueError('invalid recovery free-memory margin')
    small_jobs = policy.get('small_recovery_jobs', 0)
    if type(small_jobs) is not int or not 0 <= small_jobs <= min(2, policy['jobs']):
        raise ValueError('invalid small recovery worker cap')
    if policy['recovery_jobs'] and small_jobs > policy['recovery_jobs']:
        raise ValueError('small recovery exceeds the recovery worker cap')
    small_free = policy.get('small_recovery_free_gib', policy['stop_free_gib'] + 4)
    if not isinstance(small_free, (int, float)) or not math.isfinite(small_free):
        raise ValueError('invalid small recovery free-memory threshold')
    if not policy['stop_free_gib'] + 4 <= small_free < recovery_free:
        raise ValueError('invalid small recovery free-memory margin')

    middle_jobs = policy.get('middle_recovery_jobs', 0)
    if type(middle_jobs) is not int or not 0 <= middle_jobs <= min(4, policy['jobs']):
        raise ValueError('invalid middle recovery worker cap')
    middle_free = policy.get('middle_recovery_free_gib', policy['stop_free_gib'] + 6)
    if not isinstance(middle_free, (int, float)) or not math.isfinite(middle_free):
        raise ValueError('invalid middle recovery free-memory threshold')
    if middle_jobs:
        if policy['recovery_jobs'] and not small_jobs <= middle_jobs <= policy['recovery_jobs']:
            raise ValueError('middle recovery worker caps are not ordered')
        if not policy['stop_free_gib'] + 6 <= middle_free < recovery_free:
            raise ValueError('invalid middle recovery free-memory margin')
        if small_jobs and not small_free < middle_free:
            raise ValueError('middle recovery must follow the small recovery threshold')


def decide(policy, free, held):
    validate_policy(policy)
    if not math.isfinite(free) or free < 0:
        raise ValueError('invalid free memory observation')
    held = policy['hold'] or free < policy['stop_free_gib'] or (held and free < policy['resume_free_gib'])
    control = {key: policy[key] for key in ('jobs', 'check_jobs', 'memory_reserve_gib', 'launch_batch')}
    if held:
        control['jobs'] = 0
        if not policy['hold'] and policy['recovery_jobs']:
            if free >= policy['recovery_free_gib']:
                control['jobs'] = policy['recovery_jobs']
            elif (policy.get('middle_recovery_jobs', 0)
                  and free >= policy.get('middle_recovery_free_gib', policy['stop_free_gib'] + 6)):
                control['jobs'] = policy['middle_recovery_jobs']
                control['launch_batch'] = 1
            elif free >= policy.get('small_recovery_free_gib', policy['stop_free_gib'] + 4):
                control['jobs'] = policy.get('small_recovery_jobs', 0)
                if control['jobs']:
                    control['launch_batch'] = 1
            if control['jobs']:
                control['check_jobs'] = min(policy['check_jobs'], control['jobs'])
    return held, control


def mode(policy, held, control, free):
    if policy['hold']:
        return 'manual_hold'
    if control['jobs'] == 0:
        return 'paused'
    if held and free < policy['recovery_free_gib']:
        if (policy.get('middle_recovery_jobs', 0)
                and free >= policy.get('middle_recovery_free_gib', policy['stop_free_gib'] + 6)):
            return 'middle_recovery'
        return 'small_recovery'
    return 'recovery' if held else 'full'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', required=True, type=Path)
    parser.add_argument('--policy', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    run, out, policy_path = args.run_dir.resolve(), args.output_dir.resolve(), args.policy.resolve()
    out.mkdir(parents=True, exist_ok=True)
    lock = (out / 'guard.lock').open('w')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if (out / 'identity.json').exists():
        raise ValueError('preserve earlier evidence; use a new output directory')
    source_status = json.loads((run / 'status.json').read_text())
    pid = source_status['pid']
    original = process_identity(pid)
    if original is None or source_status['state'] != 'running':
        raise ValueError('source scheduler is not live')
    control_path = run / 'control.json'
    owned = json.loads(control_path.read_text())
    identity = {'started': now(), 'pid': os.getpid(), 'process_identity': process_identity(os.getpid()),
                'source_pid': pid, 'source_identity': original, 'initial_control': owned,
                'policy_path': str(policy_path), 'guard_sha256': sha(Path(__file__)),
                'scope': 'Scheduling only; free-page hysteresis does not guarantee OOM prevention.'}
    save(out / 'identity.json', identity)
    held = True
    last_status = 0
    with (out / 'events.jsonl').open('x') as events:
        try:
            while process_identity(pid) == original:
                if json.loads(control_path.read_text()) != owned:
                    raise RuntimeError('scheduler control changed outside this guard; refusing to overwrite')
                policy = json.loads(policy_path.read_text())
                observed = memory()
                held, desired = decide(policy, observed['free_gib'], held)
                if desired != owned:
                    save(control_path, desired)
                    event = {'time': now(), 'before': owned, 'after': desired,
                             'mode': mode(policy, held, desired, observed['free_gib']),
                             'memory': observed, 'policy': policy}
                    events.write(json.dumps(event) + '\n'); events.flush()
                    print(json.dumps(event), flush=True)
                    owned = desired
                if time.monotonic() - last_status >= 10:
                    save(out / 'status.json', {'state': 'guarding', 'updated': now(), 'pid': os.getpid(),
                         'mode': mode(policy, held, owned, observed['free_gib']),
                         'held': held, 'control': owned, 'memory': observed, 'policy': policy})
                    last_status = time.monotonic()
                time.sleep(1)
            save(out / 'status.json', {'state': 'source_scheduler_exited', 'updated': now()})
            return 0
        except Exception as error:
            # Fail closed only when we still own the same scheduler's control.
            if process_identity(pid) == original and json.loads(control_path.read_text()) == owned:
                save(control_path, owned | {'jobs': 0})
            save(out / 'status.json', {'state': 'stopped', 'updated': now(), 'error': str(error)})
            print(str(error), flush=True)
            return 1


if __name__ == '__main__':
    raise SystemExit(main())
