"""Generate and freeze the BENCH_PROTOCOL_V1 workload files before any timing.

Real frozen QA/observation substrate per patch core (16x16) + deterministic
synthetic revisions (flips/corrections/retractions/moves/late versions).
Writes experiments/bench_workloads_v1/<scenario>.json and manifest.json with
SHA-256 and actual reverse-membership fanout statistics.
"""
import csv, hashlib, json, pathlib, random, statistics, datetime, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / 'experiments' / 'bench_workloads_v1'
OUT.mkdir(parents=True, exist_ok=True)
manifest = json.loads((ROOT / 'data_manifest.json').read_text(encoding='utf-8'))
sdir = pathlib.Path(manifest['manifest_path']).parent
rows = list(csv.DictReader((sdir / 'pixels.csv').open(encoding='utf-8')))

SEED = 4242
TARGET_TOTAL = 640

def core(patch):
    rs = [r for r in rows if int(r['patch']) == patch
          and (int(r['cell']) % 1024) // 32 < 16 and int(r['cell']) % 32 < 16]
    rs.sort(key=lambda r: int(r['cell']))
    return rs

def build(patch, fanout, shuffle_seed=None, revisions_extra=0):
    rs = core(patch)
    universe = [(int(r['cell']), 0) for r in rs]
    queries = {f'q{i:03}': [list(u) for j, u in enumerate(universe) if (j + i) % fanout != 0]
               for i in range(fanout)}
    queries['empty'] = []
    events = []
    last_obs_version = {}
    last_claim_version = {}
    for r in rs:
        cell, acc, pres = int(r['cell']), int(r['accepted']), int(r['present'])
        events.append(dict(event_id=f'qa{cell}', kind='claim', entity_id=f'{cell}:0', version=1,
                           op='set', cell=cell, bucket=0, covered=acc))
        last_claim_version[cell] = 1
        if pres:
            # version 2 reserves version 1 for genuine late arrivals below the
            # latest effective version (all versions 1..latest are contiguous,
            # so an unused late version must be pre-reserved).
            events.append(dict(event_id=f'obs{cell}', kind='obs', entity_id=str(cell), version=2,
                               op='upsert', cell=cell, bucket=0, value=int(r['red_dn'])))
            last_obs_version[cell] = 2
    initial = len(events)
    rng = random.Random(SEED + patch * 100 + fanout)
    target = max(initial + 96, TARGET_TOTAL) + revisions_extra
    kinds = {'flip': 0, 'correct': 0, 'retract': 0, 'move': 0, 'late': 0}
    present_cells = [int(r['cell']) for r in rs if int(r['present'])]
    late_used = set()  # version 1 can host at most one late event per entity
    while len(events) < target:
        draw = rng.random()
        cell = rng.choice(present_cells)
        if draw < 0.30:  # claim flip
            v = last_claim_version[cell] + 1
            events.append(dict(event_id=f'r{len(events)}', kind='claim', entity_id=f'{cell}:0',
                               version=v, op='set', cell=cell, bucket=0,
                               covered=rng.randrange(2)))
            last_claim_version[cell] = v
            kinds['flip'] += 1
        elif draw < 0.55:  # value correction
            v = last_obs_version[cell] + 1
            events.append(dict(event_id=f'r{len(events)}', kind='obs', entity_id=str(cell),
                               version=v, op='upsert', cell=cell, bucket=0,
                               value=rng.randrange(-30, 31)))
            last_obs_version[cell] = v
            kinds['correct'] += 1
        elif draw < 0.70:  # retraction of the entity's effective presence
            v = last_obs_version[cell] + 1
            events.append(dict(event_id=f'r{len(events)}', kind='obs', entity_id=str(cell),
                               version=v, op='retract', cell=cell, bucket=0, value=0))
            last_obs_version[cell] = v
            kinds['retract'] += 1
        elif draw < 0.90 or cell in late_used:  # move to another universe cell
            dest = rng.choice(universe)[0]
            dest = rng.choice(universe)[0]
            v = last_obs_version[cell] + 1
            events.append(dict(event_id=f'r{len(events)}', kind='obs', entity_id=str(cell),
                               version=v, op='upsert', cell=dest, bucket=0,
                               value=rng.randrange(-30, 31)))
            last_obs_version[cell] = v
            kinds['move'] += 1
        else:  # late old version (reserved v1, below latest; accepted, no state change)
            events.append(dict(event_id=f'r{len(events)}', kind='obs', entity_id=str(cell),
                               version=1, op='upsert', cell=cell, bucket=0,
                               value=rng.randrange(-30, 31)))
            late_used.add(cell)
            kinds['late'] += 1
    # freeze-only-valid: every obs (entity,version) and claim (cell,bucket,version) unique
    seen = set()
    for e in events:
        key = (e['kind'], e['entity_id'], e['version']) if e['kind'] == 'obs' \
            else (e['kind'], e['cell'], e['bucket'], e['version'])
        assert key not in seen, f'duplicate key in frozen workload: {key}'
        seen.add(key)
    if shuffle_seed is not None:
        rng.shuffle(events)
    # actual reverse-membership fanout statistics
    rev = {u: 0 for u in universe}
    for q, members in queries.items():
        for m in members:
            rev[tuple(m)] += 1
    vals = sorted(rev.values())
    fan_stats = {'mean': statistics.mean(vals), 'p95': vals[int(0.95 * (len(vals) - 1))],
                 'max': max(vals), 'query_count': len(queries)}
    return dict(universe=[list(u) for u in universe], queries=queries, events=events,
                stats=dict(arrivals=len(events), initial=initial,
                           synthetic=len(events) - initial, revision_mix=kinds,
                           reverse_membership_fanout=fan_stats))

scenarios = {
    'qa_excluded_f4': build(0, 4),
    'mixed_f4': build(3, 4),
    'high_accept_f4': build(2, 4),
    'high_accept_f32': build(2, 32),
    'high_accept_f32_r16': build(2, 32),
    'nodata_edge_shuffle': build(4, 4, shuffle_seed=SEED + 9),
}
files = {}
for name, w in scenarios.items():
    p = OUT / f'{name}.json'
    p.write_text(json.dumps(w, ensure_ascii=False), encoding='utf-8')
    files[name] = {'bytes': p.stat().st_size,
                   'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
                   'stats': w['stats']}
# scenarios 4 and 5 must share identical events and membership
assert scenarios['high_accept_f32']['events'] == scenarios['high_accept_f32_r16']['events']
assert scenarios['high_accept_f32']['queries'] == scenarios['high_accept_f32_r16']['queries']
(OUT / 'manifest.json').write_text(json.dumps(dict(
    protocol='BENCH_PROTOCOL_V1',
    frozen_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    seed=SEED, files=files, pair_check='high_accept_f32 == high_accept_f32_r16 (events+queries)'),
    ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({k: v['stats'] for k, v in files.items()}, indent=1))
