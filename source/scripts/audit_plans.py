"""B0/B1 audit (plan §6.2/§6.3): query plans, index usage, DDL/PRAGMA capture,
and phase-cost probe for version selection / cell aggregation / query recompute.

Writes runs/b0b1_audit_<ts>/ with plans.json, schema.json, phase_costs.json.
"""
import json, pathlib, sys, time, datetime
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'experiments')]
from engines import B0, B1, SCHEMA, TRUTH
from workloads import directed, synthetic, obs, claim

RUN = ROOT / 'runs' / ('b0b1_audit_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
RUN.mkdir(parents=True)

w = synthetic(seed=30, n=300)
db = RUN / 'audit.sqlite'
b1 = B1(db, w['universe'], w['queries'])
for e in w['events']:
    b1.update(e)
d = b1.log.db

def plan(label, sql, params=()):
    p = [dict(zip(['id', 'parent', 'notused', 'detail'], r))
         for r in d.execute('EXPLAIN QUERY PLAN ' + sql, params)]
    detail = ' | '.join(r['detail'] for r in p)
    return {'label': label, 'plan': p, 'detail': detail,
            'uses_index_search': 'SEARCH' in detail and 'USING' in detail}

plans = [
    plan('B0_truth_full_reconstruction', TRUTH),
    plan('B1_cell_recompute',
         "SELECT COUNT(o.entity_id),COALESCE(SUM(o.value),0) FROM latest_obs o "
         "JOIN latest_claim c ON o.cell=c.cell AND o.bucket=c.bucket "
         "WHERE o.cell=? AND o.bucket=? AND o.op='upsert' AND c.covered=1", (0, 0)),
    plan('B1_query_recompute',
         "SELECT COALESCE(SUM(c.n),0),COALESCE(SUM(c.s),0),COALESCE(SUM(c.covered),0) "
         "FROM membership m JOIN cell_state c USING(cell,bucket) WHERE m.query_id=?", ('q000',)),
    plan('B1_forward_membership', "SELECT query_id FROM membership WHERE cell=? AND bucket=?", (0, 0)),
    plan('B1_latest_obs_lookup', "SELECT version,op,cell,bucket FROM latest_obs WHERE entity_id=?", ('ent1',)),
    plan('B1_latest_claim_lookup', "SELECT version FROM latest_claim WHERE cell=? AND bucket=?", (0, 0)),
    plan('log_dedup_lookup', "SELECT payload FROM events WHERE event_id=?", ('o1',)),
    plan('log_version_index',
         "SELECT entity_id,version FROM events WHERE kind='obs' AND entity_id=? ORDER BY version DESC", ('ent1',)),
]
# B0 plan must be computed on a B0 database (TEMP tables not present there).
b0 = B0(RUN / 'audit_b0.sqlite', w['universe'], w['queries'])
for e in w['events']:
    b0.update(e)
plans[0] = plan('B0_truth_full_reconstruction', TRUTH)
b0_plans = {'label': 'B0_truth_full_reconstruction',
            'plan': [dict(zip(['id', 'parent', 'notused', 'detail'], r))
                     for r in b0.log.db.execute('EXPLAIN QUERY PLAN ' + TRUTH)]}
b0.close()

schema = {'sqlite_master': [dict(zip(['type', 'name', 'tbl_name', 'sql'], r))
                            for r in d.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name")],
          'temp_schema': [dict(zip(['type', 'name', 'tbl_name', 'sql'], r))
                          for r in d.execute("SELECT type,name,tbl_name,sql FROM temp.sqlite_master ORDER BY type,name")],
          'pragmas': {p: d.execute(f'PRAGMA {p}').fetchall() for p in
                      ['journal_mode', 'synchronous', 'temp_store', 'page_size', 'cache_size', 'locking_mode']},
          'sqlite_version': d.execute('SELECT sqlite_version()').fetchone()[0],
          'compile_options': [r[0] for r in d.execute('PRAGMA compile_options')]}

# ---- phase-cost probe (informational; authoritative timing matrix is B4) ----
import math
sizes = [500, 2000, 8000]
phase = {}
for n in sizes:
    probe = synthetic(seed=30, n=n - 72, size=64)
    events = probe['events']
    assert len(events) == n, (n, len(events))
    u = [(i, 0) for i in range(64)]
    q = {f'q{i:03}': [k for j, k in enumerate(u) if (j + i) % 4 != 0] for i in range(8)}
    eng = B1(RUN / f'phase_{n}.sqlite', u, q)
    dd = eng.log.db
    t = {'requested_arrivals': n, 'actual_arrivals': len(events),
         'unique_events': len({e['event_id'] for e in events}),
         'observation_entities': len({e['entity_id'] for e in events if e['kind'] == 'obs'}),
         'memberships': sum(len(m) for m in q.values())}
    t0 = time.perf_counter_ns()
    for e in events:
        eng.update(e)
    t['update_total_ns'] = time.perf_counter_ns() - t0
    assert len(eng.log.history()) == t['unique_events']
    # version selection cost: GROUP BY latest per entity (B1-style incremental lookup proxy)
    t0 = time.perf_counter_ns()
    dd.execute("SELECT entity_id,MAX(version) FROM events WHERE kind='obs' GROUP BY entity_id").fetchall()
    t['full_version_selection_ns'] = time.perf_counter_ns() - t0
    # one cell recompute + one query recompute (indexed)
    t0 = time.perf_counter_ns()
    for i in range(100):
        dd.execute("SELECT COUNT(o.entity_id),COALESCE(SUM(o.value),0) FROM latest_obs o "
                   "JOIN latest_claim c ON o.cell=c.cell AND o.bucket=c.bucket "
                   "WHERE o.cell=? AND o.bucket=? AND o.op='upsert' AND c.covered=1", (i % 64, 0)).fetchone()
    t['cell_recompute_x100_ns'] = time.perf_counter_ns() - t0
    t0 = time.perf_counter_ns()
    for i in range(100):
        dd.execute("SELECT COALESCE(SUM(c.n),0),COALESCE(SUM(c.s),0),COALESCE(SUM(c.covered),0) "
                   "FROM membership m JOIN cell_state c USING(cell,bucket) WHERE m.query_id=?",
                   (f'q{i % 8:03}',)).fetchone()
    t['query_recompute_x100_ns'] = time.perf_counter_ns() - t0
    t0 = time.perf_counter_ns()
    rows = dd.execute('SELECT * FROM result ORDER BY query_id').fetchall()
    t['read_result_ns'] = time.perf_counter_ns() - t0
    t['read_rows'] = len(rows)
    eng.close()
    phase[str(n)] = t

result = {'run_dir': str(RUN), 'plans': plans, 'b0_plan': b0_plans, 'schema': schema,
          'phase_costs_probe': phase,
          'index_hit_assertions': {}}
required_hits = ['B1_cell_recompute', 'B1_query_recompute', 'B1_forward_membership',
                 'B1_latest_obs_lookup', 'B1_latest_claim_lookup', 'log_dedup_lookup']
for p in plans:
    if p['label'] in required_hits:
        result['index_hit_assertions'][p['label']] = p['uses_index_search']
missing = [l for l, ok in result['index_hit_assertions'].items() if not ok]
result['verdict'] = 'ALL_REQUIRED_INDEX_HITS' if not missing else 'MISSING_INDEX_HITS: ' + ','.join(missing)
result['exit_code'] = 1 if missing else 0
(RUN / 'audit.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({'run': str(RUN), 'verdict': result['verdict'],
                  'plan_details': {p['label']: p['detail'][:120] for p in plans}}))
sys.exit(result['exit_code'])
