"""Build and verify the installed Linux runtime against explicit artifacts."""
import argparse
import hashlib
import json
import os
import platform
import re
import sqlite3
import subprocess
import sys
import zipfile
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from runtime_resources_v3 import cgroup_path, require_finite_limits


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def artifact(path):
    path = Path(path).resolve(strict=True)
    require(path.is_file(), f"not a file: {path}")
    return {"path": str(path), "bytes": path.stat().st_size, "sha256": digest(path)}


def snapshot(wheel, manager, binary):
    library_root = Path(manager).resolve().parent / "deps/rdkafka/lib"
    build_root = Path(manager).resolve().parent.parent
    build_receipt = build_root / 'logs/build-provenance.json'
    provenance = json.loads(build_receipt.read_bytes())
    require(provenance['status']=='PASS' and not provenance['unexpected_external_packages'],
            'unverified build dependency provenance')
    loader_env = {**os.environ, "LD_LIBRARY_PATH":str(library_root)}
    loader_env.pop("LD_PRELOAD", None)
    import _sqlite3
    import psutil
    require(sys.platform == "linux" and platform.machine() == "x86_64", "Linux x86_64 required")
    dist = metadata.distribution("psutil")
    require(dist.version == psutil.__version__ == "7.2.2", "unexpected psutil version")
    pipe_deps = {}
    dependencies = [("python", Path(sys.executable).resolve()), ("manager", manager), ("binary", binary)]
    if getattr(_sqlite3, '__file__', None):
        dependencies.append(('sqlite_module', _sqlite3.__file__))
    for label, path in dependencies:
        result = subprocess.check_output(["ldd", str(path)], text=True, env=loader_env)
        require("not found" not in result, f"unresolved system dependencies: {label}")
        pipe_deps[label] = [artifact(p) for p in sorted(set(re.findall(r"(?<!\S)/[^\s]+", result)))]
    with zipfile.ZipFile(wheel) as archive:
        members = [p for p in archive.namelist() if p.startswith("psutil/") and not p.endswith("/")]
        require(members and any(p.endswith(".so") for p in members), "wheel lacks Linux extension")
        installed = {}
        for rel in members:
            expected = hashlib.sha256(archive.read(rel)).hexdigest()
            actual = digest(dist.locate_file(rel))
            require(actual == expected, f"psutil wheel differs from installed file: {rel}")
            installed[rel] = actual
    with sqlite3.connect(":memory:") as conn:
        version, source = conn.execute("SELECT sqlite_version(), sqlite_source_id()").fetchone()
        options = sorted(v for v, in conn.execute("PRAGMA compile_options"))
    cg = cgroup_path()
    require_finite_limits(cg)
    return {
        "schema":"V3_LINUX_ARTIFACT_LOCK", "target": {"kernel":platform.release(), "arch":platform.machine(),
            "os_release":artifact("/etc/os-release"), "libc":list(platform.libc_ver()),
            "vm_dmi":{p.name:p.read_text().strip() for p in Path("/sys/class/dmi/id").glob("*")
                      if p.name in ("sys_vendor","product_name","bios_version")}},
        "python":{**artifact(sys.executable),"version":platform.python_version()},
        "sqlite":{"version":version,"source_id":source,"compile_options":options,
            "origin":_sqlite3.__spec__.origin,
            "module":artifact(_sqlite3.__file__) if hasattr(_sqlite3,"__file__") else None},
        "psutil":{"version":dist.version,"wheel":artifact(wheel),"installed":installed},
        "feldera":{"manager":artifact(manager),"optimized_binary":artifact(binary)},
        "loader_library_path":str(library_root), "dynamic_dependencies":pipe_deps,
        "build_provenance":artifact(build_receipt),
        "cargo_lock":artifact(Path(manager).resolve().parent/'compiler/rust-compilation/Cargo.lock'),
        "cgroup_path":str(cg),
        "cgroups":{key:(cg/key).read_text().strip() for key in ("cpu.max","memory.max","cpuset.cpus.effective")},
    }


def verify(lock):
    require(lock["schema"]=="V3_LINUX_ARTIFACT_LOCK", "wrong runtime-lock schema")
    paths = (Path(lock["psutil"]["wheel"]["path"]),Path(lock["feldera"]["manager"]["path"]),
             Path(lock["feldera"]["optimized_binary"]["path"]))
    actual = snapshot(*paths)
    require(actual == lock, "Linux runtime or artifact lock mismatch")
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lock", type=Path)
    parser.add_argument("--capture", type=Path, nargs=3, metavar=("WHEEL","MANAGER","PIPELINE"))
    args=parser.parse_args()
    if args.capture:
        observed = snapshot(*args.capture)
        with args.lock.open("x") as stream:
            json.dump(observed,stream,indent=2,sort_keys=True)
            stream.write("\n")
    else:
        verify(json.loads(args.lock.read_bytes()))
        print(json.dumps({"lock_sha256":digest(args.lock),"status":"ARTIFACT_LOCK_VERIFIED","benchmark_started":False}))


if __name__ == "__main__":
    main()
