"""Verdict precedence and output (SRS section 5, DPQ-04, DPQ-05)."""

from __future__ import annotations

import json

from . import __version__
from .catalog import CATALOG
from .model import Finding, Result

SCHEMA_VERSION = 1
SUMMARY_LIMIT = 4 * 1024
REFERENCE_LIMIT = 20
EXIT = {"PASS": 0, "FAIL": 1, "INVALID": 2, "INCOMPLETE": 3, "ERROR": 4, "REVIEW": 5}
OPERATIONS = ("plan", "check", "clean", "unknown")
_PRECEDENCE = (("error", "ERROR"), ("invalid", "INVALID"), ("block", "FAIL"), ("incomplete", "INCOMPLETE"), ("review", "REVIEW"))


def clean(value: str, limit: int = 256) -> str:
    """Keep printable text only, so names cannot carry terminal sequences."""
    text = "".join(c if c.isprintable() else "?" for c in value.encode("utf-8", "replace").decode("utf-8"))
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _clean_tree(value):
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, dict):
        return {clean(str(k)): _clean_tree(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean_tree(v) for v in value]
    return value


def verdict_of(findings: list[Finding]) -> str:
    present = {CATALOG[f.code].disposition for f in findings}
    return next((verdict for disposition, verdict in _PRECEDENCE if disposition in present), "PASS")


def coverage_of(findings: list[Finding]) -> bool:
    return not {"error", "invalid", "incomplete"} & {CATALOG[f.code].disposition for f in findings}


def _summary(result: Result) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "product": "rollbackproof",
        "operation": result.operation,
        "verdict": verdict_of(result.findings),
        "coverage_complete": coverage_of(result.findings),
        "codes": sorted({f.code for f in result.findings}),
        "finding_count": len(result.findings),
    }


def _describe(finding: Finding) -> dict:
    entry = CATALOG[finding.code]
    item = {"code": finding.code, "disposition": entry.disposition, "explanation": entry.explanation, "check": entry.check}
    for key in ("cell", "probe", "phase", "reason", "detail"):
        if getattr(finding, key):
            item[key] = clean(getattr(finding, key))
    if finding.references:
        item["references"] = [clean(r) for r in finding.references[:REFERENCE_LIMIT]]
        if len(finding.references) > REFERENCE_LIMIT:
            item["references"].append(f"and {len(finding.references) - REFERENCE_LIMIT} more")
    return item


def _text(value: dict) -> str:
    lines = [f"RollbackProof {value['operation']}: {value['verdict']}",
             f"Coverage complete: {'yes' if value['coverage_complete'] else 'no'}",
             f"Findings: {value['finding_count']}"]
    for item in value["findings"]:
        place = ", ".join(f"{k} {item[k]}" for k in ("cell", "probe", "phase", "reason") if k in item)
        lines += ["", f"{item['code']} ({item['disposition']})" + (f": {place}" if place else ""), f"  {item['explanation']}"]
        if "detail" in item:
            lines.append(f"  Detail: {item['detail']}")
        lines += [f"  See: {reference}" for reference in item.get("references", ())]
        lines.append(f"  Check: {item['check']}")
    lines += ["", "Scope"]

    def walk(node, indent: int) -> None:
        pad = "  " * indent
        for key, item in node.items():
            if isinstance(item, dict) and item:
                lines.append(f"{pad}{key}:")
                walk(item, indent + 1)
            elif isinstance(item, list) and item and isinstance(item[0], dict):
                lines.append(f"{pad}{key}:")
                lines.extend(f"{pad}  - " + ", ".join(f"{k} {_plain(v)}" for k, v in row.items()) for row in item)
            else:
                lines.append(f"{pad}{key}: {_plain(item)}")

    walk(value["scope"], 1)
    return "\n".join(lines) + "\n"


def _plain(value) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return ", ".join(_plain(v) for v in value) or "none"
    if isinstance(value, dict):
        return ", ".join(f"{k} {_plain(v)}" for k, v in value.items()) or "none"
    return "none" if value is None or value == "" else str(value)


def render(result: Result, form: str, brief: bool) -> tuple[bytes, int]:
    value = _summary(result)
    if brief:
        data = json.dumps(value, ensure_ascii=False).encode() + b"\n"
        if len(data) > SUMMARY_LIMIT:
            # A confirmed failure must not turn into a mere gap, so only non-failures are replaced.
            verdict = value["verdict"] if value["verdict"] in ("ERROR", "INVALID", "FAIL") else "INCOMPLETE"
            value.update(verdict=verdict, coverage_complete=False, codes=["SUMMARY_LIMIT"])
            data = json.dumps(value).encode() + b"\n"
        return data, EXIT[value["verdict"]]
    ordered = sorted(result.findings, key=lambda f: (f.code, f.cell, f.probe, f.phase, f.reason, f.detail, f.references))
    value["findings"] = [_describe(f) for f in ordered]
    value["scope"] = _clean_tree({"product_version": __version__, **result.scope})
    text = _text(value) if form == "text" else json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    return text.encode(), EXIT[value["verdict"]]
