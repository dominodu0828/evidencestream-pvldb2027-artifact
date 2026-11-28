"""Controlled workload generator v2 — REVISED per 06_补项轮复核与生成器修正_20261121.md.

Fixes over the reviewed 2026-11-21 draft (archived as
gen_bench_workloads_v2_20261121_reviewed.archived.py):
  1. ONE shared event template, seeded independently of patch/fanout/query
     layout, frozen with a template_id and SHA-256. Slices instantiate it via
     abstract entity slots (0..187 over present-ordered pixels) and abstract
     position slots (0..255 over universe order). Slice-dependent randomness is
     confined to a per-slice value RNG. A pre-defined slot policy covers slices
     with fewer present pixels; slot_shortfall events are recorded, never
     silently resampled.
  2. Effect classification is computed by replaying the FINAL frozen arrival
     order through an exact V1 semantics simulator. Per arrival it records
     separate boolean dimensions (version_effective, raw_state_change,
     position_change, gated_contribution_change, query_output_change) plus the
     requested template op — never merged into a single "effect" number.
  3. The simulator's per-arrival predicted outputs are cross-checked against
     the B0 contract oracle inside this script (independent-criterion check).
  4. Controlled-pair and shared-structure assertions run after generation.

Outputs go to a unique directory; existing directories are never overwritten.
All files are frozen inputs for FUTURE runs; none has been timed.
"""
import csv, hashlib, json, pathlib, random, statistics, datetime, sys
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parents[1]
TS = datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
OUT = ROOT / 'experiments' / f'bench_workloads_v2_fix1_{TS}'
OUT.mkdir(parents=True, exist_ok=False)  # unique dir, refuse overwrite

manifest = json.loads((ROOT / 'data_manifest.json').read_text(encoding='utf-8'))
sdir = pathlib.Path(manifest['manifest_path']).parent
rows = list(csv.DictReader((sdir / 'pixels.csv').open(encoding='utf-8')))

GEN_SEED = 4242
SHUFFLE_SEED = 90210
TEMPLATE_REVISIONS = 128          # fixed template length; arrival totals vary by slice initial counts
SLOT_POLICY_NOTE = ('entity slots index the present-ordered pixel list; patch 4 (NoData '
                    'edge) has the fewest present pixels (188) and sets the slot ceiling. '
                    'A slice with fewer present pixels than the slot index would record a '
                    'slot_shortfall event (pre-defined policy); none occurs for the used '
                    'patches.')

# ---------- shared abstract template (independent of patch/fanout/queries) ----------
t_rng = random.Random(GEN_SEED)
TEMPLATE = []
for k in range(TEMPLATE_REVISIONS):
    draw = t_rng.random()
    slot = t_rng.randrange(188)
    if draw < 0.30:
        TEMPLATE.append({'op': 'flip', 'entity_slot': slot, 'covered_param': t_rng.randrange(2)})
    elif draw < 0.55:
        TEMPLATE.append({'op': 'correct', 'entity_slot': slot})
    elif draw < 0.70:
        TEMPLATE.append({'op': 'retract', 'entity_slot': slot})
    elif draw < 0.90:
        TEMPLATE.append({'op': 'move', 'entity_slot': slot, 'pos_slot': t_rng.randrange(256)})
    else:
        TEMPLATE.append({'op': 'late', 'entity_slot': slot})
TEMPLATE_JSON = json.dumps(TEMPLATE, sort_keys=True, separators=(',', ':'))
TEMPLATE_SHA = hashlib.sha256(TEMPLATE_JSON.encode('utf-8')).hexdigest()
TEMPLATE_ID = 'template_v2_' + TEMPLATE_SHA[:16]


def core(patch):
    rs = [r for r in rows if int(r['patch']) == patch
          and (int(r['cell']) % 1024) // 32 < 16 and int(r['cell']) % 32 < 16]
    rs.sort(key=lambda r: int(r['cell']))
    return rs


def periodic_queries(universe, fanout):
    queries = {f'q{i:03}': [list(u) for j, u in enumerate(universe) if (j + i) % fanout != 0]
               for i in range(fanout)}
    queries['empty'] = []
    return queries, 'periodic'


def rectangle_queries(universe, rng, count, patch_base, min_h=4, max_h=10, min_w=4, max_w=12):
    side = 16
    queries = {}
    for i in range(count):
        h = rng.randint(min_h, max_h)
        w = rng.randint(min_w, max_w)
        r0 = rng.randint(0, side - h)
        c0 = rng.randint(0, side - w)
        members = [[patch_base + (r0 + dr) * 32 + (c0 + dc), 0]
                   for dr in range(h) for dc in range(w)]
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
        names = [q for q in queries if q != 'empty']
        masks = {q: {tuple(m) for m in queries[q]} for q in names}
        per = {}
        for q in names:
            rs_ = [m[0] // 32 for m in queries[q]]
            cs_ = [m[0] % 32 for m in queries[q]]
            per[q] = {'area': len(masks[q]), 'bbox_rows': [min(rs_), max(rs_)],
                      'bbox_cols': [min(cs_), max(cs_)]}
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
    patch_base = patch * 1024
    rng_q = random.Random(GEN_SEED + 777 + patch)
    if rect_count:
        queries, qmode = rectangle_queries(universe, rng_q, rect_count, patch_base)
    else:
        queries, qmode = periodic_queries(universe, fanout)

    present = [int(r['cell']) for r in rs if int(r['present'])]
    all_cells = [u[0] for u in universe]
    v_rng = random.Random(GEN_SEED + patch)  # per-slice value RNG (only slice-dependent randomness)

    events = []
    eff_obs = {}
    eff_claim = {}
    for r in rs:
        cell = int(r['cell'])
        events.append(dict(event_id=f'qa{cell}', kind='claim', entity_id=f'{cell}:{0}',
                           version=1, op='set', cell=cell, bucket=0, covered=int(r['accepted'])))
        eff_claim[cell] = dict(version=1, covered=int(r['accepted']))
        if int(r['present']):
            events.append(dict(event_id=f'obs{cell}', kind='obs', entity_id=str(cell), version=2,
                               op='upsert', cell=cell, bucket=0, value=int(r['red_dn'])))
            eff_obs[str(cell)] = dict(version=2, op='upsert', cell=cell, bucket=0, value=int(r['red_dn']))
    initial = len(events)

    late_used = set()
    requested = {}  # event_id -> template op (provenance)
    slot_shortfall = 0
    for k, t in enumerate(TEMPLATE):
        slot = t['entity_slot']
        if slot >= len(present):
            slot_shortfall += 1
            continue  # pre-defined policy: record shortfall, never resample
        cell = present[slot]
        entity = str(cell)
        cur = eff_obs.get(entity)
        cur_version = cur['version'] if cur else 0
        eid = f'r{k:03d}'
        requested[eid] = t['op']
        if t['op'] == 'flip':
            v = eff_claim[cell]['version'] + 1
            events.append(dict(event_id=eid, kind='claim', entity_id=f'{cell}:{0}', version=v,
                               op='set', cell=cell, bucket=0, covered=t['covered_param']))
            eff_claim[cell] = dict(version=v, covered=t['covered_param'])
        elif t['op'] == 'late' and cur is not None and cell not in late_used:
            events.append(dict(event_id=eid, kind='obs', entity_id=entity, version=1,
                               op='upsert', cell=cell, bucket=0, value=v_rng.randrange(-30, 31)))
            late_used.add(cell)
        elif t['op'] == 'move':
            dest = all_cells[t['pos_slot']]  # abstract position slot resolved per slice
            v = cur_version + 1
            val = v_rng.randrange(-30, 31)
            events.append(dict(event_id=eid, kind='obs', entity_id=entity, version=v,
                               op='upsert', cell=dest, bucket=0, value=val))
            eff_obs[entity] = dict(version=v, op='upsert', cell=dest, bucket=0, value=val)
        else:  # correct, retract, or late without a usable reserved version
            v = cur_version + 1
            if t['op'] == 'retract':
                events.append(dict(event_id=eid, kind='obs', entity_id=entity, version=v,
                                   op='retract', cell=cell, bucket=0, value=0))
                eff_obs[entity] = dict(version=v, op='retract', cell=cell, bucket=0, value=0)
            else:
                val = v_rng.randrange(-30, 31)
                events.append(dict(event_id=eid, kind='obs', entity_id=entity, version=v,
                                   op='upsert', cell=cell, bucket=0, value=val))
                eff_obs[entity] = dict(version=v, op='upsert', cell=cell, bucket=0, value=val)

    # structure fingerprint BEFORE shuffle (shared-template proof); shuffle preserves the
    # multiset but reorders it, so order-sensitive comparison must use the pre-shuffle form
    def structure_entries():
        base = min(c for c, _ in universe)
        local = {c: (c - base) for c, _ in universe}
        out = []
        for e in events:
            if e['event_id'].startswith(('qa', 'obs')):
                continue
            pos = local[e['cell']]
            ent = local[int(e['entity_id'].split(':')[0])] if e['kind'] == 'claim' \
                else local[int(e['entity_id'])]
            out.append((e['event_id'], e['kind'], ent, e['version'], e['op'], pos))
        return out

    structure_digest_pre = hashlib.sha256(json.dumps(
        structure_entries(), sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    structure_multiset_pre = sorted(map(repr, structure_entries()))
    events_pre_shuffle = list(events)
    if shuffle:
        random.Random(SHUFFLE_SEED + patch).shuffle(events)  # independent shuffle RNG
    assert sorted(map(repr, [
        (e['event_id'], e['kind'], e['version'], e['op']) for e in events])) == \
        sorted(map(repr, [(e['event_id'], e['kind'], e['version'], e['op'])
                          for e in events_pre_shuffle])), 'shuffle changed event content'

    # freeze-only-valid: unique obs (entity,version) and claim (cell,bucket,version)
    seen = set()
    for e in events:
        key = (e['kind'], e['entity_id'], e['version']) if e['kind'] == 'obs' \
            else (e['kind'], e['cell'], e['bucket'], e['version'])
        assert key not in seen, f'duplicate key: {key}'
        seen.add(key)

    return dict(universe=[list(u) for u in universe], queries=queries, events=events,
                requested=requested, slot_shortfall=slot_shortfall,
                structure_digest_pre=structure_digest_pre,
                stats=dict(arrivals=len(events), initial=initial,
                           synthetic=len(events) - initial, query_mode=qmode,
                           read_every=read_every, slot_shortfall=slot_shortfall,
                           template_id=TEMPLATE_ID,
                           **query_stats(queries, universe)))


# ---------- arrival-order classifier (shared module; see classify_v1_arrivals.py) ----------
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from classify_v1_arrivals import classify_arrival_order

# ---------- B0 oracle cross-check (independent criterion) ----------
sys.path.insert(0, str(ROOT / 'src'))
from engines import B0


def snapshot_digest(eng):
    return hashlib.sha256(json.dumps({k: list(v) for k, v in eng.read().items()},
                                     sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:16]


def crosscheck_b0(workload):
    db = OUT / '_b0_crosscheck.sqlite'
    if db.exists():
        db.unlink()
    eng = B0(db, workload['universe'], workload['queries'])
    digests = [snapshot_digest(eng)]
    for e in workload['events']:
        eng.update(e)
        digests.append(snapshot_digest(eng))
    eng.close()
    db.unlink()
    return digests


scenarios = {
    'qa_excluded_f4': build(0, 4, 1),
    'mixed_f4': build(3, 4, 1),
    'high_accept_f4': build(2, 4, 1),
    'high_accept_f32': build(2, 32, 1),
    'high_accept_f32_r16': build(2, 32, 16),
    'nodata_edge_shuffle': build(4, 4, 1, shuffle=True),
    'high_accept_rect_f8': build(2, 8, 1, rect_count=8),
}

# controlled-pair and shared-structure assertions
assert scenarios['high_accept_f32']['events'] == scenarios['high_accept_f32_r16']['events']
assert scenarios['high_accept_f32']['queries'] == scenarios['high_accept_f32_r16']['queries']

# shared template proof: the template op/version/kind sequence is identical across all
# slices (slots bind to each slice's own entities and positions, so concrete entity and
# position ids legitimately differ; values are per-slice by design)
struct_keys = ['qa_excluded_f4', 'mixed_f4', 'high_accept_f4', 'high_accept_f32',
               'high_accept_f32_r16', 'high_accept_rect_f8', 'nodata_edge_shuffle']


def template_level_sequence(w):
    """event_id -> (kind, op, version) for revision events, in event-id order."""
    return {e['event_id']: (e['kind'], e['op'], e['version'])
            for e in w['events'] if not e['event_id'].startswith(('qa', 'obs'))}


seq_ref = template_level_sequence(scenarios['qa_excluded_f4'])
for k in struct_keys[1:]:
    assert template_level_sequence(scenarios[k]) == seq_ref, \
        f'template-level sequence differs: {k}'
req_ref = scenarios['qa_excluded_f4']['requested']
for k in struct_keys[1:]:
    assert scenarios[k]['requested'] == req_ref, f'requested-op map differs: {k}'

files = {}
classification_summary = {}
for name, w in scenarios.items():
    records, summary = classify_arrival_order(w, w['requested'])
    b0_digests = crosscheck_b0(w)
    sim_digests = [b0_digests[0]] + [r['query_output_digest'] for r in records]
    assert b0_digests == sim_digests, f'B0 cross-check mismatch in {name}'
    assert all(r['admission_action'] == 'accepted' for r in records)
    p = OUT / f'{name}.json'
    doc = dict(universe=w['universe'], queries=w['queries'], events=w['events'],
               stats=w['stats'], requested_ops=w['requested'])
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
    cls_path = OUT / f'{name}.classification.jsonl'
    cls_path.write_text(
        '\n'.join(json.dumps(r, sort_keys=True, separators=(',', ':')) for r in records),
        encoding='utf-8')
    files[name] = {'bytes': p.stat().st_size,
                   'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
                   'stats': w['stats'],
                   'classification_jsonl': cls_path.name,
                   'classification_jsonl_sha256': hashlib.sha256(
                       cls_path.read_bytes()).hexdigest(),
                   'b0_crosscheck': 'per-arrival output digests identical to B0 oracle'}
    classification_summary[name] = summary

(OUT / 'manifest.json').write_text(json.dumps({
    'protocol': 'BENCH_WORKLOADS_V2_GENERATOR_FIX1',
    'created_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'created_plus0800': datetime.datetime.now(datetime.timezone.utc)
                       .astimezone(datetime.timezone(datetime.timedelta(hours=8))).isoformat(),
    'generator_sha256': hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest(),
    'template': {'id': TEMPLATE_ID, 'sha256': TEMPLATE_SHA, 'revisions': TEMPLATE_REVISIONS,
                 'slot_ceiling': 188, 'slot_policy': SLOT_POLICY_NOTE,
                 'seed_note': 'template RNG seed depends only on GEN_SEED; independent of '
                              'patch, fanout, and query layout'},
    'gen_seed': GEN_SEED, 'shuffle_seed': SHUFFLE_SEED,
    'classification': {'method': 'exact V1 semantics replay in final frozen arrival order',
                       'dimensions': ['admission_action', 'version_effective', 'raw_state_change',
                                      'position_change', 'gated_contribution_change',
                                      'query_output_change'],
                       'note': 'dimensions are reported separately; not merged into one '
                               'effect number; init/revision labels follow provenance '
                               '(event_id prefix), not shuffled position',
                       'summary': classification_summary},
    'b0_crosscheck': 'per-arrival predicted output digests verified against the B0 contract '
                     'oracle for every scenario',
    'status': 'FROZEN_FOR_FUTURE_RUNS_NOT_YET_TIMED',
    'v1_files_unchanged': 'experiments/bench_workloads_v1 remains the only timed workload set',
    'controlled_pairs': ['high_accept_f32 == high_accept_f32_r16 (events+queries, asserted)'],
    'shared_structure_assertion': 'template-level sequences (event_id -> kind/op/version) and '
                                  'requested-op maps identical across all seven scenarios '
                                  '(asserted); concrete entity/position bindings follow each '
                                  "slice's slot policy and values are per-slice by design",
    'template_level_sequence_sha256': hashlib.sha256(json.dumps(
        seq_ref, sort_keys=True, separators=(',', ':')).encode()).hexdigest(),
    'files': files,
}, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({k: {'arrivals': v['stats']['arrivals'],
                      'summary': classification_summary[k]} for k, v in files.items()}, indent=1))
