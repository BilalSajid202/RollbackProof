"""The three operations: plan, check and clean."""

from __future__ import annotations

import re
import signal
from pathlib import Path

from .config import MAX_PROFILE, config_directory, load_profile, load_registry, read_trusted
from .execution import Execution
from .model import Finding, Result, Stop
from .planner import Plan, build
from .strictjson import JsonProblem, loads
from .workspace import Workspace, interrupted_runs

_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def _prepare(profile_name: str) -> Plan:
    root = config_directory()
    profile = load_profile(root, profile_name)
    return build(profile, load_registry(root), Path.cwd())


def _scope(prepared: Plan) -> dict:
    scope = prepared.scope()
    if runs := interrupted_runs():
        scope["interrupted_runs"] = runs
    return scope


def plan(profile_name: str) -> Result:
    prepared = _prepare(profile_name)
    findings = [*prepared.findings, *(Finding(cell.code, cell=cell.name) for cell in prepared.cells)]
    scope = _scope(prepared)
    scope["unavailable_inputs"] = sorted({f.code for f in prepared.findings_of("incomplete")})
    return Result("plan", findings, scope)


def _evidence(prepared: Plan, evidence_id: str) -> str:
    """Accept a ProofRun evidence ID only when its record names both releases of this run (SRS section 8)."""
    data = read_trusted(prepared.registry.directory, f"evidence/{evidence_id}.json", "EVIDENCE_MISMATCH", "EVIDENCE_MISMATCH", MAX_PROFILE)
    try:
        value = loads(data)
    except JsonProblem:
        value = None
    if value != {"schema_version": 1, "evidence_id": evidence_id, **prepared.commits} or type(value["schema_version"]) is not int \
            or len(prepared.commits) != 2 or not all(re.fullmatch(r"[0-9a-f]{40,64}", c) for c in prepared.commits.values()):
        raise Stop("EVIDENCE_MISMATCH")
    return evidence_id


def _rows(prepared: Plan, outcomes: dict) -> tuple[list[dict], list[dict]]:
    completed, skipped = [], []
    for cell in prepared.cells:
        for probe in prepared.profile.probes:
            report = outcomes.get((cell.name, probe))
            if report is None:
                skipped.append({"cell": cell.name, "probe": probe})
                continue
            row = {"cell": cell.name, "probe": probe, "outcome": report["status"]}
            row.update({k: report[k] for k in ("phase", "reason") if report[k]})
            row.update(assertions=report.get("assertions", 0), milliseconds=report["milliseconds"])
            completed.append(row)
    return completed, skipped


def check(profile_name: str, plan_id: str = "", evidence_id: str = "") -> Result:
    prepared = _prepare(profile_name)
    findings, scope, outcomes = list(prepared.findings), _scope(prepared), {}
    if evidence_id:
        scope["proofrun_evidence"] = _evidence(prepared, evidence_id)
    if plan_id and scope.get("plan_id") != plan_id:
        findings.append(Finding("PLAN_CHANGED"))
        prepared.blocked = True
    if prepared.blocked:
        findings += [Finding("CELL_NOT_EXECUTED", cell=cell.name) for cell in prepared.cells]
    else:
        workspace, execution = None, None
        try:
            workspace = Workspace.create(prepared.git.root)
            scope["run_id"] = workspace.run_id
            execution = Execution(prepared, prepared.sandbox, workspace)
            execution.run()
            findings += execution.findings
            findings += _moved(prepared)
        except KeyboardInterrupt:
            # Whatever was observed so far does not add up to an evaluation.
            findings, execution = [Finding("INTERRUPTED")], None
        finally:
            findings += _clean_up(workspace)
        outcomes = execution.outcomes if execution else {}
    scope["completed"], scope["skipped"] = _rows(prepared, outcomes)
    scope["unavailable_inputs"] = sorted({f.code for f in prepared.findings_of("incomplete")})
    return Result("check", findings, scope)


def _moved(prepared: Plan) -> list[Finding]:
    moved = []
    for release, commit in prepared.commits.items():
        try:
            current = prepared.git.resolve(getattr(prepared.profile, release))
        except Stop:
            current = ""
        if current != commit:
            moved.append(Finding("REFERENCE_MOVED", references=(release,)))
    return moved


def _clean_up(workspace: Workspace | None) -> list[Finding]:
    """Cleanup is bounded, so a second interruption may not stop it halfway."""
    if workspace is None:
        return []
    previous = {number: signal.signal(number, signal.SIG_IGN) for number in _SIGNALS}
    try:
        workspace.destroy()
        return []
    except (Stop, OSError) as problem:
        return [problem.finding if isinstance(problem, Stop) else Finding("CLEANUP_INCOMPLETE")]
    finally:
        workspace.release()
        for number, handler in previous.items():
            signal.signal(number, handler)


def clean(run_id: str) -> Result:
    workspace = Workspace.reopen(run_id)
    return Result("clean", _clean_up(workspace), {"run_id": run_id})
