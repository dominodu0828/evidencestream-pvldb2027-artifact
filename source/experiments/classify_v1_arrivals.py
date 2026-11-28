"""Exact V1-semantics arrival classifier — single source of truth.

Used by experiments/gen_bench_workloads_v2.py and the 2026-11-22 reclassification
of the frozen fix1 inputs. Field contract (fixed per 07_生成器fix1复核与分类器收尾_20261122.md):

- version_effective: the event replaces the key's effective record (no prior or
  strictly higher version).
- raw_state_change: any AFFECTED pair's ungated (n,s) differs before vs after
  (affected = obs old effective position + new event position; claim's own pair).
  A same-cell same-value version bump therefore yields False.
- gated_contribution_change: any affected pair's g(k)=(v*n, v*s, v) differs
  before vs after. Never inferred from query output.
- position_change (option 1, fixed): old/new effective position = the pair of the
  current upsert record, else null; True iff version_effective and old != new for
  obs events. Insertion (null->pair), retraction (pair->null), tombstone restore
  (null->pair) and moves are changes; same-cell version bumps are not.
- query_output_change: the complete query-output snapshot differs (validated
  against the B0 oracle separately; it validates ONLY this field).
"""
import hashlib, json
from collections import defaultdict


def classify_arrival_order(workload, requested):
    universe = [tuple(u) for u in workload['universe']]
    queries = {q: {tuple(m) for m in members} for q, members in workload['queries'].items()}
    eff_obs = {}
    eff_claim = {}
    raw = {u: [0, 0] for u in universe}

    def gated(cell):
        n, s = raw[cell]
        c = eff_claim.get(cell)
        return (n, s, 1) if (c and c['covered'] == 1 and n > 0) else (0, 0, 0)

    def query_state():
        acc = {}
        for q, members in queries.items():
            N = S = C = 0
            for m in members:
                g = gated(m)
                N += g[0]; S += g[1]; C += g[2]
            d = len(members)
            acc[q] = [N, S, C, d, (C / d if d else None)]
        return acc

    q_prev = query_state()
    records = []
    for arrival, e in enumerate(workload['events'], 1):
        requested_op = ('init_claim' if e['kind'] == 'claim' and e['event_id'].startswith('qa')
                        else 'init_obs' if e['kind'] == 'obs' and e['event_id'].startswith('obs')
                        else requested.get(e['event_id'], 'unknown'))
        cell = (e['cell'], e['bucket'])
        prior = None
        if e['kind'] == 'claim':
            prior = eff_claim.get(cell)
            version_effective = prior is None or e['version'] > prior['version']
            affected = {cell}
            old_position = None
        else:
            prior = eff_obs.get(e['entity_id'])
            version_effective = prior is None or e['version'] > prior['version']
            old_position = (prior['cell'], prior['bucket']) if (
                prior is not None and prior['op'] == 'upsert') else None
            affected = {cell}
            if version_effective and prior is not None and prior['op'] == 'upsert':
                affected.add((prior['cell'], prior['bucket']))
        raw_before = {k: tuple(raw[k]) for k in affected}
        g_before = {k: gated(k) for k in affected}
        if version_effective:
            if e['kind'] == 'claim':
                eff_claim[cell] = dict(version=e['version'], covered=e['covered'])
            else:
                if prior is not None and prior['op'] == 'upsert':
                    raw[(prior['cell'], prior['bucket'])][0] -= 1
                    raw[(prior['cell'], prior['bucket'])][1] -= prior['value']
                if e['op'] == 'upsert':
                    raw[cell][0] += 1
                    raw[cell][1] += e['value']
                eff_obs[e['entity_id']] = dict(version=e['version'], op=e['op'],
                                               cell=e['cell'], bucket=e['bucket'],
                                               value=e['value'])
        raw_after = {k: tuple(raw[k]) for k in affected}
        g_after = {k: gated(k) for k in affected}
        raw_change = any(raw_after[k] != raw_before[k] for k in affected)
        gated_change = any(g_after[k] != g_before[k] for k in affected)
        new_position = (cell if e['kind'] == 'obs' and version_effective
                        and e['op'] == 'upsert' else None)
        position_change = bool(e['kind'] == 'obs' and version_effective
                               and old_position != new_position)
        q_after = query_state()
        query_output_change = any(q_after[q] != q_prev[q] for q in q_after)
        q_prev = q_after
        records.append(dict(
            arrival_index=arrival, event_id=e['event_id'], kind=e['kind'],
            requested_op=requested_op,
            admission_action='accepted',
            version_effective=bool(version_effective),
            raw_state_change=bool(raw_change),
            position_change=position_change,
            gated_contribution_change=bool(gated_change),
            query_output_change=bool(query_output_change),
            affected_pairs=sorted([list(k) for k in affected]),
            query_output_digest=hashlib.sha256(json.dumps(
                q_after, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:16],
        ))
    summary = defaultdict(int)
    for r in records:
        summary[f"{r['requested_op']}|ver={r['version_effective']}|raw={r['raw_state_change']}|"
                f"pos={r['position_change']}|gated={r['gated_contribution_change']}|"
                f"out={r['query_output_change']}"] += 1
    return records, dict(sorted(summary.items()))
