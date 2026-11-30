#!/usr/bin/env python3
"""Set private masks on the three verified live task processes; preserve rollback data."""
import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'tools'))
from audit_comparator_result import process_identity


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def read(path):
    return json.loads(path.read_text())


def save(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def mask(pid):
    text = subprocess.check_output(['cpuset', '-g', '-p', str(pid)], text=True)
    cpus = next(line.split(':', 1)[1] for line in text.splitlines() if line.startswith(f'pid {pid} mask:'))
    domain = next(line.split(':', 1)[1].strip() for line in text.splitlines() if 'domain policy:' in line)
    return {'cpus': [int(x.strip()) for x in cpus.split(',')], 'domain': domain, 'raw': text}


def main():
    out = Path(__file__).with_name('cpu-affinity.json')
    assert not out.exists(), 'preserve earlier affinity evidence'
    control = read(Path(__file__).with_name('cpu-affinity-control.json'))
    assert control['passed'] is True and sha(control['cpuset_path']) == control['cpuset_sha256']
    comparator = read(REPO / 'verification/comparator-result/identity.json')
    paranoid = read(REPO / 'verification/paranoid-runtime-observation.json')
    expected = {
        17368: 'Sat Nov 21 11:42:50 2026 python3.12',
        20061: comparator['process_identities_at_observer_start']['20061'],
        17670: paranoid['process_identity'],
    }
    assignments = {17368: [n for n in range(128) if n not in {62, 63, 126, 127}],
                   20061: [62, 63], 17670: [126, 127]}
    run = REPO.parent / 'runs/parallel/full'
    identity, config, status = [read(run / name) for name in ['identity.json', 'config.json', 'status.json']]
    assert status['pid'] == 17368 and status['state'] == 'running'
    assert status['control'] == {'jobs': 112, 'check_jobs': 64, 'memory_reserve_gib': 160, 'launch_batch': 8}
    frozen = {str(REPO / 'tools/verify_parallel.py'): identity['runner'],
              config['checker']: identity['checker'],
              paranoid['files'][0]['path']: paranoid['files'][0]['sha256']}
    for path, digest in comparator['frozen_inputs'].items():
        if path.endswith('/bin/leanchecker'):
            frozen[path] = digest
    assert len(frozen) == 4 and all(sha(p) == digest for p, digest in frozen.items())
    before = {}
    for pid, identity_string in expected.items():
        assert process_identity(pid) == identity_string
        assert subprocess.check_output(['ps', '-p', str(pid), '-o', 'user='], text=True).strip() == 'jake'
        before[pid] = mask(pid)
        assert before[pid]['cpus'] == list(range(128))
    children = subprocess.check_output(['ps', 'ax', '-o', 'pid=', '-o', 'ppid='], text=True)
    old_children = [int(a[0]) for line in children.splitlines() if len(a := line.split()) == 2 and int(a[1]) == 17368]
    record = {'started': now(), 'state': 'applying', 'process_identities': expected,
              'before': before, 'assignments': assignments, 'preexisting_source_children': old_children,
              'source_counts_before': status['counts'], 'scheduler_control': status['control'],
              'frozen_proof_inputs': frozen, 'script_sha256': sha(Path(__file__)),
              'inheritance_control_sha256': sha(Path(__file__).with_name('cpu-affinity-control.json')),
              'scope': 'Private process CPU masks only. New source children inherit 124 logical CPUs; existing source children retain their previous masks until they exit. Each export checker receives one physical core. Other host processes and NUMA memory policy are unchanged. No speedup or proof verdict is claimed.',
              'changes': []}
    save(out, record)
    touched = []
    try:
        for pid, cpus in assignments.items():
            assert process_identity(pid) == expected[pid]
            command = ['cpuset', '-l', ','.join(map(str, cpus)), '-p', str(pid)]
            subprocess.run(command, check=True)
            touched.append(pid)
            after = mask(pid)
            assert after['cpus'] == cpus and after['domain'] == before[pid]['domain']
            record['changes'].append({'pid': pid, 'command': command, 'after': after, 'checked_at': now()})
            save(out, record)
        assert all(sha(p) == digest for p, digest in frozen.items())
        assert all(process_identity(pid) == value for pid, value in expected.items())
        record.update(state='applied', finished=now(), proof_inputs_unchanged=True)
        save(out, record)
        print(json.dumps({'state': record['state'], 'assignments': assignments,
                          'preexisting_source_children': len(old_children), 'proof_inputs_unchanged': True}))
    except Exception as error:
        rollback = []
        for pid in reversed(touched):
            if process_identity(pid) == expected[pid]:
                command = ['cpuset', '-l', ','.join(map(str, before[pid]['cpus'])), '-p', str(pid)]
                result = subprocess.run(command, capture_output=True, text=True)
                rollback.append({'pid': pid, 'rc': result.returncode, 'stderr': result.stderr,
                                 'observed': mask(pid) if result.returncode == 0 else None})
        record.update(state='failed', error=str(error), rollback=rollback, finished=now())
        save(out, record)
        raise


if __name__ == '__main__':
    main()
