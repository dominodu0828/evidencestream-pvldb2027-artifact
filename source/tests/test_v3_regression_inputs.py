"""The complete project may retain superseded inputs; regression stays exact."""
import sys,unittest,tempfile,shutil
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_v3_local_semantics as target

class InputSelectionTests(unittest.TestCase):
    def test_explicit_frozen_sets_with_historical_inputs_present(self):
        fixtures,workloads=target.regression_inputs()
        self.assertEqual((len(fixtures),len(workloads)),(6,13))
        self.assertEqual({p.parent.name for p in workloads},
                         {'bench_workloads_v1','bench_workloads_v2_fix1_20261121_233227_178949'})

    def test_modified_fixture_rejected_before_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            dest=root/'experiments/b2_fixtures_v1'
            shutil.copytree(target.ROOT/'experiments/b2_fixtures_v1',dest)
            item=next(dest.glob('F*.json'));item.write_bytes(item.read_bytes()+b' ')
            with patch.object(target,'ROOT',root),self.assertRaisesRegex(RuntimeError,'input hash mismatch'):
                target.regression_inputs()

if __name__=='__main__':unittest.main(verbosity=2)
