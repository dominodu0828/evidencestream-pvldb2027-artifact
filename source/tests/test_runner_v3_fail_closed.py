"""Dry tests for the V3 formal runner. No benchmark children or Feldera."""
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stderr
import io
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"experiments"))
from run_matrix_v3 import coverage_index, emit, manifest, schedule, verify_seal
from formal_runtime_v3 import verify


class RunnerV3Tests(unittest.TestCase):
    def test_original_counts_and_distinct_configuration_counts(self):
        from run_matrix_v3 import coverage_key
        for phase,count,unique in (("cost",336,56),("scale_pilot",44,44),("scale_formal",264,44)):
            jobs=schedule(phase)
            self.assertEqual(len(jobs),count)
            self.assertEqual(len({coverage_key(j) for j in jobs}),unique)

    def test_missing_authorization_creates_no_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            run=Path(tmp)/"absent"
            result=subprocess.run([sys.executable,"-B",str(ROOT/"experiments/run_matrix_v3.py"),
                "--phase","cost","--run-dir",str(run)],capture_output=True,text=True)
            self.assertEqual(result.returncode,2)
            self.assertIn("--authorization",result.stderr)
            self.assertFalse(run.exists())

    def test_partial_or_corrupt_seal_cannot_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            (path/"stdout").write_text("before")
            with self.assertRaises(FileNotFoundError):
                verify_seal(path,{},{},"bad")
            emit(path/"seal.json",{"binding":{},"files":manifest(path)})
            with self.assertRaisesRegex(ValueError,"missing evidence"):
                verify_seal(path,{},{},"bad")
            (path/"stdout").write_text("changed")
            with self.assertRaisesRegex(ValueError,"seal mismatch"):
                verify_seal(path,{},{},"bad")

    def test_coverage_requires_exact_ids_and_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"coverage.json"
            emit(path,{"binding":{"phase":"cost"},"entries":{}})
            with self.assertRaisesRegex(ValueError,"exact phase"):
                coverage_index(path,schedule("cost"),{"phase":"cost"})

    def test_post_run_observed_lock_cannot_satisfy_formal_runner(self):
        with self.assertRaisesRegex(ValueError,"wrong runtime-lock schema"):
            verify({"schema":"post_run_installed_runtime_file_lock"})

    def test_child_process_captures_stdout_and_stderr(self):
        from run_matrix_v3 import run_child
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            code=run_child([sys.executable,"-B","-c","import sys; print('ok'); print('err',file=sys.stderr)"],root,5)
            self.assertEqual(code,0)
            self.assertEqual((root/"stdout").read_text(),"ok\n")
            self.assertEqual((root/"stderr").read_text(),"err\n")

    def test_child_timeout_preserves_transcripts(self):
        from run_matrix_v3 import run_child
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            code=run_child([sys.executable,"-B","-c","import time; time.sleep(5)"],root,0.1)
            self.assertEqual(code,124)
            self.assertTrue((root/"stdout").exists())
            self.assertTrue((root/"stderr").exists())

    def test_scale_formal_rejects_unbound_previous_receipt(self):
        from run_matrix_v3 import prior_phase
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            emit(path/"phase-receipt.json",{"status":"PASS"})
            with self.assertRaisesRegex(ValueError,"previous phase receipt mismatch"):
                prior_phase("scale_formal",{"previous_run":str(path),"previous_receipt_sha256":"0"*64},{},
                            {"initial_active_run_budget_seconds":100})

    def test_nh_native_sqlite_across_http_thread(self):
        from live_job_v3 import make_adapter
        from method_service_v3 import MethodClient, MethodService
        with tempfile.TemporaryDirectory() as tmp:
            job={"method":"B0_full_sql","profile":"NH","batch_size":"1"}
            adapter=make_adapter(job,Path(tmp)/"events.sqlite",
                                 {"universe":[(1,1)],"queries":{"q":[(1,1)]}}, {})
            with self.subTest("native SQLite is read on HTTP service thread"):
                client=MethodClient(MethodService(adapter,method_name=job["method"]),http=True)
                try:
                    self.assertIn("q",client.call({"op":"read"})["output"])
                finally:
                    client.close()


    def test_wrong_authorization_sha_creates_no_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            runtime=root/"runtime.json"
            coverage=root/"coverage.json"
            authorization=root/"authorization.json"
            emit(runtime,{})
            emit(coverage,{"binding":{"scale_manifest_sha256":None}})
            emit(authorization,{"status":"AUTHORIZED_FOR_PHASE"})
            lock=root/'lock.json'
            emit(lock,{})
            argv=[str(ROOT/"experiments/run_matrix_v3.py"),
                "--phase","cost","--run-dir",str(root/"absent"),
                "--lock",str(lock),"--runtime",str(runtime),
                "--coverage",str(coverage),"--authorization",str(authorization),
                "--sealed-authorization-sha256","0"*64]
            from run_matrix_v3 import main
            output=io.StringIO()
            with patch('sys.argv',argv), patch('run_matrix_v3.verify',return_value={
                'psutil':{'version':'7.2.2','wheel':{'sha256':'076a2d2f923fd4821644f5ba89f059523da90dc9014e85f8e45a5774ca5bc6f9'}}
            }), redirect_stderr(output), self.assertRaises(SystemExit) as result:
                main()
            self.assertEqual(result.exception.code,3)
            self.assertIn("authorization SHA mismatch",output.getvalue())
            self.assertFalse((root/"absent").exists())


if __name__ == "__main__":
    unittest.main()
