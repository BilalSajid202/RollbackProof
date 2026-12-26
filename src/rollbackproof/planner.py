"""Compatibility matrix and prerequisites. Planning runs no project code (DP-01, DP-02, DP-08)."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import __version__
from .config import STRATEGIES, Profile, Registry, Side, Staged, stage_probes
from .environments import Environment, compare_lock, inspect, supported_host, visible_root
from .gitio import Git
from .model import Finding, Stop
from .process import run
from .sandbox import Sandbox


@dataclass(frozen=True)
class Cell:
    name: str
    release: str  # base or candidate
    schema: str  # A, B or W (B after candidate writes)
    code: str  # informational code used by a plan
    failure: str  # code used when a probe fails here


CELLS = {c.name: c for c in (
    Cell("A/A", "base", "A", "CELL_OLD_CODE_OLD_SCHEMA", "BASE_CONTROL_FAILED"),
    Cell("B/B", "candidate", "B", "CELL_NEW_CODE_NEW_SCHEMA", "CANDIDATE_CONTROL_FAILED"),
    Cell("A/B", "base", "B", "CELL_OLD_CODE_NEW_SCHEMA", "OLD_CODE_NEW_SCHEMA"),
    Cell("B/A", "candidate", "A", "CELL_NEW_CODE_OLD_SCHEMA", "NEW_CODE_OLD_SCHEMA"),
    Cell("A/B after B writes", "base", "W", "CELL_ROLLBACK_AFTER_WRITE", "ROLLBACK_AFTER_WRITE"),
)}
ROLLBACK = "A/B after B writes"
_ORDER = {"schema_first": ["migrate", "replace processes"], "code_first": ["replace processes", "migrate"],
          "mixed": ["migrate and replace processes in any order"]}


def mandatory(strategy: str, rollback: bool) -> list[Cell]:
    names = ["A/A", "B/B", *STRATEGIES[strategy], *([ROLLBACK] if rollback else [])]
    return [CELLS[name] for name in names]


@dataclass
class Plan:
    profile: Profile
    registry: Registry
    git: Git | None = None
    commits: dict[str, str] = field(default_factory=dict)
    environments: dict[str, Environment] = field(default_factory=dict)
    sides: dict[str, dict[str, Side]] = field(default_factory=dict)  # release -> probe -> side
    probes: list[str] = field(default_factory=list)  # usable probes in profile order
    staged: Staged | None = None
    engine_version: str = ""
    findings: list[Finding] = field(default_factory=list)
    blocked: bool = False  # nothing can be executed
    sandbox: Sandbox | None = None

    @property
    def cells(self) -> list[Cell]:
        return mandatory(self.profile.strategy, self.profile.rollback)

    @property
    def identity(self) -> str:
        """Digest of everything that decides what a check would execute."""
        profile = self.profile
        value = [__version__, self.commits, profile.engine, self.engine_version, profile.strategy, profile.rollback, list(profile.probes),
                 self.staged.versions if self.staged else {}, self.registry.limits, self.registry.runner, self.registry.postgres,
                 {k: [e.interpreter, e.python, e.sqlite, e.digest] for k, e in self.environments.items()}]
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def runtime(self, release: str) -> Side:
        return next(iter(self.sides[release].values()))

    def scope(self) -> dict:
        profile = self.profile
        required = [c.name for c in self.cells]
        scope = {
            "profile": profile.name, "strategy": profile.strategy, "deployment_order": _ORDER[profile.strategy],
            "rollback": "requested" if profile.rollback else "untested",
            "engine": {"name": profile.engine, "version": self.engine_version or "unknown"},
            "releases": {}, "probes": {p: (self.staged.versions.get(p, "unavailable") if self.staged else "unavailable")
                                       for p in profile.probes},
            "cells": [{"cell": c.name, "release": c.release, "schema": c.schema, "probes": list(profile.probes)} for c in self.cells],
            "omitted_cells": [{"cell": name, "reason": "rollback is disabled, so rollback is untested" if name == ROLLBACK
                               else "not required by the strategy, so untested"} for name in CELLS if name not in required],
            "database_recipe": recipe(profile),
        }
        for release in ("base", "candidate"):
            environment = self.environments.get(release)
            scope["releases"][release] = {
                "reference": getattr(profile, release), "commit": self.commits.get(release, "unavailable"),
                "python": environment.python if environment else "unavailable",
                "dependencies": environment.digest if environment else "unavailable",
                "dependency_count": len(environment.packages) if environment else 0,
                "lock": (self.runtime(release).lock or "not supplied") if self.sides.get(release) else "unavailable",
            }
        if not self.blocked and not self.findings_of("incomplete"):
            scope["plan_id"] = self.identity
        return scope

    def findings_of(self, disposition: str) -> list[Finding]:
        from .catalog import CATALOG

        return [f for f in self.findings if CATALOG[f.code].disposition == disposition]


def recipe(profile: Profile) -> list[str]:
    steps = ["create a private " + ("SQLite file" if profile.engine == "sqlite" else "PostgreSQL cluster with a restricted role"),
             "apply the base migrations from zero", "load the synthetic records with base code", "keep this state as schema A",
             "apply the candidate migrations to a copy and keep it as schema B"]
    if profile.rollback:
        steps.append("write representative rows with candidate code to a copy of schema B")
    return [*steps, "give each probe a fresh copy of its state"]


def private_paths(git: Git, registry: Registry) -> tuple[str, ...]:
    """Host directories that must never be visible to application code."""
    paths = {os.path.expanduser("~"), str(git.root), str(registry.directory)}
    return tuple(sorted(paths | {os.path.realpath(p) for p in paths}))


def _postgres(directory: str, private: tuple[str, ...]) -> str:
    if not directory:
        raise Stop("ENGINE_UNAVAILABLE", "the registry names no PostgreSQL directory")
    if any(not os.access(os.path.join(directory, name), os.X_OK) for name in ("postgres", "initdb", "psql")):
        raise Stop("ENGINE_UNAVAILABLE")
    visible_root(os.path.dirname(directory), private)
    try:
        done = run([os.path.join(directory, "postgres"), "-V"], env={"LC_ALL": "C"}, timeout=20, max_output=4096)
    except OSError:
        raise Stop("ENGINE_UNAVAILABLE") from None
    match = re.search(r"\(PostgreSQL\) (\d+)(\.\d+)?", done.stdout.decode("ascii", "replace"))
    if not done.ok or match is None or int(match[1]) < 13:
        raise Stop("ENGINE_UNAVAILABLE", "PostgreSQL 13 or later is required")
    return match[1] + (match[2] or "")


def build(profile: Profile, registry: Registry, directory: Path) -> Plan:
    """Collect every missing prerequisite instead of stopping at the first one."""
    plan = Plan(profile, registry)

    def attempt(function, *args, fatal: bool = True):
        try:
            return function(*args)
        except Stop as stop:
            plan.findings.append(stop.finding)
            plan.blocked |= fatal
            return None

    if not supported_host():
        attempt(_raise, "PLATFORM_UNSUPPORTED")
    plan.staged, unusable = stage_probes(registry, list(profile.probes))
    plan.probes = [p for p in profile.probes if p not in unusable]
    plan.findings += [Finding("PROBE_MISSING", probe=p) for p in unusable]
    plan.blocked |= not plan.probes
    for release in ("base", "candidate"):
        plan.sides[release] = {p: registry.probes[p][release] for p in plan.probes}
        if len({s.runtime for s in plan.sides[release].values()}) > 1:
            raise Stop("REGISTRY_INVALID", "selected probes disagree on the environment of one release")

    plan.git = attempt(Git, directory)
    if plan.git is not None:
        _refuse_nested(plan.git, registry)
        for release in ("base", "candidate"):
            commit = attempt(plan.git.resolve, getattr(profile, release))
            if commit:
                plan.commits[release] = commit
                attempt(plan.git.tree, commit)
        if any(plan.git.names_checkout(getattr(profile, r), c) for r, c in plan.commits.items()) and attempt(plan.git.is_dirty):
            attempt(_raise, "DIRTY_INPUT")
        if len(plan.commits) == 2 and len(set(plan.commits.values())) == 1:
            plan.findings.append(Finding("RELEASES_IDENTICAL"))

    private = private_paths(plan.git, registry) if plan.git else (os.path.expanduser("~"),)
    for release in ("base", "candidate"):
        if plan.probes:
            attempt(_environment, plan, release, private)
    if profile.engine == "postgres":
        plan.engine_version = attempt(_postgres, registry.postgres, private) or ""
    elif len(plan.environments) == 2:
        versions = [plan.environments[r].sqlite for r in ("base", "candidate")]
        if not all(versions):
            attempt(_raise, "ENGINE_UNAVAILABLE", "a release interpreter has no SQLite support")
        plan.engine_version = " and ".join(dict.fromkeys(v for v in versions if v))
    plan.sandbox = attempt(Sandbox, registry.runner, private)
    if plan.sandbox is not None:
        for environment in {e.roots: e for e in plan.environments.values()}.values():
            attempt(plan.sandbox.verify, environment.interpreter, environment.roots)
            if plan.blocked:
                break
    return plan


def _raise(code: str, detail: str = "") -> None:
    raise Stop(code, detail)


def _refuse_nested(git: Git, registry: Registry) -> None:
    if Path(os.path.realpath(registry.directory)).is_relative_to(os.path.realpath(git.root)):
        raise Stop("REGISTRY_INVALID", "the trusted directory lies inside the examined repository")


def _environment(plan: Plan, release: str, private: tuple[str, ...]) -> None:
    """Check one release and name it in any finding, because both can have the same problem."""
    try:
        _inspect_release(plan, release, private)
    except Stop as stop:
        stop.finding = replace(stop.finding, references=(f"{release} release", *stop.finding.references))
        raise


def _inspect_release(plan: Plan, release: str, private: tuple[str, ...]) -> None:
    side = plan.runtime(release)
    environment = inspect(side.interpreter, private)
    plan.environments[release] = environment
    if "django" not in environment.packages:
        raise Stop("DEPENDENCY_MISSING", "Django is not installed")
    if plan.profile.engine == "postgres" and not {"psycopg", "psycopg2", "psycopg2-binary"} & set(environment.packages):
        raise Stop("DEPENDENCY_MISSING", "no PostgreSQL driver is installed")
    if plan.git and release in plan.commits:
        if side.lock:
            compare_lock(environment, side.lock, plan.git.read(plan.commits[release], side.lock))
        if side.source_root != "." and not any(p.startswith(side.source_root + "/") for p in plan.git.tree(plan.commits[release])):
            raise Stop("SOURCE_UNSUPPORTED", "the registered source root is not part of the commit")
