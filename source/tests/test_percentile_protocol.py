"""Protocol regression: non-integral ranks must round UP, including 40-read p99."""
import importlib.util
import unittest
from pathlib import Path

SOURCE=Path(__file__).resolve().parents[1]/'experiments/bench_child_v2.py'
spec=importlib.util.spec_from_file_location('bench_child',SOURCE)
bench=importlib.util.module_from_spec(spec);spec.loader.exec_module(bench)


class PercentileProtocolTest(unittest.TestCase):
    def test_forty_read_tail(self):
        values=[1_000_000]*39+[80_000_000]
        self.assertEqual(bench.percentile_ns(values,99),80.0)
        self.assertEqual(bench.percentile_ns(values,95),1.0)

    def test_boundary_workload_572(self):
        values=list(range(1_000_000,573_000_000,1_000_000))
        self.assertEqual(bench.percentile_ns(values,50),286.0)
        self.assertEqual(bench.percentile_ns(values,95),544.0)
        self.assertEqual(bench.percentile_ns(values,99),567.0)

    def test_empty_singleton_and_unsorted(self):
        self.assertIsNone(bench.percentile_ns([],99))
        self.assertEqual(bench.percentile_ns([5_000_000],99),5.0)
        self.assertEqual(bench.percentile_ns([9_000_000,1_000_000,5_000_000],50),5.0)


if __name__=='__main__':
    unittest.main()
