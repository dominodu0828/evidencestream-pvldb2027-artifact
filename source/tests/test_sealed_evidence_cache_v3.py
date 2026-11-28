"""Integrity and fail-closed tests for prospective R7 cache management."""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'experiments')]
import sealed_evidence_cache_v3 as cache


def fixture(root):
    directory=root/'phase/job';(directory/'evidence').mkdir(parents=True)
    (directory/'exit.json').write_text('{"code":0}')
    (directory/'evidence/receipt.json').write_text('{"status":"PASS"}')
    (directory/'evidence/events.sqlite').write_bytes(b'original-database-fixture')
    files={p.relative_to(directory).as_posix():{'bytes':p.stat().st_size,
            'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in directory.rglob('*') if p.is_file()}
    (directory/'seal.json').write_text(json.dumps({'files':files,'binding':{}}))
    return directory


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.job=fixture(self.root)
        for name,value in [('resource_snapshot',lambda:{'memory.current':'0'}),]:
            control=patch.object(cache,name,value);control.start();self.addCleanup(control.stop)
        for name in ['fdatasync','posix_fadvise']:
            control=patch.object(os,name,create=True);mock=control.start();self.addCleanup(control.stop)
            setattr(self,name,mock)
        control=patch.object(os,'POSIX_FADV_DONTNEED',4,create=True);control.start();self.addCleanup(control.stop)

    def test_closed_seal_preserved_and_management_recorded(self):
        before={p:p.read_bytes() for p in self.job.rglob('*') if p.is_file()}
        result=cache.release_sealed_job(self.job,self.root)
        self.assertEqual(result['status'],'ADVISED_NOT_GUARANTEED_RECLAIMED')
        self.assertEqual(self.posix_fadvise.call_count,3)
        self.assertEqual({p:p.read_bytes() for p in before},before)
        self.assertEqual(len(list((self.root/'cache-management').glob('*.json'))),1)

    def test_hash_corruption_stops_before_advice_for_corrupt_file(self):
        (self.job/'evidence/events.sqlite').write_bytes(b'changed')
        with self.assertRaisesRegex(RuntimeError,'size changed'):
            cache.release_sealed_job(self.job,self.root)
        self.posix_fadvise.assert_not_called()

    def test_live_or_unsuccessful_child_rejected(self):
        (self.job/'exit.json').write_text('{"code":124}')
        with self.assertRaisesRegex(RuntimeError,'exited successfully'):
            cache.release_sealed_job(self.job,self.root)
        self.posix_fadvise.assert_not_called()

    def test_same_size_corruption_rejected_by_hash(self):
        path=self.job/'evidence/events.sqlite';path.write_bytes(b'x'*path.stat().st_size)
        with self.assertRaisesRegex(RuntimeError,'SHA-256 mismatch'):
            cache.release_sealed_job(self.job,self.root)
        self.posix_fadvise.assert_not_called()

    @unittest.skipUnless(os.name=='posix','Linux symlink capability')
    def test_symlink_target_rejected(self):
        path=self.job/'evidence/events.sqlite';original=path.read_bytes();path.unlink()
        outside=self.root/'outside';outside.write_bytes(original);path.symlink_to(outside)
        with self.assertRaisesRegex(RuntimeError,'non-regular or escaped'):
            cache.release_sealed_job(self.job,self.root)
        self.posix_fadvise.assert_not_called()

    def test_wal_and_unlisted_files_rejected(self):
        wal=self.job/'evidence/events.sqlite-wal';wal.write_bytes(b'active')
        with self.assertRaisesRegex(RuntimeError,'uncheckpointed'):
            cache.release_sealed_job(self.job,self.root)
        wal.unlink();(self.job/'unlisted').write_bytes(b'new')
        with self.assertRaisesRegex(RuntimeError,'file set'):
            cache.release_sealed_job(self.job,self.root)

    def test_outside_session_rejected(self):
        other=self.root/'different';other.mkdir()
        with self.assertRaisesRegex(RuntimeError,'outside session'):
            cache.release_sealed_job(self.job,other)
        self.posix_fadvise.assert_not_called()

    def test_traversal_rejected(self):
        with self.assertRaisesRegex(RuntimeError,'unsafe manifest path'):
            cache._release_files(self.job,{'../escape':{'bytes':0,'sha256':'x'}},self.root,'test')
        self.posix_fadvise.assert_not_called()

    def test_advice_failure_is_fatal_and_retained(self):
        self.posix_fadvise.side_effect=OSError('injected advice failure')
        with self.assertRaisesRegex(OSError,'injected'):
            cache.release_sealed_job(self.job,self.root)
        receipt=json.loads(next((self.root/'cache-management').glob('*.json')).read_bytes())
        self.assertEqual(receipt['status'],'FAILED')
        self.assertTrue((self.job/'evidence/events.sqlite').exists())


if __name__=='__main__':unittest.main()
