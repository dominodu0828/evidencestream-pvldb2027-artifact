"""Deterministic synthetic scale workload generator for the V3 preregistration.

This is not an experiment runner. Generated inputs are synthetic descendants of a
frozen HLS-derived template and must pass separate V3 exact-boundary coverage.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter
from pathlib import Path

from engines import config as validate_config, validate as validate_event
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "experiments/plans/b2_alignment_scale_v3_20261124_r2/plan.json"
TEMPLATE = ROOT / "experiments/bench_workloads_v2_fix1_20261121_233227_178949/high_accept_f32.json"


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def grid(width: int, height: int | None = None):
    height = width if height is None else height
    return [(x, y) for y in range(height) for x in range(width)]


def rectangles(universe: list[tuple[int, int]], count: int, area: int, seed: int):
    # Use continuous square rectangles (or the closest integer rectangle) placed
    # deterministically over a square grid, with controlled overlap.
    rng = random.Random(seed)
    side = max(1, int(round(area ** 0.5)))
    width = side
    height = max(1, area // width)
    cells = set(universe)
    max_x = max(x for x, _ in universe) + 1
    max_y = max(y for _, y in universe) + 1
    q = {}
    for i in range(count):
        # Stratified anchor layout, with seeded jitter bounded by one rectangle.
        base_x = (i * width) % max(1, max_x - width + 1)
        base_y = ((i // max(1, max_x // width)) * height) % max(1, max_y - height + 1)
        max_anchor_x = max(0, max_x - width)
        max_anchor_y = max(0, max_y - height)
        jx = rng.randrange(max(1, min(width, max_anchor_x + 1)))
        jy = rng.randrange(max(1, min(height, max_anchor_y + 1)))
        x0 = min(max_anchor_x, base_x + jx)
        y0 = min(max_anchor_y, base_y + jy)
        members = {(x, y) for y in range(y0, min(max_y, y0 + height))
                          for x in range(x0, min(max_x, x0 + width))}
        members &= cells
        if len(members) != min(area, len(universe)):
            raise ValueError(f"rectangle {i} realized {len(members)} cells; expected {min(area, len(universe))}")
        q[f"q{i:03d}"] = sorted(members)
    q["q_empty"] = []
    return q


def _make_base(workload_id: str, catalog: dict[str, Any], template: dict[str, Any]):
    n_cells = int(catalog["universe_pairs"])
    width = int(round(n_cells ** 0.5))
    height = (n_cells + width - 1) // width
    universe = grid(width, height)[:n_cells]
    query_count = int(catalog["nonempty_queries"])
    queries = rectangles(universe, query_count, int(catalog["query_area_cells"]), int(catalog["query_seed"]))
    # Initial live observations are derived deterministically from the template's
    # value and quality pattern, with explicit cell/entity mapping.
    source_obs = [e for e in template["events"] if e["kind"] == "obs" and e["op"] == "upsert"]
    rng = random.Random(int(catalog["value_seed"]))
    h = int(catalog["live_entities"])
    initial_events = []
    density = int(catalog.get("entities_per_cell", 1))
    if h != n_cells * density:
        raise ValueError(f"live entity target {h} must equal universe size × entities_per_cell ({n_cells}×{density})")
    for i in range(h):
        src = source_obs[i % len(source_obs)]
        cell = universe[i // density]
        value = int(src["value"])
        if i >= len(source_obs):
            value = max(-10**9, min(10**9, value + rng.randint(-3, 3)))
        initial_events.append({"event_id":f"init-obs-{i:08d}","kind":"obs","entity_id":f"entity-{i:08d}",
                               "version":1000000,"op":"upsert","cell":cell[0],"bucket":cell[1],"value":value})
    # Add exactly one preload claim per universe key, independently of the
    # observation multiplicity so density d>1 does not create duplicate claims.
    for i, cell in enumerate(universe):
        initial_events.append({"event_id":f"init-claim-{i:08d}","kind":"claim","entity_id":f"cell-{cell[0]}-{cell[1]}",
                               "version":1000000,"op":"set","cell":cell[0],"bucket":cell[1],"covered":1})
    # A query workload condition must isolate fanout: preserve its declared
    # mean number of queried cells per non-empty query after rectangle placement.
    return universe, queries, initial_events


def _pad_history(history, target, universe, seed):
    if target < len(history):
        raise ValueError("preload target is smaller than live state")
    base = list(history)
    for i in range(target - len(base)):
        latest = base[i % len(base)]
        version = i // len(base) + 1
        if version >= latest["version"]:
            raise ValueError("masked history exhausted reserved old-version range")
        old = dict(latest, event_id=f"history-old-{i:08d}", version=version)
        if old["kind"] == "obs":
            old.update(op="retract", value=0)
        else:
            old["covered"] = 1 - latest["covered"]
        history.append(old)
    return history


def _timed_events(workload_id, universe, live_entities, count, template, *,
                  used_obs_versions=None, used_claim_versions=None):
    # Abstract slots, operations, and values share one fixed template across axes.
    # A separate RNG permutes the completed event list; history lengths do not
    # enter the version schedule, IDs, or position/value draws.
    slots = random.Random(4242)
    values = random.Random(90210)
    source = [e for e in template["events"] if e["kind"] == "obs" and e["op"] == "upsert"]
    density = live_entities // len(universe)
    latest = {}
    covered = {}
    events = []
    for i in range(count):
        entity_index = slots.getrandbits(32) % live_entities
        target = universe[slots.getrandbits(32) % len(universe)]
        draw = slots.randrange(100)
        operation = "flip" if draw < 30 else "correct" if draw < 55 else "retract" if draw < 70 else "move" if draw < 90 else "late"
        entity = f"entity-{entity_index:08d}"
        previous = latest.get(entity)
        prior_cell = (previous["cell"], previous["bucket"]) if previous else universe[entity_index // density]
        version = 500000 + i if operation == "late" else 1000001 + i
        value = int(source[i % len(source)]["value"]) + values.randint(-3, 3)
        value = max(-10**9, min(10**9, value))
        if operation == "flip":
            event = {"event_id":f"timed-{i:08d}","kind":"claim", "entity_id":f"cell-{target[0]}-{target[1]}",
                     "version":version,"op":"set","cell":target[0],"bucket":target[1],"covered":1-covered.get(target,1)}
            covered[target] = event["covered"]
        else:
            cell = target if operation == "move" else prior_cell
            event = {"event_id":f"timed-{i:08d}","kind":"obs","entity_id":entity,"version":version,
                     "op":"retract" if operation == "retract" else "upsert", "cell":cell[0],"bucket":cell[1],
                     "value":0 if operation == "retract" else value}
            if operation != "late": latest[entity] = event
        event["_requested"] = operation
        events.append(event)
    random.Random(271828).shuffle(events)
    return events


def _effect_stats(preload, timed, queries):
    obs, claims, raw = {}, {}, {}
    reverse = {}
    for q, members in queries.items():
        for key in members: reverse.setdefault(tuple(key), []).append(q)
    counts = Counter()
    weighted = []
    def gated(key):
        n,s = raw.get(key,(0,0))
        return (n,s,1) if n and claims.get(key,{}).get("covered") else (0,0,0)
    def adjust(e, sign):
        if e and e["op"] == "upsert":
            key=(e["cell"],e["bucket"]); n,s=raw.get(key,(0,0))
            raw[key]=(n+sign,s+sign*e["value"])
    for index,event in enumerate(preload+timed):
        online = index >= len(preload)
        key=(event["cell"],event["bucket"])
        previous=obs.get(event["entity_id"]) if event["kind"]=="obs" else claims.get(key)
        touched={key}
        if previous and event["kind"]=="obs": touched.add((previous["cell"],previous["bucket"]))
        before={k:gated(k) for k in touched}
        effective=previous is None or event["version"]>previous["version"]
        if effective:
            if event["kind"]=="obs":
                adjust(previous,-1); adjust(event,1); obs[event["entity_id"]]=event
            else: claims[key]=event
        if not online: continue
        operation=event.pop("_requested")
        counts["requested_"+operation]+=1
        counts["version_effective"]+=effective
        if not effective: counts["late_accepted_no_effect"]+=1
        raw_fields=("op","cell","bucket","value") if event["kind"]=="obs" else ("covered",)
        changed=effective and (previous is None or any(previous.get(k)!=event.get(k) for k in raw_fields))
        counts["raw_state_change"]+=changed
        counts["position_change"]+=bool(effective and previous and event["kind"]=="obs" and (previous["cell"],previous["bucket"])!=key)
        if operation=="move" and previous and (previous["cell"],previous["bucket"])==key: counts["move_same_cell_noop"]+=1
        if operation=="flip" and effective and not changed: counts["flip_noop"]+=1
        deltas={}
        gated_changed=False
        for k in touched:
            after=gated(k); diff=tuple(a-b for a,b in zip(after,before[k]))
            gated_changed |= any(diff)
            for q in reverse.get(k,[]):
                prior=deltas.get(q,(0,0,0)); deltas[q]=tuple(a+b for a,b in zip(prior,diff))
        counts["gated_contribution_change"]+=gated_changed
        counts["query_output_change"]+=any(any(v) for v in deltas.values())
        weighted.append(len({q for k in touched for q in reverse.get(k,[])}) if effective else 0)
    return dict(counts), {'mean':sum(weighted)/len(weighted),'max':max(weighted),
                         'p95':sorted(weighted)[(95*len(weighted)+99)//100-1]}


def generate(workload_id: str, plan: dict[str, Any], template: dict[str, Any]) -> dict[str, Any]:
    catalog = plan["workload_catalog"][workload_id]
    if catalog["status"] != "NOT_GENERATED":
        raise ValueError(f"workload {workload_id} is not a new synthetic scale workload")
    universe, queries, preload = _make_base(workload_id, catalog, template)
    preload = _pad_history(preload, int(catalog["preload_events"]), universe, int(catalog["template_seed"]))
    used_obs_versions: dict[str, set[int]] = {}
    used_claim_versions: dict[tuple[int, int], set[int]] = {}
    for event in preload:
        if event["kind"] == "obs":
            used_obs_versions.setdefault(event["entity_id"], set()).add(event["version"])
        else:
            key = (event["cell"], event["bucket"])
            used_claim_versions.setdefault(key, set()).add(event["version"])
    timed = _timed_events(workload_id, universe, int(catalog["live_entities"]), int(catalog["timed_events"]), template,
                          used_obs_versions=used_obs_versions, used_claim_versions=used_claim_versions)
    requested = {e['event_id']:e['_requested'] for e in timed}
    effects, weighted_fanout = _effect_stats(preload, timed, queries)
    # Verify exact schema, semantic key/version uniqueness, target cardinalities,
    # and online events that do not alias preload versions before returning data.
    universe_set, _ = validate_config(universe, queries)
    all_events = preload + timed
    ids = set()
    obs_keys = set()
    claim_keys = set()
    for event in all_events:
        validate_event(event, universe_set)
        if event["event_id"] in ids:
            raise ValueError(f"duplicate event_id: {event['event_id']}")
        ids.add(event["event_id"])
        if event["kind"] == "obs":
            key = (event["entity_id"], event["version"])
            if key in obs_keys:
                raise ValueError(f"duplicate observation key/version: {key}")
            obs_keys.add(key)
        else:
            key = (event["cell"], event["bucket"], event["version"])
            if key in claim_keys:
                raise ValueError(f"duplicate claim key/version: {key}")
            claim_keys.add(key)
    if len(preload) != int(catalog["preload_events"]) or len(timed) != int(catalog["timed_events"]):
        raise ValueError("generated event counts do not match catalog")
    # Store requested semantic effects separately from event payloads. The exact
    # realized effect classifier is recomputed by the V3 coverage validator.
    observed_query_areas = [len(members) for q, members in queries.items() if q != "q_empty"]
    final_obs = {}
    final_claims = {}
    for event in preload:
        if event["kind"] == "obs":
            old = final_obs.get(event["entity_id"])
            if old is None or event["version"] > old["version"]:
                final_obs[event["entity_id"]] = event
        else:
            key = (event["cell"], event["bucket"])
            old = final_claims.get(key)
            if old is None or event["version"] > old["version"]:
                final_claims[key] = event
    live_entities_by_cell = Counter((e["cell"], e["bucket"]) for e in final_obs.values() if e["op"] == "upsert")
    if len(final_obs) != int(catalog["live_entities"]):
        raise ValueError(f"realized live entity count {len(final_obs)} differs from catalog {catalog['live_entities']}")
    if len(final_claims) != len(universe):
        raise ValueError("realized preload claim key count does not cover the universe")
    if "density" in catalog.get("axis_membership", []):
        target = int(catalog["entities_per_cell"])
        if not live_entities_by_cell or min(live_entities_by_cell.values()) != target or max(live_entities_by_cell.values()) != target:
            raise ValueError("realized preload entities_per_cell differs from the density catalog")
    if "fanout" in catalog.get("axis_membership", []):
        expected_area = int(catalog["query_area_cells"])
        if not observed_query_areas or set(observed_query_areas) != {expected_area}:
            raise ValueError("realized per-query cell area differs from the fanout catalog")
        if sum(observed_query_areas) / len(universe) != float(catalog["nominal_mean_fanout"]):
            raise ValueError("realized aggregate query memberships per universe cell differs from fanout catalog")
    memberships = [set(map(tuple,m)) for m in queries.values() if m]
    fanout = Counter(k for members in memberships for k in members)
    ordered_fanout = sorted(fanout.get(k,0) for k in universe)
    jaccard = [len(a&b)/len(a|b) for i,a in enumerate(memberships) for b in memberships[i+1:]]
    geometry = {q:{'bbox':[min(x for x,y in m),min(y for x,y in m),max(x for x,y in m),max(y for x,y in m)],
                   'area':len(m)} for q,m in queries.items() if m}
    for q,g in geometry.items():
        x0,y0,x1,y1=g['bbox']
        if set(map(tuple,queries[q])) != {(x,y) for x in range(x0,x1+1) for y in range(y0,y1+1)}:
            raise ValueError('non-rectangular query geometry')
    stats = {"provenance":catalog["provenance"],"axis_membership":catalog["axis_membership"],
             'effects':effects, 'event_weighted_effective_query_fanout':weighted_fanout,
             'geometry':geometry,'pairwise_jaccard_min':min(jaccard),'pairwise_jaccard_max':max(jaccard),
             'duplicate_rectangles':len(memberships)-len({frozenset(m) for m in memberships}),
             'fanout_p95':ordered_fanout[(95*len(ordered_fanout)+99)//100-1],'fanout_max':max(ordered_fanout),
             'preload_latest_state_sha256':sha(canonical_bytes([sorted(final_obs.items()),sorted(final_claims.items())])),
             'online_events_sha256':sha(canonical_bytes(timed)),
             "universe_pairs":len(universe),             "live_entities":len(final_obs),
             "entities_per_cell_target":catalog.get("entities_per_cell", 1),
             "live_observation_rows":sum(live_entities_by_cell.values()),
             "live_entities_per_cell_mean":sum(live_entities_by_cell.values()) / len(universe),
             "live_entities_per_cell_min":min(live_entities_by_cell.values()),
             "live_entities_per_cell_max":max(live_entities_by_cell.values()),
             "occupied_cells":len(live_entities_by_cell),
             "preload_events":len(preload),"timed_events":len(timed),
             "nonempty_queries":len(observed_query_areas),"total_queries":len(queries),
             "query_area_cells_target":catalog["query_area_cells"],
             "query_area_cells_min":min(observed_query_areas),"query_area_cells_max":max(observed_query_areas),
             "query_area_cells_mean":sum(observed_query_areas) / len(observed_query_areas),
             "effective_mean_query_fanout":sum(observed_query_areas) / len(universe),
             "preload_final_claim_covered_cells":sum(1 for e in final_claims.values() if e["covered"] == 1),
             "preload_final_active_observation_entities":sum(1 for e in final_obs.values() if e["op"] == "upsert"),
             "preload_final_claim_cells":len(final_claims),
             "template_input_sha256":sha(TEMPLATE.read_bytes()),"plan_id":plan.get("plan_id")}
    return {"universe":[list(k) for k in universe],"queries":{q:[list(k) for k in ms] for q,ms in sorted(queries.items())},
            "preload_events":preload,"events":timed,"stats":stats,'requested_operations_by_event_id':requested}


def generate_all(out_dir: Path):
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=False)
    manifest = {"schema":"EVIDENCESTREAM_SCALE_INPUT_MANIFEST_V3","status":"GENERATED_NOT_COVERED",
                "provenance":"SYNTHETIC_SCALE_FROM_HLS_TEMPLATE","workloads":{}}
    paired_history = []
    for workload_id, spec in plan["workload_catalog"].items():
        if spec.get("status") != "NOT_GENERATED":
            continue
        value = generate(workload_id, plan, template)
        if workload_id == 'state_u4096' or workload_id.startswith('history_'):
            paired_history.append((value['stats']['preload_latest_state_sha256'],value['stats']['online_events_sha256'],sha(canonical_bytes(value['queries']))))
        data = canonical_bytes(value) + b"\n"
        path = out_dir / f"{workload_id}.json"
        if path.exists():
            raise FileExistsError(f"refusing to overwrite frozen/generated scale input: {path}")
        path.write_bytes(data)
        manifest["workloads"][workload_id] = {"path":path.name,"bytes":len(data),"sha256":sha(data),
            "universe_pairs":len(value["universe"]),"live_entities":value["stats"]["live_entities"],
            "preload_events":len(value["preload_events"]),"timed_events":len(value["events"]),
            "query_count":len(value["queries"]),"status":"GENERATED_NOT_COVERED"}
    if len(paired_history)!=3 or len(set(paired_history))!=1:
        raise ValueError('history axis must share exact latest state, queries, and online bytes')
    manifest['history_axis_pairing']='PASS'
    manifest['generator_sha256']=sha(Path(__file__).read_bytes())
    manifest_bytes = canonical_bytes(manifest) + b"\n"
    manifest_path = out_dir / "scale_inputs_manifest.json"
    if manifest_path.exists():
        raise FileExistsError(f"refusing to overwrite manifest: {manifest_path}")
    manifest_path.write_bytes(manifest_bytes)
    print(json.dumps({"status":manifest["status"],"workloads":len(manifest["workloads"]),
                      "manifest":str(manifest_path)},indent=2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output-dir", type=Path, required=True)
    args = ap.parse_args()
    generate_all(args.output_dir)

if __name__ == "__main__":
    main()
