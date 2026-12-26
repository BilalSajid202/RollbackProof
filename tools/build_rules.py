"""Write docs/RULES.md from the catalog. The test suite fails when the file is out of date."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rollbackproof.catalog import CATALOG  # noqa: E402

TITLES = {"block": "Blocking (FAIL)", "incomplete": "Incomplete coverage (INCOMPLETE)", "review": "Advice (REVIEW)",
          "invalid": "Invalid input (INVALID)", "error": "Infrastructure (ERROR)", "info": "Information (no effect on the verdict)"}


def text() -> str:
    lines = ["# Rule catalog", "",
             "Every code RollbackProof can report. If several apply, the verdict follows the order ERROR, INVALID, FAIL,",
             "INCOMPLETE, REVIEW, PASS. The coverage flag is reported separately.", ""]
    for disposition, title in TITLES.items():
        lines += [f"## {title}", "", "| Code | Meaning | What to check |", "| --- | --- | --- |"]
        lines += [f"| `{code}` | {e.explanation} | {e.check} |" for code, e in sorted(CATALOG.items()) if e.disposition == disposition]
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    (ROOT / "docs/RULES.md").write_text(text(), encoding="utf-8", newline="\n")
