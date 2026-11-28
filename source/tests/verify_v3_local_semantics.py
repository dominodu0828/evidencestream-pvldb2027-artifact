"""Non-timed full-prefix semantics regression against fixture expectations and V1 B0."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from common_durable_log_v3 import CommonDurableLogV3, canonical
from engines import B0
from method_adapters_v3 import METHODS_V3
from feldera_batch_adapter_v3 import FelderaBatchAdapterV3
from feldera_http_transport_v3 import FelderaHTTPTransportV3

STATUS = {"durable": "accepted", "replay": "replay", "rejected": "rejected"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def regression_inputs():
    """Select the preregistered six fixtures and V1 + corrected V2 inputs.

    Historical, superseded V2 directories remain present but are not silently
    substituted for the corrected frozen inputs.
    """
    specs = [
        ('b2_fixtures_v1', 'fixtures', 6, '2e91d626aa2bc443bdac548eabd86a0d98d9d0c475906eda3fd57d7aba3cf5d9'),
        ('bench_workloads_v1', 'files', 6, 'f5797a8564933479ee9364f56cb707a7587d00342d162131dd476b38162ac12e'),
        ('bench_workloads_v2_fix1_20261121_233227_178949', 'files', 7, 'c85af0d09afe291837b1110bc9a9f4be845f44dd20ef03ba94e6db01b5034711'),
    ]
    groups = []
    for directory, key, count, expected in specs:
        root = ROOT/'experiments'/directory
        data = (root/'manifest.json').read_bytes()
        if sha(data) != expected:
            raise RuntimeError(f'regression manifest hash mismatch: {directory}')
        entries = json.loads(data)[key]
        if len(entries) != count:
            raise RuntimeError(f'regression manifest count mismatch: {directory}')
        paths = []
        for name, entry in sorted(entries.items()):
            path = root/(name+'.json')
            data = path.read_bytes()
            if len(data) != entry['bytes'] or sha(data) != entry['sha256']:
                raise RuntimeError(f'regression input hash mismatch: {path}')
            paths.append(path)
        groups.append(paths)
    return groups[0], groups[1]+groups[2]


def open_b2(path, universe, queries, runtime, *, existing=False, recovery_batch_size=1):
    log = CommonDurableLogV3(path, universe, queries, expected_existing=existing)
    try:
        transport = FelderaHTTPTransportV3(log, base_url=runtime["base_url"],
            pipeline=runtime["name"], pipeline_id=runtime["id"], lease_dir=Path(runtime["lease_dir"]))
        return FelderaBatchAdapterV3(log, transport, recovery_batch_size=recovery_batch_size)
    except BaseException:
        log.close()
        raise


def verify(path, root, fixture, runtime=None):
    data = path.read_bytes()
    workload = json.loads(data)
    universe, queries = workload["universe"], workload["queries"]
    dest = root / path.parent.name / path.stem
    dest.mkdir(parents=True)
    adapters = {name: cls(CommonDurableLogV3(dest / f"{name}.sqlite", universe, queries))
                for name, cls in METHODS_V3.items()}
    if runtime is not None:
        adapters["B2_feldera"] = open_b2(dest / "B2_feldera.sqlite", universe, queries, runtime)
    reference = B0(dest / "oracle.sqlite", universe, queries)
    count = 0
    try:
        with (dest / "outputs.jsonl").open("x", encoding="utf-8") as stream:
            for index, event in enumerate([None, *workload["events"]]):
                accepted = reference.update(event) if event is not None and not fixture else False
                expected_action = None if event is None else ("accepted" if accepted else "rejected")
                count += int(accepted)
                expected = reference.read()
                if fixture:
                    row = workload["expected"][index]
                    expected_action, expected, count = row["action"], row["outputs"], row["accepted_log_count"]
                    if expected_action == "initial":
                        expected_action = None
                stream.write(canonical({"arrival":index, "method":"oracle", "output":expected,
                                        "action":expected_action, "count":count}) + "\n")
                for name, adapter in adapters.items():
                    receipt = adapter.apply_batch([event], batch_id=str(index), first_arrival_index=index) if index else None
                    action = STATUS[receipt["decisions"][0]["status"]] if receipt else None
                    actual = adapter.read()
                    actual_count = adapter.log.count()
                    stream.write(canonical({"arrival":index, "method":name, "output":actual,
                                            "action":action, "count":actual_count, "batch":receipt}) + "\n")
                    actions_match = action == expected_action or (
                        not fixture and action == "replay" and expected_action == "rejected")
                    if not actions_match or canonical(actual) != canonical(expected) or actual_count != count:
                        raise AssertionError((str(path), index, name, action, expected_action, actual_count, count))
        for name in adapters.copy():
            adapters.pop(name).close()
            if name == "B2_feldera":
                reopened = open_b2(dest / "B2_feldera.sqlite", universe, queries, runtime, existing=True)
            else:
                reopened = METHODS_V3[name](CommonDurableLogV3(dest / f"{name}.sqlite", universe, queries,
                                                              expected_existing=True))
            try:
                output = reopened.recover()
                if canonical(output) != canonical(expected):
                    raise AssertionError((str(path), name, "recovery"))
                (dest / f"{name}-recovery.json").write_text(canonical(output) + "\n", encoding="utf-8")
            finally:
                reopened.close()
        return {"input":str(path.relative_to(ROOT)), "input_bytes":len(data), "input_sha256":sha(data),
                "arrivals":len(workload["events"]), "outputs_sha256":sha((dest / "outputs.jsonl").read_bytes())}
    finally:
        reference.close()
        for adapter in adapters.values():
            adapter.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--live-runtime", type=Path)
    parser.add_argument("--fixtures-only", action="store_true")
    args = parser.parse_args()
    runtime = json.loads(args.live_runtime.read_bytes()) if args.live_runtime else None
    args.output.mkdir()
    fixtures, frozen = regression_inputs()
    if (len(fixtures), len(frozen)) != (6, 13):
        raise RuntimeError("expected six fixtures and thirteen frozen workloads")
    results = [verify(path, args.output, True, runtime) for path in fixtures]
    if not args.fixtures_only:
        results += [verify(path, args.output, False, runtime) for path in frozen]
    (args.output / "receipt.json").write_text(canonical({"status":"PASS", "methods":list(METHODS_V3) + (["B2_feldera"] if runtime else []),
                                                       "results":results}) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
