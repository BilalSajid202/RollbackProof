"""The three operations: plan, check and clean."""

from __future__ import annotations

from pathlib import Path

from .config import config_directory, load_profile, load_registry
from .model import Finding, Result
from .planner import Plan, build


def _prepare(profile_name: str) -> Plan:
    root = config_directory()
    profile = load_profile(root, profile_name)
    return build(profile, load_registry(root), Path.cwd())


def plan(profile_name: str) -> Result:
    prepared = _prepare(profile_name)
    findings = [*prepared.findings, *(Finding(cell.code, cell=cell.name) for cell in prepared.cells)]
    return Result("plan", findings, prepared.scope())
