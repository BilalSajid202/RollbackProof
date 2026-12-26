"""Pinned releases, matrix and prerequisites (DP-01, DP-02, DP-08, DPQ-01, DPQ-07)."""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from support import POSTGRES, codes, commit, git

BASE = {"CELL_OLD_CODE_OLD_SCHEMA", "CELL_NEW_CODE_NEW_SCHEMA"}


@pytest.mark.parametrize("strategy, rollback, extra", [
    ("schema_first", False, {"CELL_OLD_CODE_NEW_SCHEMA"}),
    ("code_first", False, {"CELL_NEW_CODE_OLD_SCHEMA"}),
    ("mixed", False, {"CELL_OLD_CODE_NEW_SCHEMA", "CELL_NEW_CODE_OLD_SCHEMA"}),
    ("schema_first", True, {"CELL_OLD_CODE_NEW_SCHEMA", "CELL_ROLLBACK_AFTER_WRITE"}),
    ("code_first", True, {"CELL_NEW_CODE_OLD_SCHEMA", "CELL_ROLLBACK_AFTER_WRITE"}),
])
def test_matrix_matches_the_table(project, strategy, rollback, extra):
    p = project()
    p.profile.update(strategy=strategy, rollback=rollback)
    p.save()
    value = p.run("plan")
    assert (value["exit"], value["verdict"], value["coverage_complete"]) == (0, "PASS", True)
    assert set(codes(value, cells=True)) == BASE | extra
    scope = value["scope"]
    assert len(scope["cells"]) + len(scope["omitted_cells"]) == 5
    assert scope["rollback"] == ("requested" if rollback else "untested")
    assert scope["releases"]["base"]["commit"] == p.base and scope["releases"]["candidate"]["commit"] == p.candidate


def test_plan_has_no_side_effects(project, tmp_path):
    p = project()
    trace = tmp_path / "trace"
    p.write("site_config/__init__.py", f"open({str(trace)!r}, 'w')\n")
    p.write(".gitattributes", "*.py filter=evil diff=evil\n")
    for hook in ("post-checkout", "pre-commit", "fsmonitor"):
        p.write(f".git/hooks/{hook}", f"#!/bin/sh\ntouch {trace}\n")
        (p.path / ".git/hooks" / hook).chmod(0o755)
    commit(p.path)  # hooks are not active for this commit: it runs before the filter configuration
    trace.unlink(missing_ok=True)
    git(p.path, "config", "filter.evil.clean", f"touch {trace}; cat")
    git(p.path, "config", "filter.evil.smudge", f"touch {trace}; cat")
    git(p.path, "config", "filter.evil.required", "true")
    git(p.path, "config", "diff.evil.textconv", f"touch {trace}; cat")
    git(p.path, "config", "core.fsmonitor", str(p.path / ".git/hooks/fsmonitor"))
    os.utime(p.path / "shop/models.py")  # makes Git compare content
    before = sorted(str(x) for x in tmp_path.rglob("*"))
    value = p.run("plan")
    assert value["verdict"] == "PASS", codes(value)
    assert not trace.exists()
    assert sorted(str(x) for x in tmp_path.rglob("*")) == before


def test_plan_id_follows_the_inputs(project):
    p = project()
    first = p.run("plan")["scope"]["plan_id"]
    assert p.run("plan")["scope"]["plan_id"] == first
    p.probe_file("shop_common.py", (p.config / "probes/shop_common.py").read_text() + "\n# changed\n")
    second = p.run("plan")["scope"]["plan_id"]
    commit(p.path)
    assert len({first, second, p.run("plan")["scope"]["plan_id"]}) == 3


@pytest.mark.parametrize("change", ["edit", "stage", "untracked", "delete", "hidden", "sparse"])
def test_dirty_checkout_is_refused(project, change):
    p = project()
    if change == "untracked":
        p.write("shop/migrations/0011_forgotten.py", "")
    elif change == "delete":
        (p.path / "shop/worker.py").unlink()
    else:
        if change in ("hidden", "sparse"):
            git(p.path, "update-index", "--assume-unchanged" if change == "hidden" else "--skip-worktree", "shop/worker.py")
        p.write("shop/worker.py", "changed\n")
        if change == "stage":
            git(p.path, "add", "-A")
    assert codes(p.run("plan")) == ["DIRTY_INPUT"]
    # A separately identified snapshot does not depend on the checkout.
    p.profile["candidate"] = p.candidate
    p.save()
    assert p.run("plan")["verdict"] == "PASS"


@pytest.mark.parametrize("reference", ["main", "refs/heads/main", "HEAD~0"])
def test_every_name_of_the_checkout_is_checked(project, reference):
    p = project()
    p.profile["candidate"] = reference
    p.save()
    assert p.run("plan")["verdict"] == "PASS"
    p.write("new.py", "")
    assert codes(p.run("plan")) == ["DIRTY_INPUT"]


def test_references_must_be_unambiguous_and_local(project):
    p = project()
    p.profile["base"] = "absent"
    p.save()
    assert codes(p.run("plan")) == ["REFERENCE_UNAVAILABLE"]
    git(p.path, "branch", "v1", "HEAD")
    p.profile["base"] = "v1"
    p.save()
    assert codes(p.run("plan")) == ["REFERENCE_UNAVAILABLE"]


def test_same_commit_needs_review(project):
    p = project()
    p.profile["base"] = "HEAD"
    p.save()
    value = p.run("plan")
    assert (codes(value), value["exit"]) == (["RELEASES_IDENTICAL"], 5)


def test_missing_objects_are_reported(project):
    p = project()
    oid = git(p.path, "rev-parse", "HEAD:shop/models.py")
    (p.path / ".git/objects" / oid[:2] / oid[2:]).unlink()
    git(p.path, "config", "remote.origin.url", "https://example.invalid/x.git")
    git(p.path, "config", "remote.origin.promisor", "true")
    assert codes(p.run("plan")) == ["OBJECT_MISSING"]


def test_links_and_submodules(project):
    p = project()
    (p.path / "inside").symlink_to("shop/models.py")
    commit(p.path)
    assert p.run("plan")["verdict"] == "PASS"
    (p.path / "outside").symlink_to("../../etc/passwd")
    commit(p.path)
    assert codes(p.run("plan")) == ["SOURCE_UNSUPPORTED"]
    (p.path / "outside").unlink()
    git(p.path, "update-index", "--add", "--cacheinfo", f"160000,{p.base},module")
    git(p.path, "commit", "-qm", "module")
    p.profile["candidate"] = git(p.path, "rev-parse", "HEAD")
    p.save()
    assert codes(p.run("plan")) == ["SOURCE_UNSUPPORTED"]


def test_missing_prerequisites_are_collected(project):
    p = project(engine="postgres")
    p.registry["postgres"] = "/usr/lib/postgresql/99/bin"
    for side in p.sides("base"):
        side["interpreter"] = "/opt/envs/absent/bin/python"
    p.profile["probes"].append("billing_worker")
    p.save()
    value = p.run("plan")
    assert codes(value) == ["ENGINE_UNAVAILABLE", "INTERPRETER_MISSING", "PROBE_MISSING"]
    assert (value["exit"], value["coverage_complete"]) == (3, False) and "plan_id" not in value["scope"]


def test_postgres_version_is_recorded(project):
    value = project(engine="postgres").run("plan")
    assert value["verdict"] == "PASS" and value["scope"]["engine"]["version"].startswith(Path(POSTGRES).parent.name + ".")


def test_environment_without_django(project):
    p = project()
    for side in p.sides("candidate"):
        side["interpreter"] = sys.executable
    p.save()
    assert codes(p.run("plan")) == ["DEPENDENCY_MISSING"]


@pytest.mark.parametrize("name, text, expected", [
    ("requirements.lock", "Django==4.2.30 \\\n    --hash=sha256:00\nasgiref==3.14.0 # via django\n", []),
    ("requirements.lock", "Django==4.2.29\n", ["DEPENDENCY_MISMATCH"]),
    ("requirements.lock", "Django>=4\n", ["DEPENDENCY_MISMATCH"]),
    ("requirements.lock", "Django==4.2.30\nabsent==1.0\n", ["DEPENDENCY_MISMATCH"]),
    ("requirements.lock", "Django==4.2.30\ncolorama==0.4 ; sys_platform == 'win32'\n", []),
    ("requirements.lock", "", ["DEPENDENCY_MISMATCH"]),
    ("uv.lock", '[[package]]\nname = "django"\nversion = "4.2.30"\n', []),
    ("poetry.lock", '[[package]]\nname = "Django"\nversion = "4.1"\n', ["DEPENDENCY_MISMATCH"]),
    ("Pipfile.lock", json.dumps({"default": {"django": {"version": "==4.2.30"}}}), []),
    ("Pipfile.lock", "{}", ["DEPENDENCY_MISMATCH"]),
])
def test_lock_file_of_the_commit(project, name, text, expected):
    p = project()
    git(p.path, "rm", "-q", "requirements.lock")
    p.write(name, text)
    p.profile["base"] = commit(p.path, "locked base")
    commit(p.path, "candidate")
    for side in p.sides("base"):
        side["lock"] = name
    p.save()
    assert codes(p.run("plan")) == expected


@pytest.mark.parametrize("installed, pinned, accepted", [
    ("4.6.0", "4.6", True), ("4.6", "4.6.0", True), ("4.6.1", "4.6", False), ("4.60", "4.6", False), ("10", "1", False),
    ("1.0rc1", "1.0.0-RC.1", True), ("1.0rc1", "1.0", False), ("1.0a1", "1.0b1", False), ("1.0.post2", "1.0-2", True),
    ("1.0.dev3", "1.0", False), ("1!1.0", "1.0", False), ("2.1+cpu", "2.1", True), ("2.1", "2.1+cpu", False),
    ("2.1+cu.118", "2.1+cu-118", True), ("custom", "custom", True), ("custom", "other", False), ("4.6.1", "4.6.*", False),
])
def test_versions_compare_as_pip_compares_them(installed, pinned, accepted):
    from rollbackproof.environments import _satisfies

    assert _satisfies(installed, pinned) is accepted


def test_dependency_findings_name_the_release_and_both_versions(project):
    p = project()
    p.write("requirements.lock", "Django==4.1\nabsent==1.0\n")
    commit(p.path, "candidate")
    for side in p.sides("candidate"):
        side["lock"] = "requirements.lock"
    p.save()
    finding = next(f for f in p.run("plan")["findings"] if f["code"] == "DEPENDENCY_MISMATCH")
    assert finding["references"][:2] == ["candidate release", "absent is not installed"]
    assert finding["references"][2].startswith("django 5.2") and finding["references"][2].endswith(", lock file: 4.1")


def test_lock_file_must_be_in_the_commit(project):
    p = project()
    for side in p.sides("candidate"):
        side["lock"] = "absent.lock"
    p.save()
    assert codes(p.run("plan")) == ["DEPENDENCY_MISMATCH"]


def test_broad_environment_directories_are_refused(project, private_home):
    p = project()
    (private_home / "bin").mkdir()
    (private_home / "bin/python").symlink_to("/opt/envs/base/bin/python")
    for side in p.sides("base"):
        side["interpreter"] = str(private_home / "bin/python")
    p.save()
    assert codes(p.run("plan")) == ["ISOLATION_REFUSED"]


def test_configuration_inside_the_repository_is_refused(project):
    p = project()
    inside = p.path / "conf"
    shutil.copytree(p.config, inside / "rollbackproof")
    commit(p.path)
    value = p.run("plan", XDG_CONFIG_HOME=str(inside))
    assert (codes(value), value["exit"]) == (["REGISTRY_INVALID"], 2)


def test_outside_a_repository(project, tmp_path):
    p = project()
    shutil.rmtree(p.path / ".git")
    assert codes(p.run("plan")) == ["REPOSITORY_UNAVAILABLE"]


def test_linked_worktree(project, tmp_path):
    p = project()
    git(p.path, "worktree", "add", "-q", "--detach", str(tmp_path / "linked"), "HEAD")
    p.path = tmp_path / "linked"
    assert p.run("plan")["verdict"] == "PASS"
    p.write("new.py", "")
    assert codes(p.run("plan")) == ["DIRTY_INPUT"]


def test_disagreeing_environments_are_refused(project):
    p = project()
    p.registry["probes"]["customer_read"]["base"]["settings"] = "other.settings"
    p.save()
    assert codes(p.run("plan")) == ["REGISTRY_INVALID"]
