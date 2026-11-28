"""Execute one frozen V3 cost job using the same dispatch for coverage and smoke."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import math
import sys
import threading
import time
import traceback
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from method_adapters_v3 import METHODS_V3
from method_service_v3 import MethodClient, MethodService
from native_method_adapter_v3 import NativeMethodAdapterV3
from common_durable_log_v3 import CommonDurableLogV3
from verify_boundary_workloads_v3 import canonical, sha256_bytes, sha256_file, validate_workload, oracle, _compare_output
from verify_v3_local_semantics import open_b2
from runtime_resources_v3 import cgroup_path


def emit(path, value):
    with path.open("xb") as stream:
        stream.write(canonical(value) + b"\n")


def make_adapter(job, path, checked, runtime, *, existing=False):
    method, profile = job["method"], job["profile"]
    u,q = checked["universe"], checked["queries"]
    if profile in ("ND", "NH"):
        if int(job["batch_size"]) != 1:
            raise ValueError("native paths require B=1")
        if method == "B2_feldera":
            os.environ["FELDERA_LOCK_DIR"] = runtime["lease_dir"]
            os.environ["FELDERA_COMPLETION_POLL_SECONDS"] = "0.01"
            return NativeMethodAdapterV3(method, path, u, q, base_url=runtime["base_url"],
                                         pipeline=runtime["name"])
        return NativeMethodAdapterV3(method, path, u, q)
    if method == "B2_feldera":
        return open_b2(path,u,q,runtime,existing=existing,recovery_batch_size=int(job['batch_size']))
    return METHODS_V3[method](CommonDurableLogV3(path,u,q,expected_existing=existing),
                              recovery_batch_size=int(job['batch_size']))


def live_binary(runtime):
    pipeline_id = runtime["id"]
    expected = Path(runtime["lease_dir"]).parent / "runner" / f"pipeline-{pipeline_id}" / f"program_{pipeline_id}_v1"
    for proc in psutil.Process(runtime["manager_pid"]).children(recursive=True):
        try:
            argv = proc.cmdline()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if not argv or Path(argv[0]) != expected:
            continue
        if sha256_file(Path(argv[0])) != runtime["binary_sha256"]:
            raise RuntimeError("live Feldera binary hash mismatch")
        try:
            proc_hash = sha256_file(Path(f"/proc/{proc.pid}/exe"))
        except PermissionError:
            proc_hash = None
        if proc_hash is not None and proc_hash != runtime["binary_sha256"]:
            raise RuntimeError("mapped Feldera binary hash mismatch")
        return {"pid":proc.pid, "argv":argv, "sha256":runtime["binary_sha256"],
                "mapped_executable_sha256":proc_hash,
                "proof":"manager_descendant_argv_and_invoked_file"}
    raise RuntimeError("pinned Feldera process absent")


class Sampler:
    def __init__(self, runtime):
        self.runtime = runtime
        self.samples = []
        self.phase = "setup"
        self.stop = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self._guarded_run)
        self.thread.start()

    def _guarded_run(self):
        try:
            self.run()
        except BaseException as exc:
            self.error = traceback.format_exc()

    def run(self):
        owned = {os.getpid(), self.runtime["manager_pid"]}
        group = cgroup_path()
        while not self.stop.is_set():
            rows = {}
            for pid in owned:
                try:
                    process = psutil.Process(pid)
                    for p in [process, *process.children(recursive=True)]:
                        try:
                            cpu = p.cpu_times()
                            rows[p.pid] = {"name":p.name(), "rss":p.memory_info().rss,
                                           "cpu_ns":int((cpu.user+cpu.system)*1e9)}
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            continue
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            free = shutil.disk_usage(ROOT).free
            stamp = {"disk_free":free, "memory_peak":int((group/"memory.peak").read_text()),
                     "cpu_stat":dict(line.split() for line in (group/"cpu.stat").read_text().splitlines()),
                     "io_stat":(group/"io.stat").read_text(),
                     "at_ns":time.perf_counter_ns(), "phase":self.phase,"processes":rows,
                     "memory_current":int((group/"memory.current").read_text()),
                     "rss_sum":sum(p["rss"] for p in rows.values())}
            self.samples.append(stamp)
            self.stop.wait(0.01)

    def close(self):
        self.stop.set()
        self.thread.join()


def execute(job, workload_path, runtime, dest, *, coverage):
    workload = json.loads(workload_path.read_bytes())
    read_every, batch_size = int(job["read_every"]), int(job["batch_size"])
    checked = validate_workload(workload, read_every=read_every)
    events = checked["timed"]
    preload = checked["preload"]
    if (len(preload) != int(job["preload_events"]) or len(events) != int(job["timed_events"])
            or read_every % batch_size):
        raise ValueError("unexpected frozen cost schedule")
    schedule = set(checked["scheduled_timed_prefixes"])
    dest.mkdir()
    adapter = client = None
    samples = Sampler(runtime)
    phases = {}
    db = dest/"events.sqlite"
    outputs, batches = [], []
    traces = {}
    started = time.perf_counter_ns()
    try:
        adapter = make_adapter(job, db, checked, runtime)
        client = MethodClient(MethodService(adapter, method_name=job["method"]), http=job["profile"] in ("NH","CH"))
        binary = live_binary(runtime) if job["method"] == "B2_feldera" else None
        commits = []
        if job["profile"] in ("ND","NH"):
            native_db = adapter.engine.db if adapter.is_b2 else adapter.engine.log.db
            def transaction_trace(sql):
                if sql.strip().upper() in {"BEGIN","BEGIN IMMEDIATE","COMMIT","ROLLBACK"}:
                    commits.append({"statement":sql,"observed_monotonic_ns":time.perf_counter_ns()})
            native_db.set_trace_callback(transaction_trace)
        phases["setup_ns"] = time.perf_counter_ns() - started
        preload_started = time.perf_counter_ns()
        preload_batches = []
        if preload:
            samples.phase = "preload"
            for index in range(0, len(preload), batch_size):
                prefix = preload[index:index + batch_size]
                result = client.call({"op":"batch_apply","events":prefix,
                    "batch_id":f"preload-{index}","first_arrival_index":index + 1})
                if result["durable_count"] != len(prefix) or result["visible_prefix_seq"] != index + len(prefix):
                    raise RuntimeError("preload durability or visibility mismatch")
                preload_batches.append(result)
        initial = client.call({"op":"read"})["output"]
        phases["preload_ns"] = time.perf_counter_ns() - preload_started
        traces["preload_batches"] = preload_batches
        online_trace_offset = len(client.trace)
        samples.phase = "coverage" if coverage else "stream"
        start = time.perf_counter_ns()
        for offset in range(0,len(events),batch_size):
            end = min(offset+batch_size, len(events))
            record = client.call({"op":"batch_apply","events":events[offset:end],
                                  "batch_id":str(offset//batch_size+1),"first_arrival_index":len(preload)+offset+1})
            batches.append(record)
            if record["durable_count"] != end-offset or record["visible_prefix_seq"] != len(preload)+end:
                raise RuntimeError("durability or visibility count mismatch")
            if coverage or end in schedule:
                output = client.call({"op":"read"})["output"]
                outputs.append({"prefix":end, "scheduled":end in schedule,"output":output})
        phases["stream_ns"] = time.perf_counter_ns()-start
        samples.phase = "shutdown"
        start = time.perf_counter_ns()
        traces["online"] = client.trace.copy()
        if hasattr(adapter.log,"commit_summary"):
            traces["raw_log_summary"] = adapter.log.commit_summary()
            traces["raw_log_commits"] = adapter.log.trace
        if hasattr(adapter,"temp_derived_trace"):
            traces["temp_derived"] = adapter.temp_derived_trace
        if job["profile"] in ("ND","NH"):
            traces["native_transaction_statements"] = commits
        client.close()
        if hasattr(adapter,"transport"):
            traces["feldera_http"] = adapter.transport.http_trace
        client = adapter = None
        phases["shutdown_ns"] = time.perf_counter_ns()-start
        samples.phase = "recovery"
        start = time.perf_counter_ns()
        adapter = make_adapter(job, db, checked, runtime, existing=True)
        client = MethodClient(MethodService(adapter, method_name=job["method"]), http=job["profile"] in ("NH","CH"))
        recovered = client.call({"op":"recover_validate"})["output"]
        phases["recovery_ns"] = time.perf_counter_ns()-start
        samples.phase = "recovery_shutdown"
        start = time.perf_counter_ns()
        client.close()
        traces["recovery"] = client.trace
        if hasattr(adapter,"transport"):
            traces["recovery_feldera_http"] = adapter.transport.http_trace
            traces["recovery_tokens"] = adapter.barrier_trace
        client = adapter = None
        phases["recovery_shutdown_ns"] = time.perf_counter_ns()-start
        samples.close()
        if samples.error or not samples.samples:
            raise RuntimeError(f'resource sampling failed: {samples.error}')
        u,q = checked["universe"],checked["queries"]
        oracle_outputs = [{"prefix":0,"output":oracle(u,q,preload)}]
        _compare_output(oracle_outputs[0]["output"], initial, context="initial")
        for row in outputs:
            expected = oracle(u,q,preload+events[:row["prefix"]])
            _compare_output(expected,row["output"],context=str(row["prefix"]))
            oracle_outputs.append({"prefix":row["prefix"],"output":expected})
        _compare_output(oracle_outputs[-1]["output"],recovered,context="recovered")
        if sorted(schedule) != [row["prefix"] for row in outputs if row["scheduled"]]:
            raise RuntimeError("scheduled read prefixes mismatch")
        emit(dest/"oracle.json",oracle_outputs)
        emit(dest/"initial.json",initial)
        emit(dest/"recovery.json",recovered)
        online = traces["online"][online_trace_offset:]
        update_ns = sum(x["elapsed_ns"] for x in online if x["op"] == "batch_apply")
        read_ns = sum(x["elapsed_ns"] for x in online if x["op"] == "read")
        phases.update(update_call_total_ns=update_ns, read_call_total_ns=read_ns,
                      driver_unallocated_ns=phases["stream_ns"]-update_ns-read_ns)
        def latency_stats(op):
            values = sorted(x["elapsed_ns"] for x in online if x["op"]==op)
            return {"n":len(values),"p50_ns":values[math.ceil(.50*len(values))-1],
                    "p95_ns":values[math.ceil(.95*len(values))-1],
                    "p99_ns":values[math.ceil(.99*len(values))-1],"small_sample":len(values)<100}
        emit(dest/"receipt.json",{"status":"PASS","coverage":coverage,"job":job,
            "input_sha256":sha256_file(workload_path),"binary":binary,"phases":phases,
            "scheduled_reads":len(schedule),"batches":len(batches),
            "latency":{op:latency_stats(op) for op in ("read","batch_apply")},
            "database_bytes":db.stat().st_size,"database_allocated_bytes":db.stat().st_blocks*512,
            "outputs_sha256":sha256_bytes(canonical(outputs))})
    finally:
        samples.close()
        if client is not None:
            client.close()
        elif adapter is not None:
            adapter.close()
        emit(dest/"outputs.json",outputs)
        emit(dest/"batches.json",batches)
        emit(dest/"traces.json",traces)
        emit(dest/"resources.json",samples.samples)
        if samples.error:
            emit(dest/'resource-error.json', {'error':samples.error})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("job",type=Path)
    p.add_argument("workload",type=Path)
    p.add_argument("runtime",type=Path)
    p.add_argument("dest",type=Path)
    p.add_argument("--smoke-gate",type=Path)
    p.add_argument("--formal-gate",type=Path)
    args=p.parse_args()
    job = json.loads(args.job.read_bytes())
    if args.smoke_gate:
        gate = json.loads(args.smoke_gate.read_bytes())
        entry = gate["jobs"][job["job_id"]]
        covered = Path(entry["coverage_receipt"])
        if (gate["status"] != "SMOKE_ONLY" or gate["runtime_sha256"] != sha256_file(args.runtime)
            or entry["job"] != job or entry["input_sha256"] != sha256_file(args.workload)
            or entry["coverage_receipt_sha256"] != sha256_file(covered)
            or json.loads(covered.read_bytes())["status"] != "PASS"):
            raise RuntimeError("smoke job binding failed")
    if args.formal_gate:
        gate=json.loads(args.formal_gate.read_bytes())
        entry=gate["jobs"][job["job_id"]]
        if (gate["status"]!="FORMAL_PHASE_AUTHORIZED" or args.smoke_gate
                or gate["runtime_sha256"]!=sha256_file(args.runtime)
                or entry["job"]!=job or entry["input_sha256"]!=sha256_file(args.workload)
                or entry["child_sha256"]!=sha256_file(Path(__file__))):
            raise RuntimeError("formal child binding failed")
    execute(job,args.workload,json.loads(args.runtime.read_bytes()),args.dest,coverage=not (args.smoke_gate or args.formal_gate))


if __name__ == "__main__":
    main()
