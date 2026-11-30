#!/usr/bin/env python3
"""Test private CPU masks and child inheritance on this temporary process only."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def mask(pid):
    text = subprocess.check_output(['cpuset', '-g', '-p', str(pid)], text=True)
    line = next(line for line in text.splitlines() if line.startswith(f'pid {pid} mask:'))
    cpus = [int(x.strip()) for x in line.split(':', 1)[1].split(',')]
    domain = next(line.split(':', 1)[1].strip() for line in text.splitlines() if 'domain policy:' in line)
    return {'cpus': cpus, 'domain': domain, 'raw': text}


def main():
    pid = os.getpid()
    before = mask(pid)
    assert before['cpus'] == list(range(128))
    target = [cpu for cpu in before['cpus'] if cpu not in {62, 63, 126, 127}]
    applied = False
    try:
        subprocess.run(['cpuset', '-l', ','.join(map(str, target)), '-p', str(pid)], check=True)
        applied = True
        during = mask(pid)
        assert during['cpus'] == target and during['domain'] == before['domain']
        child_code = 'import os,subprocess;print(subprocess.check_output(["cpuset","-g","-p",str(os.getpid())],text=True),end="")'
        child = subprocess.check_output([sys.executable, '-c', child_code], text=True)
        child_line = next(line for line in child.splitlines() if ' mask:' in line and 'domain policy:' not in line)
        child_cpus = [int(x.strip()) for x in child_line.split(':', 1)[1].split(',')]
        assert child_cpus == target
    finally:
        if applied:
            subprocess.run(['cpuset', '-l', ','.join(map(str, before['cpus'])), '-p', str(pid)], check=True)
    restored = mask(pid)
    assert restored['cpus'] == before['cpus'] and restored['domain'] == before['domain']
    tool = Path(shutil.which('cpuset')).resolve()
    result = {'checked_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'passed': True, 'scope': 'Only this temporary Python process and its new child were tested. No live verifier was changed.',
              'before': before, 'during': during, 'child': child, 'restored': restored,
              'cpuset_path': str(tool), 'cpuset_sha256': hashlib.sha256(tool.read_bytes()).hexdigest(),
              'script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    Path(__file__).with_suffix('.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'passed': True, 'test_pid': pid, 'child_inherited_cpu_count': len(child_cpus),
                      'original_mask_restored': True, 'live_verifiers_changed': False}))


if __name__ == '__main__':
    main()
