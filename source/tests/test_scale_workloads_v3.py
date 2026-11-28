"""In-memory validation for all preregistered synthetic scale workloads."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "experiments")]

from gen_scale_workloads_v3 import generate
from engines import config, validate

PLAN = ROOT / "experiments/plans/b2_alignment_scale_v3_20261124_r2/plan.json"
TEMPLATE = ROOT / "experiments/bench_workloads_v2_fix1_20261121_233227_178949/high_accept_f32.json"


class ScaleWorkloadsV3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = json.loads(PLAN.read_text(encoding="utf-8"))
        cls.template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
        cls.workload_ids = [k for k, v in cls.plan["workload_catalog"].items()
                            if v.get("status") == "NOT_GENERATED"]

    def test_all_planned_inputs_validate_without_writing_files(self):
        self.assertEqual(len(self.workload_ids), 11)
        history_pairs=[]
        for workload_id in self.workload_ids:
            with self.subTest(workload=workload_id):
                spec = self.plan["workload_catalog"][workload_id]
                workload = generate(workload_id, self.plan, self.template)
                if workload_id=='state_u4096' or workload_id.startswith('history_'):
                    history_pairs.append((workload['stats']['preload_latest_state_sha256'],
                                          workload['stats']['online_events_sha256'],workload['queries']))
                self.assertEqual(sum(v for k,v in workload['stats']['effects'].items() if k.startswith('requested_')),8192)
                universe, queries = config(workload["universe"], workload["queries"])
                for members in queries.values():
                    if not members: continue
                    x0=min(x for x,y in members); x1=max(x for x,y in members)
                    y0=min(y for x,y in members); y1=max(y for x,y in members)
                    self.assertEqual(set(members),{(x,y) for x in range(x0,x1+1) for y in range(y0,y1+1)})
                self.assertEqual(len(workload["preload_events"]), spec["preload_events"])
                self.assertEqual(len(workload["events"]), spec["timed_events"])
                self.assertEqual(len(universe), spec["universe_pairs"])
                seen_ids = set()
                obs_keys = set()
                claim_keys = set()
                latest_obs = {}
                latest_claim = {}
                for event in workload["preload_events"] + workload["events"]:
                    validate(event, universe)
                    self.assertNotIn(event["event_id"], seen_ids)
                    seen_ids.add(event["event_id"])
                    if event["kind"] == "obs":
                        key = (event["entity_id"], event["version"])
                        self.assertNotIn(key, obs_keys)
                        obs_keys.add(key)
                        previous = latest_obs.get(event["entity_id"])
                        if previous is None or event["version"] > previous["version"]:
                            latest_obs[event["entity_id"]] = event
                    else:
                        key = (event["cell"], event["bucket"], event["version"])
                        self.assertNotIn(key, claim_keys)
                        claim_keys.add(key)
                        cell = (event["cell"], event["bucket"])
                        previous = latest_claim.get(cell)
                        if previous is None or event["version"] > previous["version"]:
                            latest_claim[cell] = event
                self.assertEqual(len(latest_obs), spec["live_entities"])
                self.assertEqual(len(latest_claim), len(universe))
                # Realized state density is the number of distinct live entities
                # per universe cell, not the requested catalog label.
                self.assertAlmostEqual(len(latest_obs) / len(universe), spec["live_entities"] / spec["universe_pairs"])
                final_active = {}
                final_claim = {}
                for event in workload["preload_events"]:
                    if event["kind"] == "obs":
                        old = final_active.get(event["entity_id"])
                        if old is None or event["version"] > old["version"]:
                            final_active[event["entity_id"]] = event
                    else:
                        key = (event["cell"], event["bucket"])
                        old = final_claim.get(key)
                        if old is None or event["version"] > old["version"]:
                            final_claim[key] = event
                live_by_cell = {}
                for event in final_active.values():
                    if event["op"] == "upsert":
                        cell = (event["cell"], event["bucket"])
                        live_by_cell[cell] = live_by_cell.get(cell, 0) + 1
                self.assertEqual(len(final_active), spec["live_entities"])
                self.assertEqual(len(final_claim), len(universe))
                if "fanout" in spec["axis_membership"]:
                    areas = [len(members) for q, members in queries.items() if q != "q_empty"]
                    self.assertEqual(len(areas), spec["nonempty_queries"])
                    self.assertEqual(sum(areas) / len(areas), spec["query_area_cells"])
                    self.assertEqual(set(areas), {spec["query_area_cells"]})
                    expected_fanout = spec["nominal_mean_fanout"]
                    actual_fanout = sum(areas) / len(universe)
                    self.assertAlmostEqual(actual_fanout, expected_fanout)
                if "density" in spec["axis_membership"]:
                    observed_density = sum(live_by_cell.values()) / len(universe)
                    self.assertAlmostEqual(observed_density, spec["live_entities"] / spec["universe_pairs"])
                    # Each density workload advertises exactly 1/4/16 live
                    # entities per cell in its catalog name/parameters.
                    density_id = workload_id.rsplit("_d", 1)[-1]
                    self.assertEqual(observed_density, float(density_id))
                    self.assertEqual(len(live_by_cell), len(universe))
                    self.assertEqual(min(live_by_cell.values()), float(density_id))
                    self.assertEqual(max(live_by_cell.values()), float(density_id))
                    self.assertEqual(workload["stats"]["entities_per_cell_target"], float(density_id))
                if "history" in spec["axis_membership"]:
                    self.assertGreaterEqual(len(workload["preload_events"]), spec["preload_events"])
                    self.assertEqual(len(workload["preload_events"]), spec["preload_events"])
                self.assertEqual(workload["stats"]["provenance"], "SYNTHETIC_SCALE_FROM_HLS_TEMPLATE")
        self.assertEqual(len(history_pairs),3)
        self.assertTrue(all(row==history_pairs[0] for row in history_pairs))


if __name__ == "__main__":
    unittest.main(verbosity=2)
