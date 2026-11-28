"""One bench repetition in a dedicated process (BENCH_PROTOCOL_V1 §3).

Usage:
  python experiments/bench_child.py <workload_json> <method> <warmup 0|1>
      <repeat> <read_every> <db_path> <out_json>

Measures setup, per-event update latency (validate+dedup+commit+derived+barrier),
full-output read latency (read+sort+canonical serialization), e2e wall clock,
recovery (close->reopen->rebuild->first correct full snapshot), peak RSS
(sampled lower bound plus OS peak working set), and persistence bytes.
"""
import ctypes, json, pathlib, sys, threading, time, os
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / '.deps')]
from engines import B0, B1, Candidate

workload_path, method, warmup, repeat, read_every, db, out = sys.argv[1:8]
warmup, repeat, read_every = int(warmup), int(repeat), int(read_every)
w = json.loads(pathlib.Path(workload_path).read_text(encoding='utf-8'))
CLS = {'B0_full_sql': B0, 'B1_indexed_partition': B1, 'C_delta': Candidate}[method]

peak = [0]
stop = threading.Event()
try:
    import psutil
    proc = psutil.Process()
    def sample():
        while not stop.is_set():
            try: peak[0] = max(peak[0], proc.memory_info().rss)
            except Exception: pass
            stop.wait(0.01)
    t = threading.Thread(target=sample, daemon=True); t.start()
    HAVE_PSUTIL = True
except Exception:
    HAVE_PSUTIL = False

class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]

def os_peak_working_set():
    try:
        import ctypes.wintypes
        class PINFO(ctypes.Structure):
            _fields_ = [('cb', ctypes.c_ulong), ('PageFaultCount', ctypes.c_ulong),
                        ('PeakWorkingSetSize', ctypes.c_size_t), ('WorkingSetSize', ctypes.c_size_t),
                        ('QuotaPeakPagedPoolUsage', ctypes.c_size_t), ('QuotaPagedPoolUsage', ctypes.c_size_t),
                        ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t), ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                        ('PagefileUsage', ctypes.c_size_t), ('PeakPagefileUsage', ctypes.c_size_t)]
        pi = PINFO(); pi.cb = ctypes.sizeof(PINFO)
        h = ctypes.windll.kernel32.GetCurrentProcess()
        if ctypes.windll.psapi.GetProcessMemoryInfo(h, ctypes.byref(pi), pi.cb):
            return int(pi.PeakWorkingSetSize)
    except Exception:
        pass
    return None

def canon(outdict):
    return json.dumps({k: list(v) for k, v in sorted(outdict.items())}, sort_keys=True,
                      separators=(',', ':'), ensure_ascii=False)

def pct(xs, p):
    if not xs: return None
    xs = sorted(xs)
    return xs[max(0, min(len(xs) - 1, int(-(-p / 100 * len(xs))) - 1))] / 1e6  # ns->ms

ns = time.perf_counter_ns
e2e0 = ns()
t0 = ns(); eng = CLS(db, w['universe'], w['queries']); setup_ns = ns() - t0
updates, reads = [], []
final = None
for i, e in enumerate(w['events'], 1):
    t0 = ns(); eng.update(e); dt = ns() - t0
    updates.append(dt)
    if i % read_every == 0:
        t0 = ns(); final = eng.read(); reads.append(ns() - t0)
t0 = ns(); final = eng.read(); read_final_ns = ns() - t0
reads.append(read_final_ns)
output_bytes = len(canon(final).encode('utf-8'))
db_wal = 0
for suf in ('', '-wal', '-shm'):
    p = pathlib.Path(str(db) + suf)
    if p.exists(): db_wal += p.stat().st_size
t0 = ns(); eng.close(); close_ns = ns() - t0
t0 = ns()
eng2 = CLS(db)  # reopen: rebuild from persisted log
rec_read = eng2.read()
recovery_ns = ns() - t0
recovery_ok = rec_read == final
eng2.close()
e2e_ns = ns() - e2e0
stop.set()
closed_bytes = sum(p.stat().st_size for suf in ('',) for p in [pathlib.Path(str(db) + suf)] if p.exists())
metrics = dict(workload=pathlib.Path(workload_path).stem, method=method, warmup=warmup,
               repeat=repeat, read_every=read_every, events=len(w['events']),
               reads=len(reads), output_bytes=output_bytes,
               setup_ms=setup_ns / 1e6, update_p50_ms=pct(updates, 50), update_p95_ms=pct(updates, 95),
               update_p99_ms=pct(updates, 99), read_p50_ms=pct(reads, 50), read_p95_ms=pct(reads, 95),
               read_p99_ms=pct(reads, 99), update_total_ms=sum(updates) / 1e6,
               read_total_ms=sum(reads) / 1e6, e2e_ms=e2e_ns / 1e6, close_ms=close_ns / 1e6,
               recovery_ms=recovery_ns / 1e6, recovery_output_ok=bool(recovery_ok),
               db_bytes_wal_included=db_wal, db_bytes_closed=closed_bytes,
               peak_memory_bytes=peak[0], have_psutil=HAVE_PSUTIL,
               os_peak_working_set_bytes=os_peak_working_set(),
               sqlite_version=__import__('sqlite3').sqlite_version)
pathlib.Path(out).write_text(json.dumps(metrics), encoding='utf-8')
print(json.dumps(dict(ok=True, out=out)))
