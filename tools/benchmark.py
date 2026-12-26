"""Measure the reference fixture against the budgets in SRS section 8 (DPQ-08).

    python tools/benchmark.py plan      five warm-ups, 30 measured plans, p95 of at most 2 s
    python tools/benchmark.py sqlite    three complete matrices, each at most 120 s
    python tools/benchmark.py postgres  the same with PostgreSQL, without a budget

Prints one JSON object. Run it on an otherwise idle machine, one mode at a time.
"""

import hashlib
import json
import math
import os
import platform
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / part) for part in ("tests", "src")]
from support import REFERENCE, Project  # noqa: E402


def revision() -> str:
    material = hashlib.sha256()
    for path in sorted(p for p in REFERENCE.rglob("*.py") if "__pycache__" not in p.parts):
        material.update(path.relative_to(REFERENCE).as_posix().encode() + b"\0" + path.read_bytes())
    return material.hexdigest()[:16]


def main() -> int:
    mode = sys.argv[1]
    folder = Path(tempfile.mkdtemp())
    os.environ["HOME"] = str(folder / "home")
    config = folder / "home/.config/rollbackproof"
    for name in ("profiles", "probes"):
        (config / name).mkdir(parents=True)
    project = Project(folder, config, engine="postgres" if mode == "postgres" else "sqlite")
    operation, warm, runs, budget = ("plan", 5, 30, 2.0) if mode == "plan" else ("check", 0, 3, 120.0 if mode == "sqlite" else None)
    times = []
    for index in range(warm + runs):
        began = time.perf_counter()
        done = subprocess.run(project.argv(operation), cwd=project.path, env=project.environment(), capture_output=True)
        if done.returncode != 0:
            raise SystemExit(done.stdout.decode())
        if index >= warm:
            times.append(time.perf_counter() - began)
    ordered = sorted(times)
    # The nearest-rank p95 for the plan. A fixed completion limit applies to every run.
    decisive = ordered[math.ceil(0.95 * len(ordered)) - 1] if mode == "plan" else ordered[-1]
    cpu = next((line.split(":")[1].strip() for line in open("/proc/cpuinfo") if line.startswith("model name")), "unknown")
    memory = int(next(line for line in open("/proc/meminfo") if line.startswith("MemTotal")).split()[1]) // 1024
    print(json.dumps({
        "mode": mode, "runs": runs, "warm_ups": warm, "median_seconds": round(ordered[len(ordered) // 2], 3),
        "decisive_seconds": round(decisive, 3), "budget_seconds": budget, "within_budget": budget is None or decisive <= budget,
        "peak_child_memory_mib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss // 1024,
        "python": platform.python_version(), "kernel": platform.release(), "cpu": cpu, "visible_cpus": len(os.sched_getaffinity(0)),
        "host_memory_mib": memory, "fixture": revision(),
    }))
    return 0 if budget is None or decisive <= budget else 1


if __name__ == "__main__":
    sys.exit(main())
