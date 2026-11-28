"""Locate the actual unified cgroup; never treat an unlimited host root as a limit."""
from pathlib import Path


def cgroup_path(pid='self'):
    lines = Path(f'/proc/{pid}/cgroup').read_text().splitlines()
    unified = [row.split(':', 2)[2] for row in lines if row.startswith('0::')]
    if len(unified) != 1:
        raise RuntimeError('A single cgroup v2 hierarchy is required')
    relative = Path(unified[0].lstrip('/'))
    if '..' in relative.parts:
        raise RuntimeError('Cgroup lies outside the visible hierarchy')
    path = Path('/sys/fs/cgroup') / relative
    for name in ('memory.max', 'memory.current', 'memory.peak', 'cpu.max', 'cpu.stat', 'io.stat'):
        if not (path / name).is_file():
            raise RuntimeError(f'Missing actual cgroup control: {path / name}')
    return path


def require_finite_limits(path):
    quota, period = (path / 'cpu.max').read_text().split()
    memory = (path / 'memory.max').read_text().strip()
    if quota == 'max' or memory == 'max' or min(int(quota), int(period), int(memory)) <= 0:
        raise RuntimeError('Finite CPU and memory limits are required')
    return int(quota) / int(period), int(memory)
