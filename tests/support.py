"""Build the reference repository and configuration for a test."""

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REFERENCE = HERE / "reference"
SOURCE = str(HERE.parent / "src")
PYTHON = {"base": "/opt/envs/base/bin/python", "candidate": "/opt/envs/candidate/bin/python"}
POSTGRES = str(max(Path("/usr/lib/postgresql").glob("*/bin"), key=lambda p: int(p.parent.name), default=Path("/absent/bin")))
PROBES = {"customer_read": "read", "customer_insert": "insert", "invoice_worker": "work"}


def git(repository, *args):
    env = {"PATH": os.environ["PATH"], "HOME": "/nonexistent", "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
           "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"}
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main", *args],
                          cwd=repository, env=env, check=True, capture_output=True, text=True).stdout.strip()


def commit(repository, message="change"):
    git(repository, "add", "-A")
    git(repository, "commit", "-q", "--allow-empty", "-m", message)
    return git(repository, "rev-parse", "HEAD")


class Project:
    """A repository with a tagged base release, a candidate commit and matching trusted configuration."""

    def __init__(self, folder, config, variant="additive", engine="sqlite"):
        self.path, self.config = folder / "checkout", config
        shutil.copytree(REFERENCE / "base", self.path, ignore=shutil.ignore_patterns("__pycache__"))
        git(self.path, "init", "-q")
        self.base = commit(self.path, "base")
        git(self.path, "tag", "v1")
        shutil.copytree(REFERENCE / variant, self.path, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        self.candidate = commit(self.path, "candidate")
        self.profile = {"base": "refs/tags/v1", "candidate": "HEAD", "engine": engine, "strategy": "schema_first", "rollback": True,
                        "probes": list(PROBES)}
        special = {"rename": "shop_rename", "enum": "shop_enum"}.get(variant)
        environment = {"SHOP_SECRET": "registry-secret-marker", "SHOP_ENGINE": "sqlite3" if engine == "sqlite" else "postgresql"}
        entry = {release: {"interpreter": PYTHON[release], "settings": "site_config.settings", "arguments": [], "environment": environment}
                 for release in PYTHON}
        self.registry = {"schema_version": 1, "postgres": POSTGRES, "probes": {}}
        for name, function in PROBES.items():
            base, candidate = copy.deepcopy(entry["base"]), copy.deepcopy(entry["candidate"])
            base.update(fixture="shop_common:load", probe=f"shop_common:{function}")
            module = "shop_rename" if variant == "rename" and function != "work" else "shop_common"
            candidate.update(fixture=f"{special or 'shop_common'}:write_new_rows", probe=f"{module}:{function}")
            self.registry["probes"][name] = {"base": base, "candidate": candidate}
        shutil.copytree(REFERENCE / "probes", config / "probes", dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        self.save()

    def save(self):
        (self.config / "profiles/rollout.json").write_text(json.dumps(self.profile))
        (self.config / "registry.json").write_text(json.dumps(self.registry))

    def only(self, *probes, rollback=False, strategy="schema_first"):
        self.profile.update(probes=list(probes), rollback=rollback, strategy=strategy)
        self.save()

    def add_probe(self, name, function, module="extra"):
        """Register the same probe function for both releases."""
        entry = copy.deepcopy(self.registry["probes"]["customer_read"])
        for side in entry.values():
            side["probe"] = f"{module}:{function}"
        self.registry["probes"][name] = entry

    def sides(self, release):
        return [entry[release] for entry in self.registry["probes"].values()]

    def write(self, path, text):
        place = self.path / path
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(text)

    def probe_file(self, name, text):
        (self.config / "probes" / name).write_text(text)

    def argv(self, operation, *args):
        return [sys.executable, "-m", "rollbackproof", operation, *(args if operation == "clean" else ("--profile", "rollout", *args))]

    def environment(self, **extra):
        return {**os.environ, "PYTHONPATH": SOURCE, **extra}

    def run(self, operation, *args, **options):
        done = subprocess.run(self.argv(operation, *args, "--format", "json"), cwd=self.path, env=self.environment(**options),
                              capture_output=True, timeout=300)
        assert done.stderr == b"", done.stderr
        value = json.loads(done.stdout)
        value["exit"], value["raw"] = done.returncode, done.stdout
        return value


def codes(value, *, cells=False):
    return sorted({f["code"] for f in value["findings"] if cells or f["disposition"] != "info"})


def leftovers(home):
    """Return what a finished run left in the state directory."""
    state = home / ".local/state/rollbackproof/runs"
    return sorted(os.listdir(state)) if state.exists() else []
