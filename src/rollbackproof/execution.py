"""Run lifecycle: states, controls, mixed cells and rollback (DP-04 to DP-07)."""

from __future__ import annotations

import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field

from .engines import Postgres, SQLite
from .model import Finding, Stop
from .planner import ROLLBACK, Cell, Plan
from .sandbox import Sandbox
from .workspace import Workspace

_DIRECT = {"skipped": "PROBE_SKIPPED", "no_assertions": "PROBE_NO_ASSERTIONS", "timeout": "PROBE_TIMEOUT", "memory": "PROBE_MEMORY_LIMIT",
           "changed": "PROBE_CHANGED_SCHEMA", "mismatch": "SCHEMA_MISMATCH", "invalid": "RESULT_INVALID"}


@dataclass
class State:
    name: str
    schema: str
    tables: dict = field(default_factory=dict)


class Execution:
    def __init__(self, plan: Plan, sandbox: Sandbox, workspace: Workspace) -> None:
        self.plan, self.sandbox, self.workspace = plan, sandbox, workspace
        self.findings: list[Finding] = []
        self.outcomes: dict[tuple[str, str], dict] = {}
        self.states: dict[str, State] = {}
        self.models: dict[str, dict] = {}
        self.deadline = time.monotonic() + plan.registry.limits["run_seconds"]
        root = workspace.root
        self.engine = SQLite(root) if plan.profile.engine == "sqlite" else Postgres(root, sandbox, plan.registry.postgres)

    # Children -----------------------------------------------------------

    def _step(self, release: str, state: str, step: str, limit: float = float("inf"), **config) -> dict:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise Stop("RUN_TIMEOUT")
        side, environment = self.plan.runtime(release), self.plan.environments[release]
        database, binds = self.engine.access(state)
        root = self.workspace.root
        report = self.sandbox.step(
            side.interpreter, environment.roots,
            {"step": step, "settings": side.settings, "source_root": side.source_root, "environment": dict(side.environment),
             "database": database, "vendor": self.engine.vendor, "memory": self.plan.registry.limits["memory_mb"] << 20, **config},
            binds=[*binds, ("--ro-bind", str(root / "source" / release), "/source"), ("--ro-bind", str(root / "probes"), "/probes")],
            timeout=min(left, limit))
        if report["status"] == "timeout" and left < limit:
            raise Stop("RUN_TIMEOUT")
        return report

    # Lifecycle ----------------------------------------------------------

    def run(self) -> None:
        try:
            self._prepare()
            if self._build_base():
                self._build_candidate()
                cells = self.plan.cells
                self._run_cells([c for c in cells if c.name in ("A/A", "B/B")])
                self._run_cells([c for c in cells if c.name in ("A/B", "B/A")])
                if any(c.name == ROLLBACK for c in cells):
                    self._write_with_candidate()
                    self._run_cells([c for c in cells if c.name == ROLLBACK])
        except Stop as stop:
            self.findings.append(stop.finding)
        finally:
            self.engine.stop()
        self._evaluate()

    def _prepare(self) -> None:
        root = self.workspace.root
        (root / "source").mkdir()
        for release, commit in self.plan.commits.items():
            self.plan.git.materialize(commit, root / "source" / release)
        (root / "probes").mkdir()
        for name, data in self.plan.staged.files.items():
            (root / "probes" / name).write_bytes(data)
        self.engine.start()

    def _places(self, report: dict, release: str) -> tuple[str, ...]:
        """Name where a step stopped. Only files of the commit and staged probe files are accepted, never other text."""
        known = {"probes": self.plan.staged.files, "source": self.plan.git.tree(self.plan.commits[release])}
        words, found = {"probes": "probe file", "source": "release file"}, []
        places = report.get("places")
        for place in places if isinstance(places, list) else []:
            if isinstance(place, list) and len(place) == 3 and place[0] in ("probes", "source") and isinstance(place[1], str) \
                    and place[1] in known[place[0]] and type(place[2]) is int:
                found.append(f"{words[place[0]]} {place[1]}, line {place[2]}")
        return tuple(found[:2])

    def _failed(self, report: dict, codes: dict[str, str], release: str, cell: str = "", probe: str = "",
                references: tuple[str, ...] = ()) -> None:
        """Report a preparation step that did not pass."""
        status, phase, reason = report["status"], report["phase"], report["reason"]
        if status == "invalid":
            code = "RESULT_INVALID"
        elif status == "limitation":
            code = "ENGINE_LIMITATION"
        elif status == "settings":
            code = "MIGRATIONS_DISABLED" if reason == "MIGRATIONS_DISABLED" else "SETTINGS_UNSUPPORTED"
        else:
            code = codes.get(phase, codes["other"])
        self.findings.append(Finding(code, cell=cell, probe=probe, phase=phase, reason=reason,
                                     references=(*references, *self._places(report, release))))

    def _migrate(self, release: str, name: str, cell: str) -> State | None:
        base = release == "base"
        report = self._step(release, name, "migrate")
        if report["status"] != "passed":
            migration = report.get("migration", "")
            self._failed(report, {"startup": "BASE_STARTUP_FAILED" if base else "CANDIDATE_STARTUP_FAILED",
                                  "other": "BASE_MIGRATION_FAILED" if base else "MIGRATION_FAILED"}, release, cell=cell,
                         references=(f"migration {migration}",) if isinstance(migration, str) and migration else ())
            return None
        self.models[release] = report["models"]
        engine = report["project_engine"]
        if engine and engine != self.engine.vendor:
            self.findings.append(Finding("ENGINE_DIFFERS", references=(release,)))
        return State(name, report["schema"], report["tables"])

    def _load(self, release: str, state: State, cell: str) -> bool:
        sides = self.plan.sides[release]
        loaders = list(dict.fromkeys(side.fixture for side in sides.values()))
        report = self._step(release, state.name, "fixture", callables=loaders)
        if report["status"] == "passed":
            if report["schema"] != state.schema:
                raise Stop("SCHEMA_MISMATCH", cell=cell)
            return True
        index = report.get("index")
        loader = loaders[index] if type(index) is int and 0 <= index < len(loaders) else ""
        probe = next((p for p, side in sides.items() if side.fixture == loader), "")
        if report["status"] == "no_rows" and release == "candidate":
            self.findings.append(Finding("ROLLBACK_NO_WRITES", cell=cell, probe=probe))
        else:
            self._failed(report, {"other": "FIXTURE_FAILED"}, release, cell=cell, probe=probe)
        return False

    def _build_base(self) -> bool:
        state = self._migrate("base", self.engine.create(), "A/A")
        if state is None or not self._load("base", state, "A/A"):
            return False
        self.engine.seal(state.name)
        self.states["A"] = state
        return True

    def _build_candidate(self) -> None:
        """Upgrade a copy that holds data. The original stays available for the controls."""
        state = self._migrate("candidate", self.engine.fork(self.states["A"].name), "B/B")
        if state is not None:
            self.engine.seal(state.name)
            self.states["B"] = state

    def _write_with_candidate(self) -> None:
        source = self.states.get("B")
        if source is None:
            return
        state = State(self.engine.fork(source.name), source.schema, source.tables)
        if self._load("candidate", state, ROLLBACK):
            self.engine.seal(state.name)
            self.states["W"] = state

    def _run_cells(self, cells: list[Cell]) -> None:
        """Run independent probes side by side. Each one owns a fresh copy of its state."""
        jobs = [(cell, probe) for cell in cells if cell.schema in self.states for probe in self.plan.probes]
        running: dict[Future, tuple[Cell, str, str]] = {}
        limit = self.plan.registry.limits["parallel_probes"]
        with ThreadPoolExecutor(limit) as pool:
            try:
                while jobs or running:
                    while jobs and len(running) < limit:
                        cell, probe = jobs.pop(0)
                        name = self.engine.fork(self.states[cell.schema].name)
                        running[pool.submit(self._run_probe, cell, probe, name)] = cell, probe, name
                    for future in wait(running, return_when=FIRST_COMPLETED).done:
                        cell, probe, name = running.pop(future)
                        self.outcomes[cell.name, probe] = future.result()
                        self.engine.drop(name)
            except BaseException:
                self.sandbox.cancel.set()  # the pool waits for its threads, so their children must end now
                raise

    def _run_probe(self, cell: Cell, probe: str, name: str) -> dict:
        side, began = self.plan.sides[cell.release][probe], time.monotonic()
        report = self._step(cell.release, name, "probe", self.plan.registry.limits["probe_seconds"], callable=side.probe,
                            arguments=list(side.arguments), schema=self.states[cell.schema].schema)
        if report["status"] == "passed" and (type(report.get("assertions")) is not int or report["assertions"] < 1):
            report = {"status": "invalid", "phase": "", "reason": "RESULT_INVALID"}
        return {**report, "milliseconds": round((time.monotonic() - began) * 1000)}

    # Attribution --------------------------------------------------------

    def _passed(self, cell: str, probe: str) -> bool:
        return self.outcomes.get((cell, probe), {}).get("status") == "passed"

    def _evaluate(self) -> None:
        for cell in self.plan.cells:
            gaps, failed = tuple(self._gaps(cell)), False
            missing = [p for p in self.plan.probes if (cell.name, p) not in self.outcomes]
            if missing:
                self.findings.append(Finding("CELL_NOT_EXECUTED", cell=cell.name))
            for probe in self.plan.probes:
                report = self.outcomes.get((cell.name, probe))
                if report is None or report["status"] == "passed":
                    continue
                place = {"cell": cell.name, "probe": probe, "phase": report["phase"], "reason": report["reason"]}
                where = self._places(report, cell.release)
                if report["status"] in _DIRECT:
                    self.findings.append(Finding(_DIRECT[report["status"]], references=where, **place))
                    continue
                healthy = self._passed("A/A", probe) and (cell.name == "B/B" or self._passed("B/B", probe))
                if cell.name == "A/A" or healthy:
                    self.findings.append(Finding(cell.failure, references=(*gaps, *where), **place))
                    failed = True
                else:
                    self.findings.append(Finding("ATTRIBUTION_WITHHELD", references=where, **place))
            covered = cell.name == ROLLBACK and any(c.name == "A/B" for c in self.plan.cells)  # the same gaps, already reported
            if gaps and not failed and not covered and not missing:
                self.findings.append(Finding("SCHEMA_GAP", cell=cell.name, references=gaps))

    def _gaps(self, cell: Cell) -> list[str]:
        """Compare the models of a release with the schema it meets, for tables no probe may have touched."""
        own = {"base": "A", "candidate": "B"}[cell.release]
        met = "B" if cell.schema == "W" else cell.schema
        if met not in self.states or cell.release not in self.models:
            return []
        models = self.models[cell.release]
        found = _compare(models, self.states[met].tables)
        if met != own and own in self.states:
            before, after = self.states[own].tables, self.states[met].tables
            known = set(_compare(models, before))
            found = [gap for gap in found if gap not in known]
            found += [f"column {table}.{c} is stricter: it became required" for table, columns in sorted(models.items()) for c in columns
                      if after.get(table, {}).get(c) and before.get(table, {}).get(c) is False]
        return found


def _compare(models: dict[str, list[str]], tables: dict[str, dict[str, bool]]) -> list[str]:
    gaps = []
    for table, columns in sorted(models.items()):
        if table not in tables:
            gaps.append(f"table {table} is missing")
            continue
        gaps += [f"column {table}.{c} is missing" for c in columns if c not in tables[table]]
        gaps += [f"column {table}.{c} is required but unknown to the release" for c, needed in sorted(tables[table].items())
                 if needed and c not in columns]
    return gaps
