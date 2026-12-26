"""Consumer-side check of the restricted summary, for local automation and adapters."""

from __future__ import annotations

from .catalog import CATALOG
from .report import EXIT, SCHEMA_VERSION, SUMMARY_LIMIT
from .strictjson import JsonProblem, loads

KEYS = {"schema_version", "product", "operation", "verdict", "coverage_complete", "codes", "finding_count"}
UNVERIFIED = "unverified"


def check_summary(stdout: bytes, exit_code: int, operation: str) -> str:
    """Return the verdict, or ``unverified`` when the result cannot be trusted."""
    if len(stdout) > SUMMARY_LIMIT or not stdout.endswith(b"\n") or stdout.count(b"\n") != 1:
        return UNVERIFIED
    try:
        value = loads(stdout)
    except JsonProblem:
        return UNVERIFIED
    if not isinstance(value, dict) or set(value) != KEYS:
        return UNVERIFIED
    codes, count, verdict = value["codes"], value["finding_count"], value["verdict"]
    if not (
        type(value["schema_version"]) is int and value["schema_version"] == SCHEMA_VERSION
        and value["product"] == "rollbackproof" and value["operation"] == operation
        and isinstance(verdict, str) and EXIT.get(verdict) == exit_code
        and type(value["coverage_complete"]) is bool
        and isinstance(codes, list) and all(isinstance(c, str) and c in CATALOG for c in codes)
        and codes == sorted(set(codes))
        and type(count) is int and count >= len(codes) and (count == 0) == (not codes)
        and (verdict not in ("PASS", "REVIEW") or value["coverage_complete"])
        and (verdict not in ("INCOMPLETE", "INVALID", "ERROR") or not value["coverage_complete"])
    ):
        return UNVERIFIED
    # The codes must support the verdict they come with.
    kinds = {CATALOG[c].disposition for c in codes}
    if "SUMMARY_LIMIT" not in codes:
        expected = next((v for d, v in (("error", "ERROR"), ("invalid", "INVALID"), ("block", "FAIL"),
                                        ("incomplete", "INCOMPLETE"), ("review", "REVIEW")) if d in kinds), "PASS")
        if verdict != expected:
            return UNVERIFIED
    return verdict
