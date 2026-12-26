"""Build the offline bundle (DPQ-02).

    python tools/build_bundle.py [output directory]

Needs setuptools in the running environment. It does not use the network.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "src/rollbackproof/__init__.py").read_text("utf-8"))[1]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(*args: str) -> str:
    done = subprocess.run(["git", "-c", f"safe.directory={ROOT}", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 else ""


def build_wheel(target: Path) -> Path:
    """Build from a clean copy, so stale build output cannot enter the wheel."""
    with tempfile.TemporaryDirectory() as temporary:
        source = Path(temporary) / "source"
        shutil.copytree(ROOT / "src/rollbackproof", source / "src/rollbackproof", ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("pyproject.toml", "README.md", "LICENSE"):
            shutil.copy(ROOT / name, source / name)
        env = {**os.environ, "SOURCE_DATE_EPOCH": git("log", "-1", "--format=%ct") or "1767225600", "PIP_NO_INDEX": "1"}
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--quiet", "--disable-pip-version-check", "--no-deps", "--no-build-isolation",
                        "--wheel-dir", str(target), str(source)], env=env, check=True)
    wheels = list(target.glob("*.whl"))
    if len(wheels) != 1:
        raise SystemExit("expected exactly one wheel")
    return wheels[0]


def main() -> None:
    output = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "dist").resolve()
    bundle = output / f"rollbackproof-{VERSION}-offline"
    if bundle.exists():
        raise SystemExit(f"{bundle} already exists; remove it first")
    (bundle / "release").mkdir(parents=True)
    wheel = build_wheel(bundle / "wheelhouse")
    (bundle / "release/requirements.lock").write_bytes(f"rollbackproof=={VERSION} --hash=sha256:{sha256(wheel)}\n".encode())
    for source, target in (("integrations", "skills"), ("examples", "examples"), ("docs", "docs")):
        shutil.copytree(ROOT / source, bundle / target, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(ROOT / "LICENSE", bundle / "LICENSE")
    shutil.copy(ROOT / "docs/LICENSES.md", bundle / "release/LICENSES.md")
    files = sorted(p for p in bundle.rglob("*") if p.is_file())
    inventory = {"product": "rollbackproof", "version": VERSION, "commit": git("rev-parse", "HEAD") or "unknown",
                 "modified": bool(git("status", "--porcelain")), "runtime_dependencies": [],
                 "files": [{"path": p.relative_to(bundle).as_posix(), "bytes": p.stat().st_size, "sha256": sha256(p)} for p in files]}
    (bundle / "release/inventory.json").write_bytes((json.dumps(inventory, indent=2) + "\n").encode())
    files.append(bundle / "release/inventory.json")
    sums = "".join(f"{sha256(p)}  {p.relative_to(bundle).as_posix()}\n" for p in sorted(files))
    (bundle / "release/SHA256SUMS").write_bytes(sums.encode())
    print(bundle)


if __name__ == "__main__":
    main()
