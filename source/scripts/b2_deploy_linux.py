"""Deploy the pinned Feldera runtime on a Linux host for EvidenceStream B2.

This stages only the runtime smoke service. It does not create a pipeline or
claim B2 acceptance. Docker must already be installed by the operator.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
RUN = ROOT / "runs" / ("b2_deploy_linux_" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d_%H%M%S_%f"))
RUN.mkdir(parents=True, exist_ok=False)

RELEASE_TAG = "v0.388.0"
IMAGE_REPO = "images.feldera.com/feldera/pipeline-manager"
IMAGE_TAG = "0.388.0"
IMAGE_DIGEST = "sha256:01ac6acdabda2edd73e751a70d488974b4beb44ed833e2c24b07df623d622624"
IMAGE = f"{IMAGE_REPO}@{IMAGE_DIGEST}"
CONTAINER = "evidencestream-b2-feldera"
HOST = "127.0.0.1"
PORT = 18080
MEMORY_LIMIT = "1g"
MIN_FREE_BYTES = 3 * 1024**3
MIN_AVAILABLE_BYTES = 768 * 1024**2


def run(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, text=True, capture_output=True, timeout=timeout, check=False)


def mem_available_bytes() -> int:
    for line in pathlib.Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024
    raise RuntimeError("MemAvailable is unavailable")


def require_resources(stage: str) -> dict[str, int]:
    usage = shutil.disk_usage("/")
    mem = mem_available_bytes()
    detail = {"disk_free_bytes": usage.free, "mem_available_bytes": mem}
    if usage.free < MIN_FREE_BYTES:
        raise RuntimeError(f"{stage}: disk reserve below 3 GiB: {usage.free} bytes")
    if mem < MIN_AVAILABLE_BYTES:
        raise RuntimeError(f"{stage}: available memory below 768 MiB: {mem} bytes")
    return detail


def monitored_pull() -> tuple[subprocess.CompletedProcess[str], list[dict[str, int]]]:
    """Pull without allowing disk use to cross the configured free-space floor."""
    log_path = RUN / "docker_pull.log"
    samples: list[dict[str, int]] = []
    started = time.monotonic()
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            ["docker", "pull", IMAGE], text=True, stdout=log,
            stderr=subprocess.STDOUT,
        )
        while proc.poll() is None:
            usage = shutil.disk_usage("/")
            mem = mem_available_bytes()
            samples.append({"elapsed_seconds": int(time.monotonic() - started),
                            "disk_free_bytes": usage.free,
                            "mem_available_bytes": mem})
            elapsed = time.monotonic() - started
            abort_reason = None
            if usage.free < MIN_FREE_BYTES:
                abort_reason = f"disk reserve crossed 3 GiB ({usage.free} bytes)"
            elif mem < MIN_AVAILABLE_BYTES:
                abort_reason = f"available memory crossed 768 MiB ({mem} bytes)"
            elif elapsed > 1800:
                abort_reason = "image pull exceeded 30 minutes"
            if abort_reason:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)
                output = log_path.read_text(encoding="utf-8", errors="replace")
                return subprocess.CompletedProcess(["docker", "pull", IMAGE], 125, output,
                    f"aborted: {abort_reason}"), samples
            time.sleep(1)
        rc = proc.returncode
    output = log_path.read_text(encoding="utf-8", errors="replace")
    return subprocess.CompletedProcess(["docker", "pull", IMAGE], rc, output, ""), samples


def write_record(status: str, stages: list[dict], failures: list[str]) -> None:
    record = {
        "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "host": platform.node(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "release_tag": RELEASE_TAG,
        "image_repository": IMAGE_REPO,
        "image_tag": IMAGE_TAG,
        "pinned_amd64_manifest_digest": IMAGE_DIGEST,
        "container": CONTAINER,
        "host_bind": f"{HOST}:{PORT}->8080/tcp",
        "memory_limit": MEMORY_LIMIT,
        "stages": stages,
        "failures": failures,
        "b2_status_after": status,
        "note": "Runtime smoke only; no SQL pipeline, adapter, barrier, or B2 acceptance is implied.",
    }
    (RUN / "deployment.json").write_text(json.dumps(record, indent=2), encoding="utf-8")


def main() -> int:
    stages: list[dict] = []
    failures: list[str] = []
    container_started = False
    try:
        if platform.system() != "Linux" or platform.machine().lower() not in ("x86_64", "amd64"):
            raise RuntimeError(f"requires Linux x86_64; got {platform.system()} {platform.machine()}")
        version = run(["docker", "version", "--format", "{{.Server.Version}}"], timeout=20)
        if version.returncode != 0:
            raise RuntimeError("Docker daemon is unavailable: " + (version.stderr or version.stdout)[-500:])
        if run(["docker", "container", "inspect", CONTAINER], timeout=20).returncode == 0:
            raise RuntimeError(f"container {CONTAINER} already exists; refusing to replace it")
        with socket.socket() as probe:
            probe.bind((HOST, PORT))
        budget = require_resources("before_pull")
        stages.append({"stage": "preflight", "status": "OK", "detail": {"docker_server": version.stdout.strip(), **budget}})

        pull, pull_samples = monitored_pull()
        if pull.returncode != 0:
            raise RuntimeError("pinned image pull failed: " + (pull.stderr or pull.stdout)[-1000:])
        stages.append({"stage": "pull", "status": "OK", "detail": {
            "image": IMAGE, "output_tail": pull.stdout[-1500:],
            "resource_samples": pull_samples}})
        budget = require_resources("after_pull")
        stages.append({"stage": "post_pull_budget", "status": "OK", "detail": budget})

        launch = run([
            "docker", "run", "--detach", "--name", CONTAINER, "--restart=no",
            "--memory", MEMORY_LIMIT, "--memory-swap", MEMORY_LIMIT,
            "--publish", f"{HOST}:{PORT}:8080", IMAGE,
        ], timeout=60)
        if launch.returncode != 0:
            raise RuntimeError("container start failed: " + (launch.stderr or launch.stdout)[-1000:])
        container_started = True
        container_id = launch.stdout.strip()
        health = None
        for _ in range(60):
            budget = require_resources("health_check")
            if budget["mem_available_bytes"] < MIN_AVAILABLE_BYTES:
                raise RuntimeError("available memory crossed the 768 MiB reserve during startup")
            try:
                with urllib.request.urlopen(f"http://{HOST}:{PORT}/v0/config", timeout=4) as resp:
                    health = {"http_status": resp.status, "body_head": resp.read(300).decode(errors="replace")}
                if health["http_status"] == 200:
                    break
            except Exception as ex:
                health = {"error": f"{type(ex).__name__}: {str(ex)[:200]}"}
            time.sleep(2)
        if not health or health.get("http_status") != 200:
            raise RuntimeError(f"Feldera health check failed: {health}")
        stages.append({"stage": "health", "status": "OK", "detail": {"container_id": container_id, "health": health}})
        write_record("RUNTIME_READY", stages, failures)
        print(json.dumps({"run": str(RUN), "failures": failures, "b2_status_after": "RUNTIME_READY"}))
        return 0
    except Exception as ex:
        failures.append(str(ex))
        if container_started:
            stopped = run(["docker", "stop", "--time", "10", CONTAINER], timeout=30)
            stages.append({"stage": "stop_owned_container", "status": "OK" if stopped.returncode == 0 else "FAILED",
                           "detail": (stopped.stdout or stopped.stderr)[-500:]})
        stages.append({"stage": "deploy", "status": "FAILED", "detail": {"error": f"{type(ex).__name__}: {ex}"}})
        write_record("DEPLOY_INCOMPLETE", stages, failures)
        print(json.dumps({"run": str(RUN), "failures": failures, "b2_status_after": "DEPLOY_INCOMPLETE"}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
