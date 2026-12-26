"""Check real Healthchecks releases. Runs inside the image of tools/pilot/Dockerfile.

python tools/pilot/run.py BASE CANDIDATE ENGINE [STRATEGY]
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROBES = ["ping", "dashboard", "history", "signup", "create_check", "alerts"]


def main(base, candidate, engine, strategy="schema_first"):
    work = Path(tempfile.mkdtemp(prefix="pilot-"))
    config = work / "config/rollbackproof"
    shutil.copytree(HERE / "probes", config / "probes", ignore=shutil.ignore_patterns("__pycache__"))
    (config / "profiles").mkdir()
    shutil.copytree("/pilot/healthchecks.git", work / "repo/.git")
    subprocess.run(["git", "config", "core.bare", "false"], cwd=work / "repo", check=True)
    subprocess.run(["git", "checkout", "-qf", candidate], cwd=work / "repo", check=True)
    environment = {"SECRET_KEY": "synthetic", "EMAIL_HOST": "smtp.invalid", **({"DB": "postgres"} if engine == "postgres" else {})}
    sides = {side: {"interpreter": f"/pilot/envs/{tag}/bin/python", "settings": "hc.settings", "lock": "requirements.txt",
                    "arguments": [], "environment": environment, "fixture": f"healthchecks:{fixture}"}
             for side, tag, fixture in (("base", base, "load"), ("candidate", candidate, "write_new_rows"))}
    registry = {"schema_version": 1, "postgres": "/usr/lib/postgresql/15/bin",
                "probes": {name: {side: {**value, "probe": f"healthchecks:{name}"} for side, value in sides.items()} for name in PROBES}}
    (config / "registry.json").write_text(json.dumps(registry))
    profile = {"base": f"refs/tags/{base}", "candidate": f"refs/tags/{candidate}", "engine": engine, "strategy": strategy,
               "rollback": True, "probes": PROBES}
    (config / "profiles/rollout.json").write_text(json.dumps(profile))
    env = {**os.environ, "XDG_CONFIG_HOME": str(work / "config"), "PYTHONPATH": str(HERE.parents[1] / "src")}
    for operation in ("plan", "check"):
        started = time.monotonic()
        print(f"--- {operation} {base} -> {candidate} {engine} {strategy}", flush=True)
        command = [sys.executable, "-m", "rollbackproof", operation, "--profile", "rollout"]
        code = subprocess.run(command, cwd=work / "repo", env=env).returncode
        print(f"--- exit {code} after {time.monotonic() - started:.1f} s", flush=True)
        if code:
            return code
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
