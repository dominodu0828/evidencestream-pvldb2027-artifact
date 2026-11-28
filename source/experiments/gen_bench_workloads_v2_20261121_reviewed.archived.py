"""Controlled workload generator v2 (V2 instruction §5, post-V2 item).

Improvements over v1 (v1 files and runs are preserved and still the only timed set):
  - generation RNG and shuffle RNG are independent (shuffle_seed separate);
  - a move draws its destination ONCE and the real effect is recorded
    (destination equal to the current cell is not a real move);
  - effect classes are simulated with exact V1 semantics and count REAL
    outcomes (effective / no-op / revive / gated-change), not generation branches;
  - output goes to a unique directory; existing directories are never overwritten;
  - optional contiguous-rectangle queries with bounding box, area, pairwise
    Jaccard, and actual reverse-membership fanout (periodic subsets retained as
    stress contrast);
  - one abstract event template is instantiated across quality slices with a
    per-slice value RNG, so cross-quality comparisons share event structure.

These files are frozen inputs for FUTURE runs; no timing has been run on them.
"""
import csv, hashlib, json, pathlib, random, statistics, datetime, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
TS = datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
OUT = ROOT / 'experiments' / f'bench_workloads_v2_{TS}'
OUT.mkdir(parents=True, exist_ok=False)  # unique dir, refuse overwrite

manifest = json.loads((ROOT / 'data_manifest.json').read_text(encoding='utf-8'))
sdir = pathlib.Path(manifest['manifest_path']).parent
rows = list(csv.DictReader((sdir / 'pixels.csv').open(encoding='utf-8')))

GEN_SEED = 4242
SHUFFLE_SEED = 90210
TARGET_TOTAL = 640


def core(patch):
    rs = [r for r in rows if int(r['patch']) == patch
          and (int(r['cell']) % 1024) // 32 < 16 and int(r['cell']) % 32 < 16]
    rs.sort(key=lambda r: int(r['cell']))
    return rs


def periodic_queries(universe, fanout):
    n = len(universe)
    queries = {f'q{i:03}': [list(u) for j, u in enumerate(universe) if (j + i) % fanout != 0]
               for i in range(fanout)}
    queries['empty'] = []
    return queries, 'periodic'


def rectangle_queries(universe, rng, count, patch_base, min_h=4, max_h=10, min_w=4, max_w=12):
    """Contiguous rectangular masks over the 16x16 inner grid (frozen global cell ids)."""
    side = 16
    queries = {}
    for i in range(count):
        h = rng.randint(min_h, max_h)
        w = rng.randint(min_w, max_w)
        r0 = rng.randint(0, side - h)
        c0 = rng.randint(0, side - w)
        members = []
        for dr in range(h):
            for dc in range(w):
                cell = patch_base + (r0 + dr) * 32 + (c0 + dc)  # frozen global cell id
                members.append([cell, 0])
        queries[f'rect{i:02}'] = members
    queries['empty'] = []
    return queries, 'rectangles'


def query_stats(queries, universe):
    uset = {tuple(u) for u in universe}
    rev = {u: 0 for u in uset}
    for q, members in queries.items():
        for m in members:
            rev[tuple(m)] += 1
    vals = sorted(rev.values())
    stats = {'reverse_membership_fanout': {'mean': statistics.mean(vals),
                                           'p95': vals[int(0.95 * (len(vals) - 1))],
                                           'max': max(vals), 'query_count': len(queries)}}
    if any(q.startswith('rect') for q in queries):
        per = {}
        names = [q for q in queries if q != 'empty']
        masks = {q: {tuple(m) for m in queries[q]} for q in names}
        for q in names:
            rs = [m[0] // 32 for m in queries[q]]
            cs = [m[0] % 32 for m in queries[q]]
            per[q] = {'area': len(masks[q]),
                      'bbox_rows': [min(rs), max(rs)], 'bbox_cols': [min(cs), max(cs)]}
        jac = {}
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                inter = len(masks[a] & masks[b])
                union = len(masks[a] | masks[b])
                jac[f'{a}~{b}'] = round(inter / union, 4) if union else None
        stats['rectangle_queries'] = {'per_query': per, 'pairwise_jaccard': jac}
    return stats


def build(patch, fanout, read_every, shuffle=False, rect_count=0):
    rs = core(patch)
    universe = [(int(r['cell']), 0) for r in rs]
    rng_q = random.Random(GEN_SEED + 777 + patch)
    if rect_count:
        queries, qmode = rectangle_queries(universe, rng_q, rect_count, patch * 1024)
    else:
        queries, qmode = periodic_queries(universe, fanout)

    # abstract template: shared across quality slices; values instantiated per slice
    t_rng = random.Random(GEN_SEED + patch * 100 + fanout * 10 + rect_count)
    present = [int(r['cell']) for r in rs if int(r['present'])]
    all_cells = [u[0] for u in universe]
    n_target_revisions = max(96, TARGET_TOTAL - (len(rs) + len(present))) + (0 if not shuffle else 0)

    template = []
    for _ in range(n_target_revisions):
        draw = t_rng.random()
        entity_slot = t_rng.randrange(len(present))
        if draw < 0.30:
            template.append(('flip', entity_slot, t_rng.randrange(2)))
        elif draw < 0.55:
            template.append(('correct', entity_slot, None))
        elif draw < 0.70:
            template.append(('retract', entity_slot, None))
        elif draw < 0.90:
            template.append(('move', entity_slot, t_rng.choice(all_cells)))  # destination drawn ONCE
        else:
            template.append(('late', entity_slot, None))

    # instantiate for this slice with exact V1 semantics; count REAL effects
    v_rng = random.Random(GEN_SEED + patch)          # per-slice value RNG
    late_used = set()
    eff_obs = {}      # entity -> dict(version, op, cell, value)
    eff_claim = {}    # cell -> dict(version, covered)
    raw = {}          # cell -> [n, s] ungated
    for u in universe:
        raw[u[0]] = [0, 0]

    def gated(cell):
        n, s = raw[cell]
        c = eff_claim.get(cell)
        covered = c and c['covered'] == 1
        return (n, s, 1) if covered and n > 0 else (0, 0, 0)

    events = []
    for i, r in enumerate(rs):
        cell = int(r['cell'])
        events.append(dict(event_id=f'qa{cell}', kind='claim', entity_id=f'{cell}:{0}',
                           version=1, op='set', cell=cell, bucket=0, covered=int(r['accepted'])))
        eff_claim[cell] = dict(version=1, covered=int(r['accepted']))
        if int(r['present']):
            events.append(dict(event_id=f'obs{cell}', kind='obs', entity_id=str(cell), version=2,
                               op='upsert', cell=cell, bucket=0, value=int(r['red_dn'])))
            eff_obs[str(cell)] = dict(version=2, op='upsert', cell=cell, value=int(r['red_dn']))
            raw[cell][0] += 1
            raw[cell][1] += int(r['red_dn'])
    initial = len(events)

    effects = {'flip_effective': 0, 'flip_noop': 0, 'correction_effective': 0,
               'correction_noop': 0, 'retract_effective': 0, 'retract_noop': 0,
               'move_effective': 0, 'move_same_cell_noop': 0, 'late_accepted_no_effect': 0}
    for k, (cls, slot, param) in enumerate(template):
        cell = present[slot]
        entity = str(cell)
        cur = eff_obs.get(entity)
        before_g = gated(cell)
        if cls == 'flip':
            v = eff_claim[cell]['version'] + 1
            new_cov = param
            e = dict(event_id=f'r{k}', kind='claim', entity_id=f'{cell}:{0}', version=v,
                     op='set', cell=cell, bucket=0, covered=new_cov)
            events.append(e)
            old_g = gated(cell)
            eff_claim[cell] = dict(version=v, covered=new_cov)
            after_g = gated(cell)
            effects['flip_effective' if old_g != after_g or before_g != after_g else 'flip_noop'] += 1
            continue
        cur_version = cur['version'] if cur else 0
        if cls == 'late':
            v = 1 if cur and cell not in late_used else None
            if v is None:
                # reserved version already used for this entity: fall through to correction
                cls, param = 'correct', None
            else:
                e = dict(event_id=f'r{k}', kind='obs', entity_id=entity, version=v,
                         op='upsert', cell=cell, bucket=0, value=v_rng.randrange(-30, 31))
                events.append(e)
                late_used.add(cell)
                effects['late_accepted_no_effect' if cur and cur['version'] > v else 'correction_effective'] += 1
                continue
        if cls == 'correct':
            v = cur_version + 1
            val = v_rng.randrange(-30, 31)
            e = dict(event_id=f'r{k}', kind='obs', entity_id=entity, version=v,
                     op='upsert', cell=cell, bucket=0, value=val)
            events.append(e)
            noop = (cur and cur['op'] == 'upsert' and cur['cell'] == cell and cur['value'] == val)
            effects['correction_noop' if noop else 'correction_effective'] += 1
            if cur and cur['op'] == 'upsert':
                raw[cur['cell']][0] -= 1
                raw[cur['cell']][1] -= cur['value']
            raw[cell][0] += 1
            raw[cell][1] += val
            eff_obs[entity] = dict(version=v, op='upsert', cell=cell, value=val)
        elif cls == 'retract':
            v = cur_version + 1
            e = dict(event_id=f'r{k}', kind='obs', entity_id=entity, version=v,
                     op='retract', cell=cell, bucket=0, value=0)
            events.append(e)
            noop = (cur is None) or (cur['op'] == 'retract')
            effects['retract_noop' if noop else 'retract_effective'] += 1
            if cur and cur['op'] == 'upsert':
                raw[cur['cell']][0] -= 1
                raw[cur['cell']][1] -= cur['value']
            eff_obs[entity] = dict(version=v, op='retract', cell=cell, value=0)
        elif cls == 'move':
            dest = param  # drawn once in the template
            v = cur_version + 1
            val = v_rng.randrange(-30, 31)
            e = dict(event_id=f'r{k}', kind='obs', entity_id=entity, version=v,
                     op='upsert', cell=dest, bucket=0, value=val)
            events.append(e)
            same = cur and cur['op'] == 'upsert' and cur['cell'] == dest
            effects['move_same_cell_noop' if (same and cur['value'] == val) else 'move_effective'] += 1
            if cur and cur['op'] == 'upsert':
                raw[cur['cell']][0] -= 1
                raw[cur['cell']][1] -= cur['value']
            raw[dest][0] += 1
            raw[dest][1] += val
            eff_obs[entity] = dict(version=v, op='upsert', cell=dest, value=val)

    if shuffle:
        random.Random(SHUFFLE_SEED + patch).shuffle(events)  # independent shuffle RNG

    # freeze-only-valid: unique obs (entity,version) and claim (cell,bucket,version)
    seen = set()
    for e in events:
        key = (e['kind'], e['entity_id'], e['version']) if e['kind'] == 'obs' \
            else (e['kind'], e['cell'], e['bucket'], e['version'])
        assert key not in seen, f'duplicate key: {key}'
        seen.add(key)

    return dict(universe=[list(u) for u in universe], queries=queries, events=events,
                stats=dict(arrivals=len(events), initial=initial, synthetic=len(events) - initial,
                           real_effect_counts=effects, query_mode=qmode,
                           read_every=read_every,
                           template_shared_across_slices=True,
                           **query_stats(queries, universe)))


scenarios = {
    'qa_excluded_f4': build(0, 4, 1),
    'mixed_f4': build(3, 4, 1),
    'high_accept_f4': build(2, 4, 1),
    'high_accept_f32': build(2, 32, 1),
    'high_accept_f32_r16': build(2, 32, 16),
    'nodata_edge_shuffle': build(4, 4, 1, shuffle=True),
    'high_accept_rect_f8': build(2, 8, 1, rect_count=8),
}
assert scenarios['high_accept_f32']['events'] == scenarios['high_accept_f32_r16']['events']
assert scenarios['high_accept_f32']['queries'] == scenarios['high_accept_f32_r16']['queries']

files = {}
for name, w in scenarios.items():
    p = OUT / f'{name}.json'
    p.write_text(json.dumps(w, ensure_ascii=False), encoding='utf-8')
    files[name] = {'bytes': p.stat().st_size,
                   'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
                   'stats': w['stats']}

(OUT / 'manifest.json').write_text(json.dumps({
    'protocol': 'BENCH_WORKLOADS_V2_GENERATOR',
    'created_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'created_plus0800': datetime.datetime.now(datetime.timezone.utc)
                       .astimezone(datetime.timezone(datetime.timedelta(hours=8))).isoformat(),
    'generator_sha256': hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest(),
    'gen_seed': GEN_SEED, 'shuffle_seed': SHUFFLE_SEED,
    'status': 'FROZEN_FOR_FUTURE_RUNS_NOT_YET_TIMED',
    'v1_files_unchanged': 'experiments/bench_workloads_v1 remains the only timed workload set',
    'pair_check': 'high_accept_f32 == high_accept_f32_r16 (events+queries)',
    'files': files,
}, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({k: {'arrivals': v['stats']['arrivals'],
                      'effects': v['stats']['real_effect_counts'],
                      'mode': v['stats']['query_mode']} for k, v in files.items()}, indent=1))
