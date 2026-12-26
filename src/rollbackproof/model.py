"""Shared values: findings, results and the controlled stop."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Finding:
    code: str
    cell: str = ""
    probe: str = ""
    phase: str = ""
    reason: str = ""
    references: tuple[str, ...] = ()
    detail: str = ""  # a fixed phrase from this package, never input


@dataclass
class Result:
    operation: str
    findings: list[Finding] = field(default_factory=list)
    scope: dict = field(default_factory=dict)


class Stop(Exception):
    """End the operation with one finding. The message never quotes input."""

    def __init__(self, code: str, detail: str = "", **fields) -> None:
        super().__init__(code)
        self.finding = Finding(code, detail=detail, **fields)
