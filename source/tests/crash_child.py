"""Crash-recovery child process: apply a committed event prefix then die abruptly.

Invoked by tests/verify_gate_ab.py as:
    python tests/crash_child.py <db_path> <workload_json_path> <prefix_len> <method_name>

Applies workload['events'][0:prefix_len] through the named engine class, then
terminates with os._exit (no close, no cleanup) to simulate abrupt process
termination. WAL + synchronous=FULL must keep the committed prefix durable.
"""
import json, os, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src')]
from engines import B0, B1, Candidate

db, workload_path, k, cls_name = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
w = json.loads(pathlib.Path(workload_path).read_text(encoding='utf-8'))
cls = {'B0_full_sql': B0, 'B1_indexed_partition': B1, 'C_delta': Candidate}[cls_name]
eng = cls(db, w['universe'], w['queries'])
for e in w['events'][:k]:
    eng.update(e)
os._exit(9)  # abrupt death: no close(), nothing beyond committed transactions
