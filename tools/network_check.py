"""Count external network attempts of a complete check, including all descendants (DPQ-01).

Run inside a development container that has strace:  python tools/network_check.py
Any connect or send with an internet address counts, also when it fails. One control
attempt first shows that the trace would notice it.
"""

import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / part) for part in ("tests", "src")]
from support import Project  # noqa: E402

ATTEMPT = re.compile(r"\b(connect|sendto|sendmsg|sendmmsg|bind)\(.*sa_family=AF_INET6?\b")


def trace(folder: Path, argv: list[str], **options) -> tuple[int, int, int]:
    log = folder / "trace"
    done = subprocess.run(["strace", "-f", "-qq", "-e", "trace=network,execve", "-o", str(log), *argv], capture_output=True, **options)
    lines = log.read_text(errors="replace").splitlines()
    return done.returncode, sum("execve(" in line for line in lines), sum(bool(ATTEMPT.search(line)) for line in lines)


def examine(engine: str) -> tuple[str, int, int, int]:
    folder = Path(tempfile.mkdtemp())
    config = folder / "home/.config/rollbackproof"
    for name in ("profiles", "probes"):
        (config / name).mkdir(parents=True)
    project = Project(folder, config, engine=engine)
    project.registry["limits"] = {"probe_seconds": 300}  # tracing slows every process
    project.save()
    return engine, *trace(folder, project.argv("check"), cwd=project.path, env={**project.environment(), "HOME": str(folder / "home")})


def main() -> int:
    control = "import socket; s = socket.socket(); s.settimeout(1); s.connect_ex(('192.0.2.1', 9)); " \
              "u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); u.settimeout(1); u.connect_ex(('192.0.2.1', 53))"
    _, _, counted = trace(Path(tempfile.mkdtemp()), [sys.executable, "-c", control], env=dict(os.environ))
    print(f"control: {counted} attempts noticed (2 expected)")
    healthy = counted == 2
    with ThreadPoolExecutor() as pool:
        for engine, code, processes, attempts in pool.map(examine, ("sqlite", "postgres")):
            print(f"{engine}: exit {code}, {processes} programs started, {attempts} network attempts")
            healthy &= code == 0 and attempts == 0
    return 0 if healthy else 1


if __name__ == "__main__":
    sys.exit(main())
