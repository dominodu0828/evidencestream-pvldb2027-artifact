"""R7: release only validated, closed evidence caches outside job timing.

No global cache dropping, unlinking, active database access, or memory-limit
changes. Advice is not a guarantee: the existing resource gate remains binding.
"""
import hashlib
import json
import os
import stat
import time
import uuid
from pathlib import Path, PurePosixPath

from runtime_resources_v3 import cgroup_path

POLICY = 'R7_SEALED_EVIDENCE_DONTNEED_V1'


def read(path):
    return json.loads(Path(path).read_bytes())


def require(value, message):
    if not value:
        raise RuntimeError(message)


def resource_snapshot():
    group = cgroup_path()
    return {name: (group / name).read_text() for name in
            ('memory.current', 'memory.stat', 'memory.events', 'io.stat')}


def _release_files(directory, expected, session_root, reason):
    original = Path(directory)
    session = Path(session_root).resolve(strict=True)
    directory = original.resolve(strict=True)
    require(not original.is_symlink() and directory != session
            and directory.is_relative_to(session), 'evidence path outside session')
    require(hasattr(os, 'posix_fadvise') and hasattr(os, 'POSIX_FADV_DONTNEED'),
            'Linux per-file cache advice unavailable')
    require(isinstance(expected, dict) and expected, 'empty evidence manifest')
    targets = []
    for relative, spec in sorted(expected.items()):
        pure = PurePosixPath(relative)
        require(not pure.is_absolute() and '..' not in pure.parts and '\\' not in relative,
                'unsafe manifest path')
        target = directory.joinpath(*pure.parts)
        require(target.is_file() and not target.is_symlink()
                and target.resolve().is_relative_to(directory), 'non-regular or escaped evidence')
        parent = target.parent
        while parent != directory:
            require(not parent.is_symlink(), 'symlinked evidence parent')
            parent = parent.parent
        targets.append((relative, target, spec))
    log_dir = session / 'cache-management'
    log_dir.mkdir(exist_ok=True)
    started = time.perf_counter_ns()
    receipt = {'policy': POLICY, 'reason': reason, 'directory': str(directory),
               'timing_scope': 'OUTSIDE_JOB_TIMING_RUNNER_MANAGEMENT_COST',
               'started_ns': started, 'before': resource_snapshot(), 'files': []}
    try:
        for relative, target, spec in targets:
            descriptor = os.open(target, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
            with os.fdopen(descriptor, 'rb') as stream:
                before = os.fstat(stream.fileno())
                require(stat.S_ISREG(before.st_mode) and before.st_size == spec['bytes'],
                        'evidence type or size changed')
                actual = hashlib.file_digest(stream, 'sha256').hexdigest()
                require(actual == spec['sha256'], 'evidence SHA-256 mismatch: ' + relative)
                os.fdatasync(stream.fileno())
                os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
                after = os.fstat(stream.fileno())
                require((before.st_ino, before.st_size, before.st_mtime_ns) ==
                        (after.st_ino, after.st_size, after.st_mtime_ns), 'evidence changed during advice')
                receipt['files'].append({'path': relative, 'bytes': before.st_size,
                                         'sha256': actual, 'advice': 'DONTNEED_RETURNED'})
        # All writes above are explicitly synced. A fixed inter-job quiet period
        # is charged to management, never to stream/setup/recovery measurements.
        time.sleep(0.05)
        receipt['status'] = 'ADVISED_NOT_GUARANTEED_RECLAIMED'
    except BaseException as error:
        receipt.update(status='FAILED', error=repr(error))
        raise
    finally:
        receipt['duration_ns'] = time.perf_counter_ns() - started
        receipt['after'] = resource_snapshot()
        with (log_dir / (str(started) + '_' + uuid.uuid4().hex + '.json')).open('x') as output:
            json.dump(receipt, output, sort_keys=True)
            output.write('\n'); output.flush(); os.fsync(output.fileno())
    return receipt


def release_sealed_job(directory, session_root, reason='sealed_job'):
    directory = Path(directory)
    require(read(directory / 'exit.json')['code'] == 0, 'child has not exited successfully')
    require(read(directory / 'evidence/receipt.json')['status'] == 'PASS', 'job has not passed')
    require(not (directory / 'evidence/events.sqlite-wal').exists(), 'uncheckpointed database')
    seal = read(directory / 'seal.json')
    actual = {p.relative_to(directory).as_posix() for p in directory.rglob('*')
              if p.is_file() and p.name != 'seal.json'}
    require(actual == set(seal['files']), 'sealed file set changed')
    return _release_files(directory, seal['files'], session_root, reason)


def release_smoke_ledger(directory, session_root, reason='verified_smoke_ledger'):
    directory = Path(directory)
    expected = read(directory / 'ledger.json')
    exits = list(directory.glob('*/exit.json'))
    require(len(exits) == 24 and all(read(p)['code'] == 0 for p in exits), 'smoke children incomplete')
    require(all(read(p.parent / 'evidence/receipt.json')['status'] == 'PASS' for p in exits),
            'smoke receipts incomplete')
    actual = {p.relative_to(directory).as_posix() for p in directory.rglob('*')
              if p.is_file() and p.name != 'ledger.json'}
    require(actual == set(expected), 'smoke ledger file set changed')
    return _release_files(directory, expected, session_root, reason)
