"""B4 parent runner: BENCH_PROTOCOL_V1 matrix execution and bench.csv assembly.

One child process per (workload, method, repeat), fresh database each time,
method order rotated per repeat (§3). B2 rows are emitted as null-valued
PENDING rows because no Feldera runtime is available on this host.
"""
import csv, datetime, hashlib, json, pathlib, shutil, subprocess, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
WDIR = ROOT / 'experiments' / 'bench_workloads_v1'
RUN = ROOT / 'runs' / ('bench_matrix_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
RUN.mkdir(parents=True)
PY = sys.executable
METHODS = ['B0_full_sql', 'B1_indexed_partition', 'C_delta']
READ_EVERY = {'high_accept_f32_r16': 16}
REPEATS = 5
CORRECTNESS_RUN = json.loads((ROOT / 'results' / 'latest_correctness.json').read_text())['run']

manifest = json.loads((WDIR / 'manifest.json').read_text(encoding='utf-8'))
rows, raw = [], []
for scenario, meta in manifest['files'].items():
    wl = WDIR / f'{scenario}.json'
    dbs = RUN / f'{scenario}_dbs'; dbs.mkdir(exist_ok=True)
    # warmup round, fixed order (kept in raw, excluded from primary summary)
    for m in METHODS:
        db = dbs / f'{m}_w.sqlite'
        out = dbs / f'{m}_w.json'
        r = subprocess.run([PY, '-B', '-X', 'utf8', str(ROOT / 'experiments' / 'bench_child.py'),
                            str(wl), m, '1', '-1', str(READ_EVERY.get(scenario, 1)), str(db), str(out)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            print(r.stdout[-500:], r.stderr[-2000:]); raise SystemExit(f'warmup failed: {scenario} {m}')
        rows.append(dict(json.loads(out.read_text()), scenario=scenario, method_order='warmup'))
    for rep in range(REPEATS):
        order = METHODS[rep % 3:] + METHODS[:rep % 3]
        for m in order:
            db = dbs / f'{m}_r{rep}.sqlite'
            if db.exists(): db.unlink()
            out = dbs / f'{m}_r{rep}.json'
            r = subprocess.run([PY, '-B', '-X', 'utf8', str(ROOT / 'experiments' / 'bench_child.py'),
                                str(wl), m, '0', str(rep), str(READ_EVERY.get(scenario, 1)), str(db), str(out)],
                               capture_output=True, text=True)
            if r.returncode != 0:
                print(r.stdout[-500:], r.stderr[-2000:]); raise SystemExit(f'bench failed: {scenario} {m} rep{rep}')
            metrics = json.loads(out.read_text())
            rows.append(dict(metrics, scenario=scenario, method=metrics['method'], method_order='+'.join(order),
                             input_sha256=meta['sha256'], repeat=rep))
            raw.append(metrics)
    shutil.rmtree(dbs, ignore_errors=True)

# bench.csv (per-repeat rows) + B2 pending rows
FIELDS = ['scenario', 'input_sha256', 'method', 'engine_version', 'durability_mode', 'warmup',
          'repeat', 'method_order', 'events', 'reads', 'output_bytes', 'setup_ms',
          'update_p50_ms', 'update_p95_ms', 'update_p99_ms', 'read_p50_ms', 'read_p95_ms',
          'read_p99_ms', 'update_total_ms', 'read_total_ms', 'e2e_ms', 'close_ms',
          'recovery_ms', 'recovery_output_ok', 'peak_memory_bytes', 'os_peak_working_set_bytes',
          'db_bytes_wal_included', 'db_bytes_closed', 'correctness_run_id', 'notes']
(RUN / 'bench_raw').mkdir(exist_ok=True)
with (RUN / 'bench.csv').open('w', newline='', encoding='utf-8') as f:
    wr = csv.DictWriter(f, fieldnames=FIELDS, extrasaction='ignore')
    wr.writeheader()
    for row in rows:
        row.setdefault('engine_version', 'sqlite ' + row.get('sqlite_version', ''))
        row['durability_mode'] = 'D1'
        row['correctness_run_id'] = CORRECTNESS_RUN
        row.setdefault('notes', '')
        wr.writerow(row)
    for scenario in manifest['files']:
        wr.writerow(dict(scenario=scenario, input_sha256=manifest['files'][scenario]['sha256'],
                         method='B2_feldera', engine_version=None, durability_mode='D1',
                         warmup=None, repeat=None, method_order=None, events=640, reads=None,
                         output_bytes=None, setup_ms=None, update_p50_ms=None, update_p95_ms=None,
                         update_p99_ms=None, read_p50_ms=None, read_p95_ms=None, read_p99_ms=None,
                         update_total_ms=None, read_total_ms=None, e2e_ms=None, close_ms=None,
                         recovery_ms=None, recovery_output_ok=None, peak_memory_bytes=None,
                         os_peak_working_set_bytes=None, db_bytes_wal_included=None,
                         db_bytes_closed=None, correctness_run_id=CORRECTNESS_RUN,
                         notes='PENDING: b2_unavailable_no_docker_wsl (Feldera requires Docker/WSL; '
                               'host has neither, see runs/a0_takeover_20261118_033349_635247)'))

# closure check: e2e vs setup+update_total+read_total (unallocated overhead reported)
closure = []
for m in raw:
    unallocated = m['e2e_ms'] - m['setup_ms'] - m['update_total_ms'] - m['read_total_ms'] \
                  - m.get('close_ms', 0) - m.get('recovery_ms', 0)
    closure.append(dict(method=m['method'], workload=m['workload'], e2e_ms=m['e2e_ms'],
                        unallocated_ms=unallocated))
(RUN / 'closure_check.json').write_text(json.dumps(closure, indent=2), encoding='utf-8')
(RUN / 'run_manifest.json').write_text(json.dumps(dict(
    command=[sys.executable, *sys.argv], exit_code=0, protocol='BENCH_PROTOCOL_V1',
    protocol_sha256=hashlib.sha256((ROOT / 'experiments' / 'BENCH_PROTOCOL_V1.md').read_bytes()).hexdigest(),
    workload_manifest_sha256=hashlib.sha256((WDIR / 'manifest.json').read_bytes()).hexdigest(),
    correctness_run_id=CORRECTNESS_RUN, repeats=REPEATS, methods=METHODS, b2='PENDING',
    python=sys.version.split()[0]), indent=2), encoding='utf-8')
import statistics
summary = {}
for m in METHODS:
    for scenario in manifest['files']:
        rs = [r for r in rows if r.get('scenario') == scenario and r.get('method') == m and r.get('warmup') == 0]
        if rs:
            summary[f'{scenario}/{m}'] = dict(
                update_p50_ms=statistics.median([r['update_p50_ms'] for r in rs]),
                read_p50_ms=statistics.median([r['read_p50_ms'] for r in rs]),
                e2e_ms=statistics.median([r['e2e_ms'] for r in rs]),
                peak_memory_bytes=statistics.median([r['peak_memory_bytes'] for r in rs]),
                recovery_ms=statistics.median([r['recovery_ms'] for r in rs]))
(RUN / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
print(json.dumps(dict(run=str(RUN), rows=len(rows), scenarios=len(manifest['files'])), indent=1))
