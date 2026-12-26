"""Static reading of application environments. No package code runs (DP-01, DP-02)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .model import Stop
from .process import run
from .strictjson import JsonProblem, loads

# -S keeps site-packages, .pth files and sitecustomize out of this query.
_QUERY = ("import sys,json\ntry:\n import sqlite3;v=sqlite3.sqlite_version\nexcept ImportError:\n v=''\n"
          "print(json.dumps([list(sys.version_info[:3]),v]))")
_BROAD = ("/", "/home", "/root", "/etc", "/var", "/run", "/tmp", "/dev", "/proc", "/sys", "/opt", "/srv", "/mnt", "/media", "/boot")
_PIN = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*==\s*([^\s;,]+)\s*(;.*)?")


@dataclass(frozen=True)
class Environment:
    interpreter: str
    roots: tuple[str, ...]  # directories the interpreter needs, visible read-only inside the sandbox
    python: str
    sqlite: str
    packages: dict[str, str]

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps(sorted(self.packages.items())).encode()).hexdigest()


def visible_root(path: str, private: tuple[str, ...]) -> str:
    """Accept a directory for the sandbox unless it is broad enough to expose unrelated data."""
    real = os.path.realpath(path)
    for item in {path, real}:
        if item in _BROAD or any(Path(p) == Path(item) or Path(p).is_relative_to(item) for p in private) or \
                any(Path(item).is_relative_to(b) for b in ("/etc", "/var", "/run", "/proc", "/sys", "/dev")):
            raise Stop("ISOLATION_REFUSED", "an environment directory is too broad to expose to the isolated run")
    return path


def _roots(interpreter: str) -> list[str]:
    """Follow each link of the interpreter, because a virtual environment points at its base installation."""
    found, path = [], interpreter
    for _ in range(16):
        found.append(os.path.dirname(os.path.dirname(path)))
        if not os.path.islink(path):
            break
        path = os.path.normpath(os.path.join(os.path.dirname(path), os.readlink(path)))
    found.append(os.path.dirname(os.path.dirname(os.path.realpath(interpreter))))
    home = _venv(found[0]).get("home", "")
    if os.path.isabs(home):
        found.append(os.path.dirname(os.path.normpath(home)))
    return list(dict.fromkeys(found))


def _venv(prefix: str) -> dict[str, str]:
    try:
        text = Path(prefix, "pyvenv.cfg").read_text("utf-8", "replace")[:65536]
    except OSError:
        return {}
    pairs = (line.partition("=") for line in text.splitlines())
    return {key.strip().lower(): value.strip() for key, _, value in pairs}


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _packages(places: list[Path]) -> dict[str, str]:
    found: dict[str, str] = {}
    for place in places:
        try:
            names = sorted(os.listdir(place))
        except OSError:
            continue
        for name in names:
            source = place / name / "METADATA" if name.endswith(".dist-info") else \
                place / name / "PKG-INFO" if name.endswith(".egg-info") else None
            if source is None:
                continue
            try:
                with open(source, encoding="utf-8", errors="replace") as stream:
                    head = stream.read(65536).split("\n\n")[0]
            except OSError:
                continue
            fields = dict(re.findall(r"^(Name|Version):[ \t]*(\S+)", head, re.MULTILINE))
            if len(fields) == 2:
                found.setdefault(normalize(fields["Name"]), fields["Version"])
    return found


def inspect(interpreter: str, private: tuple[str, ...]) -> Environment:
    try:
        if not stat.S_ISREG(os.stat(interpreter).st_mode):
            raise Stop("INTERPRETER_MISSING")
        done = run([interpreter, "-I", "-S", "-B", "-c", _QUERY], env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}, timeout=20,
                   max_output=4096)
        version, sqlite = loads(done.stdout) if done.ok else (None, "")
        major, minor, micro = version
    except (OSError, JsonProblem, TypeError, ValueError):
        raise Stop("INTERPRETER_MISSING") from None
    roots = _roots(interpreter)
    settings, prefix = _venv(roots[0]), roots[0]
    bases = [prefix] if settings.get("include-system-site-packages", "true").lower() == "false" else [prefix, *roots[1:]]
    places = [Path(base, library, f"python{major}.{minor}", kind) for base in bases for library in ("lib", "lib64")
              for kind in ("site-packages", "dist-packages")]
    if "/usr" in bases:
        places.append(Path("/usr/lib/python3/dist-packages"))
    return Environment(interpreter, tuple(visible_root(r, private) for r in roots), f"{major}.{minor}.{micro}", str(sqlite),
                       _packages(places))


def _locked(path: str, data: bytes) -> tuple[dict[str, set[str]], set[str]]:
    """Return every locked version by name, and the names that must be installed."""
    versions: dict[str, set[str]] = {}
    needed: set[str] = set()
    try:
        if path.endswith(".toml") or os.path.basename(path) in ("poetry.lock", "uv.lock", "pdm.lock"):
            table = tomllib.loads(data.decode("utf-8"))
            for item in table.get("package") or table.get("packages") or []:
                if "version" in item:
                    versions.setdefault(normalize(item["name"]), set()).add(item["version"])
        elif os.path.basename(path) == "Pipfile.lock":
            for name, item in loads(data)["default"].items():
                if "version" in item:
                    versions.setdefault(normalize(name), set()).add(item["version"].removeprefix("=="))
        else:
            text = re.sub(r"\\\r?\n", " ", data.decode("utf-8"))
            for line in text.splitlines():
                line = re.sub(r"(^|\s)#.*", "", line).strip()
                if not line or line.startswith("--") and not line.startswith(("--requirement", "--constraint")):
                    continue
                match = _PIN.match(line)
                if match is None:
                    raise ValueError
                versions.setdefault(normalize(match[1]), set()).add(match[2])
                if not match[3]:
                    needed.add(normalize(match[1]))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Stop("DEPENDENCY_MISMATCH", "the lock file does not pin exact versions in a supported format") from None
    if not versions:
        raise Stop("DEPENDENCY_MISMATCH", "the lock file names no package")
    return versions, needed


def compare_lock(environment: Environment, path: str, data: bytes | None) -> None:
    if data is None:
        raise Stop("DEPENDENCY_MISMATCH", "the lock file is not part of the commit")
    versions, needed = _locked(path, data)
    installed = environment.packages
    wrong = {name for name, version in installed.items() if name in versions and version not in versions[name]}
    wrong |= {name for name in needed if name not in installed}
    if wrong or "django" not in versions:
        raise Stop("DEPENDENCY_MISMATCH", references=tuple(sorted(wrong)[:20]))


def supported_host() -> bool:
    return sys.platform.startswith("linux") and os.uname().machine == "x86_64"
