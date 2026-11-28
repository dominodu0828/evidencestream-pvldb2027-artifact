"""Tests that execution-environment checking fails closed off the target host."""
from __future__ import annotations
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("check_v3_environment", ROOT / "scripts/check_v3_environment.py")
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


class V3EnvironmentTests(unittest.TestCase):
    def test_windows_or_unpinned_environment_is_never_verified(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = root / "environment.json"
            lock = root / "requirements.lock"
            feldera = root / "feldera.json"
            env.write_text(json.dumps({"status":"NOT_PINNED","python_version":sys.version.split()[0]}),encoding="utf-8")
            lock.write_text("# BLOCKED_NOT_EXECUTABLE\n",encoding="utf-8")
            feldera.write_text("{}",encoding="utf-8")
            receipt = MODULE.check(env,lock,feldera)
            self.assertEqual(receipt["status"],"BLOCKED")
            self.assertEqual(receipt["actual_environment_status"],"UNVERIFIED")
            self.assertTrue(any("Linux" in x or "lock" in x or "PINNED" in x for x in receipt["errors"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
