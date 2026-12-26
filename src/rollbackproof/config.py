"""Trusted local configuration: directories, profiles and the probe registry (SRS section 3, DPQ-03)."""

from __future__ import annotations

import ast
import hashlib
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .model import Stop
from .strictjson import JsonProblem, loads

MAX_PROFILE = 64 * 1024
MAX_REGISTRY = 1024 * 1024
MAX_PROBE_FILE = 1024 * 1024
STRATEGIES = {"schema_first": ("A/B",), "code_first": ("B/A",), "mixed": ("A/B", "B/A")}
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_REFERENCE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./+-]{0,254}(?:[~^][0-9]{0,4}){0,8}")
_CALLABLE = re.compile(r"([A-Za-z_][A-Za-z0-9_]{0,63}):([A-Za-z_][A-Za-z0-9_]{0,63})")
_MODULE = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", re.ASCII)
_VARIABLE = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
_LIMITS = {"probe_seconds": (1, 3600, 60), "run_seconds": (1, 86400, 900), "memory_mb": (128, 65536, 4096),
           "parallel_probes": (1, 32, 4)}
# Variables that would steer the interpreter, the loader or a database client.
_RESERVED = re.compile(r"(PYTHON|LD_|PG|ROLLBACKPROOF|GIT_).*|PATH|HOME|DJANGO_SETTINGS_MODULE|TMPDIR|.*_PROXY")


@dataclass(frozen=True)
class Profile:
    name: str
    base: str
    candidate: str
    engine: str
    strategy: str
    rollback: bool
    probes: tuple[str, ...]


@dataclass(frozen=True)
class Side:
    """How one release runs one probe."""

    interpreter: str
    settings: str
    fixture: str
    probe: str
    arguments: tuple[str, ...]
    source_root: str
    lock: str
    environment: tuple[tuple[str, str], ...]

    @property
    def runtime(self) -> tuple:
        return self.interpreter, self.settings, self.source_root, self.lock, self.environment


@dataclass(frozen=True)
class Registry:
    runner: str
    postgres: str
    limits: dict[str, int]
    probes: dict[str, dict[str, Side]]
    directory: Path


def user_directory(variable: str, fallback: str) -> Path:
    value = os.environ.get(variable, "")
    if value and os.path.isabs(value):
        return Path(value)
    try:
        return Path.home() / fallback
    except RuntimeError:
        raise Stop("PROFILE_MISSING", "the user directory is unknown") from None


def config_directory() -> Path:
    """Use the directory an administrator fixed at installation, else the user's own."""
    site = Path(sys.prefix) / "etc" / "rollbackproof" / "site.json"
    if not os.path.lexists(site):
        return user_directory("XDG_CONFIG_HOME", ".config") / "rollbackproof"
    try:
        value = loads(read_trusted(site.parent, site.name, "PROFILE_INVALID", "PROFILE_INVALID", MAX_PROFILE))
    except JsonProblem:
        value = None
    if not isinstance(value, dict) or set(value) != {"config_directory"} or not isinstance(value["config_directory"], str) \
            or not os.path.isabs(value["config_directory"]) or is_remote_path(value["config_directory"]):
        raise Stop("PROFILE_INVALID", "the installed site.json is not valid")
    return Path(value["config_directory"])


def is_remote_path(path: str) -> bool:
    return path.startswith(("//", "\\\\")) or "://" in path


def read_trusted(root: Path, relative: str, missing: str, invalid: str, limit: int) -> bytes:
    """Read one regular file below ``root`` without following a link below it."""
    if is_remote_path(str(root)):
        raise Stop(invalid, "a remote path is not allowed")
    current = root
    parts = relative.split("/")
    try:
        for index, part in enumerate(parts):
            current = current / part
            info = os.lstat(current)
            if stat.S_ISLNK(info.st_mode):
                raise Stop(invalid, "a link is not allowed")
            if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
                raise Stop(missing)
        if not stat.S_ISREG(info.st_mode):
            raise Stop(invalid, "a regular file is required")
        if os.name == "posix" and (info.st_mode & stat.S_IWOTH or info.st_uid not in (0, os.getuid())):
            raise Stop(invalid, "the file can be changed by another user")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(current, flags), "rb") as stream:
            data = stream.read(limit + 1)
    except (FileNotFoundError, NotADirectoryError):
        raise Stop(missing) from None
    except (OSError, ValueError):
        raise Stop(invalid, "the file cannot be read") from None
    if len(data) > limit:
        raise Stop(invalid, "the file is too large")
    return data


def _object(value, required: set[str], optional: set[str], code: str, what: str) -> dict:
    if not isinstance(value, dict):
        raise Stop(code, f"{what} must be an object")
    if set(value) - required - optional:
        raise Stop(code, f"{what} has an unknown key")
    if required - set(value):
        raise Stop(code, f"{what} lacks a required key")
    return value


def _parse(data: bytes, code: str):
    try:
        return loads(data)
    except JsonProblem as problem:
        raise Stop(code, str(problem)) from None


def _is_text(value, limit: int = 512) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()


def load_profile(root: Path, name: str) -> Profile:
    code = "PROFILE_INVALID"
    if not _NAME.fullmatch(name):
        raise Stop(code, "the profile name may contain letters, digits, hyphens and underscores")
    raw = _parse(read_trusted(root, f"profiles/{name}.json", "PROFILE_MISSING", code, MAX_PROFILE), code)
    _object(raw, {"base", "candidate", "engine", "strategy", "rollback", "probes"}, set(), code, "the profile")
    for key in ("base", "candidate"):
        value = raw[key]
        if not isinstance(value, str) or not _REFERENCE.fullmatch(value) or value.endswith((".lock", "/")) or \
                ".." in value or "//" in value:
            raise Stop(code, f"{key} must be a local commit reference")
    if not isinstance(raw["engine"], str) or raw["engine"] not in ("sqlite", "postgres"):
        raise Stop(code, "engine must be sqlite or postgres")
    if not isinstance(raw["strategy"], str) or raw["strategy"] not in STRATEGIES:
        raise Stop(code, "strategy must be schema_first, code_first or mixed")
    if type(raw["rollback"]) is not bool:
        raise Stop(code, "rollback must be true or false")
    probes = raw["probes"]
    if not isinstance(probes, list) or not 1 <= len(probes) <= 64 or any(not isinstance(p, str) or not _NAME.fullmatch(p) for p in probes):
        raise Stop(code, "probes must list 1 to 64 probe IDs")
    if len(set(probes)) != len(probes):
        raise Stop(code, "probes must be unique")
    return Profile(name, raw["base"], raw["candidate"], raw["engine"], raw["strategy"], raw["rollback"], tuple(probes))


def _absolute(value, what: str) -> str:
    code = "REGISTRY_INVALID"
    if not _is_text(value) or is_remote_path(value) or not value.startswith("/") or os.path.normpath(value) != value:
        raise Stop(code, f"{what} must be a normalized absolute local path")
    return value


def _relative(value, what: str) -> str:
    if value == ".":
        return value
    if not _is_text(value) or value.startswith("/") or "\\" in value or any(p in ("", ".", "..") for p in value.split("/")):
        raise Stop("REGISTRY_INVALID", f"{what} must be a relative path inside the release")
    return value


def refuse_external(value: str) -> None:
    """Refuse text that names a network address or a database socket (DP-03)."""
    reached = False
    for part in re.findall(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s'\"]*", value):
        try:
            host = urlsplit(part).hostname
        except ValueError:
            host = "unreadable"
        reached |= bool(host) and not host.endswith(".invalid")
    reached |= bool(re.search(r"\b(host|hostaddr|service)\s*=", value, re.IGNORECASE))
    reached |= ".s.PGSQL." in value or bool(re.search(r"(^|[=:@\s])/(var/)?run(/|$)", value))
    for path in re.findall(r"/[^\s:=,;'\"]+", value):
        try:
            if stat.S_ISSOCK(os.stat(path).st_mode) or os.path.isdir(path) and any(".s.PGSQL." in n for n in os.listdir(path)):
                reached = True
        except (OSError, ValueError):
            pass
    if reached:
        raise Stop("ISOLATION_REFUSED", "the registry names a network address or a database socket")


def _side(value, what: str) -> Side:
    code = "REGISTRY_INVALID"
    _object(value, {"interpreter", "settings", "fixture", "probe", "arguments"}, {"source_root", "lock", "environment"}, code, what)
    if not isinstance(value["settings"], str) or not _MODULE.fullmatch(value["settings"]) or len(value["settings"]) > 256:
        raise Stop(code, "settings must be an importable module name")
    for key in ("fixture", "probe"):
        if not isinstance(value[key], str) or not _CALLABLE.fullmatch(value[key]):
            raise Stop(code, f"{key} must have the form module:function")
    arguments = value["arguments"]
    if not isinstance(arguments, list) or len(arguments) > 32 or any(not _is_text(a) for a in arguments):
        raise Stop(code, "arguments must list at most 32 printable strings")
    environment = value.get("environment", {})
    if not isinstance(environment, dict) or len(environment) > 64 or \
            any(not _VARIABLE.fullmatch(k) or not isinstance(v, str) or len(v) > 512 or not (v == "" or v.isprintable())
                for k, v in environment.items()):
        raise Stop(code, "environment must map upper-case names to printable strings")
    if any(_RESERVED.fullmatch(k) for k in environment):
        raise Stop(code, "environment contains a reserved name")
    for text in (*arguments, *environment.values()):
        refuse_external(text)
    lock = value.get("lock", "")
    return Side(_absolute(value["interpreter"], "interpreter"), value["settings"], value["fixture"], value["probe"], tuple(arguments),
                _relative(value.get("source_root", "."), "source_root"), _relative(lock, "lock") if lock else "",
                tuple(sorted(environment.items())))


def load_registry(root: Path) -> Registry:
    code = "REGISTRY_INVALID"
    raw = _parse(read_trusted(root, "registry.json", "REGISTRY_MISSING", code, MAX_REGISTRY), code)
    _object(raw, {"schema_version", "probes"}, {"runner", "postgres", "limits"}, code, "the registry")
    if type(raw["schema_version"]) is not int or raw["schema_version"] != 1:
        raise Stop(code, "schema_version must be 1")
    limits = _object(raw.get("limits", {}), set(), set(_LIMITS), code, "limits")
    values = {}
    for key, (low, high, default) in _LIMITS.items():
        number = limits.get(key, default)
        if type(number) is not int or not low <= number <= high:
            raise Stop(code, f"{key} must be an integer from {low} to {high}")
        values[key] = number
    if not isinstance(raw["probes"], dict) or len(raw["probes"]) > 256:
        raise Stop(code, "probes must be an object with at most 256 entries")
    probes = {}
    for name, entry in raw["probes"].items():
        if not _NAME.fullmatch(name):
            raise Stop(code, "a probe ID is not valid")
        _object(entry, {"base", "candidate"}, set(), code, "a probe entry")
        probes[name] = {"base": _side(entry["base"], "a release entry"), "candidate": _side(entry["candidate"], "a release entry")}
    return Registry(_absolute(raw.get("runner", "/usr/bin/bwrap"), "runner"),
                    _absolute(raw["postgres"], "postgres") if "postgres" in raw else "", values, probes, root)


@dataclass(frozen=True)
class Staged:
    """Trusted probe files, read once so that planning and execution use the same bytes."""

    files: dict[str, bytes]
    versions: dict[str, str]


def stage_probes(registry: Registry, selected: list[str]) -> tuple[Staged, list[str]]:
    """Read the files of the selected probes. Return them with the probes that are not usable."""
    directory = registry.directory / "probes"
    files: dict[str, bytes] = {}
    names: dict[str, set[str]] = {}
    unusable, versions = [], {}
    try:
        listed = sorted(n for n in os.listdir(directory) if n.endswith(".py"))
    except OSError:
        listed = []
    if len(listed) > 256:
        raise Stop("REGISTRY_INVALID", "the probe directory holds too many files")
    for name in listed:  # helpers are staged too, because probes may import each other
        files[name] = read_trusted(registry.directory, f"probes/{name}", "PROBE_MISSING", "REGISTRY_INVALID", MAX_PROBE_FILE)
        try:
            tree = ast.parse(files[name])
            names[name] = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
        except (SyntaxError, ValueError, RecursionError):
            names[name] = set()
    for probe in selected:
        sides = registry.probes.get(probe)
        wanted = [t.split(":") for s in sides.values() for t in (s.probe, s.fixture)] if sides else []
        if not wanted or any(function not in names.get(f"{module}.py", ()) for module, function in wanted):
            unusable.append(probe)
            continue
        material = hashlib.sha256(repr([(k, sides[k]) for k in sorted(sides)]).encode())
        for name in listed:
            material.update(f"{name}\0{len(files[name])}\0".encode() + files[name])
        versions[probe] = material.hexdigest()
    return Staged(files, versions), unusable
