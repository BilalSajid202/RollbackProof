"""Boundary, ownership and recovery (DP-03, DP-09, DPQ-07)."""

import json
import os
import signal
import subprocess
import sys
import time

import pytest
from support import codes, commit, git, leftovers

SLOW = """
import time
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("shop", "0010_fill_segment")]
    operations = [migrations.RunPython(lambda apps, editor: time.sleep(120))]
"""


@pytest.fixture
def temporary(tmp_path, monkeypatch):
    place = tmp_path / "temporary"
    place.mkdir()
    monkeypatch.setenv("TMPDIR", str(place))
    return place


def runner(project, tmp_path, *, drop=(), add=()):
    """A runner that quietly weakens the boundary."""
    place = tmp_path / "bin" / "bwrap"
    place.parent.mkdir()
    place.write_text(f"""#!{sys.executable}
import os, sys
args = sys.argv[1:]
end = args.index("--")
head = [a for a in args[:end] if a not in {list(drop)!r}]
os.execv("/usr/bin/bwrap", ["bwrap", *head, *{list(add)!r}, *args[end:]])
""")
    place.chmod(0o755)
    project.registry["runner"] = str(place)
    project.save()


@pytest.mark.parametrize("change", [
    {"drop": ["--unshare-net"]}, {"drop": ["--unshare-pid"]}, {"drop": ["--unshare-ipc"]},
    {"drop": ["--unshare-uts", "--hostname", "rollbackproof"]},
    {"drop": ["--remount-ro"]}, {"add": ["--ro-bind", "/var", "/var"]}, {"add": ["--ro-bind", "/run", "/run"]},
    {"add": ["--bind", "/tmp", "/host"]}, {"add": ["--setenv", "PGHOST", "db"]}, {"add": ["--uid", "0"]},
    {"add": ["--ro-bind", "/sys", "/sys"]},
], ids=str)
def test_weakened_runner_is_refused_before_any_application_code(project, tmp_path, temporary, private_home, change):
    p = project()
    if change.get("drop") == ["--remount-ro"]:
        runner(p, tmp_path, **change)
        script = tmp_path / "bin/bwrap"
        script.write_text(script.read_text().replace("os.execv", "head.pop(len(head) - 3)  # the operand of the option\nos.execv"))
    else:
        runner(p, tmp_path, **change)
    assert codes(p.run("plan")) == ["ISOLATION_UNVERIFIED"]
    value = p.run("check")
    assert set(codes(value)) == {"ISOLATION_UNVERIFIED", "CELL_NOT_EXECUTED"} and value["exit"] == 3
    assert not os.listdir(temporary) and not leftovers(private_home)


def test_honest_wrapper_is_accepted(project, tmp_path):
    p = project()
    runner(p, tmp_path)
    assert p.run("plan")["verdict"] == "PASS"


@pytest.mark.parametrize("script", ["exit 0", 'while [ "$1" != -- ]; do shift; done; shift; exec "$@"', "cat; exit 0", "sleep 100"])
def test_fake_runner_is_refused(project, tmp_path, script):
    p = project()
    place = tmp_path / "fake"
    place.write_text("#!/bin/sh\n" + script + "\n")
    place.chmod(0o755)
    p.registry["runner"] = str(place)
    p.save()
    assert codes(p.run("plan")) == ["ISOLATION_UNVERIFIED"]


def test_missing_runner(project):
    p = project()
    p.registry["runner"] = "/usr/bin/absent"
    p.save()
    assert codes(p.run("check")) == ["CELL_NOT_EXECUTED", "RUNNER_UNAVAILABLE"]


INSPECT = '''
import os, socket, sys


def look(probe):
    from django.conf import settings
    for family, address in ((socket.AF_INET, ("10.0.0.1", 443)), (socket.AF_INET6, ("2001:db8::1", 443))):
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(2)
            probe.check(s.connect_ex(address) != 0)
    for path in probe.arguments:
        probe.check(not os.path.lexists(path))
    text = repr(dict(os.environ))
    probe.check("operator-marker" not in text and "PGHOST" not in os.environ and "DATABASE_URL" not in os.environ)
    database = settings.DATABASES["default"]
    probe.check("production" not in repr(database))
    for place in ("/source/x", "/probes/x", "/usr/x", "/x"):
        try:
            open(place, "w")
        except OSError:
            continue
        probe.check(False)
    probe.check(os.getuid() != 0 and os.listdir("/proc").count("1") == 1)
'''


@pytest.mark.parametrize("engine", ["sqlite", "postgres"])
def test_application_sees_nothing_of_the_host(project, tmp_path, private_home, engine):
    p = project(engine=engine)
    p.probe_file("extra.py", INSPECT)
    p.add_probe("look", "look")
    for side in p.registry["probes"]["look"].values():
        side["arguments"] = [str(p.path), str(p.config), str(tmp_path), "/etc/shadow", "/var", "/root", "/etc/hostname"]
    p.only("look")
    value = p.run("check", DATABASE_URL="postgres://u:operator-marker@db.example/x", PGHOST="db.example", MARK="operator-marker")
    assert value["verdict"] == "PASS", value["findings"]


def test_environments_below_the_home_directory_expose_nothing_else(project, private_home):
    """Common places are ~/envs and a virtual environment inside the checkout."""
    p = project()
    (private_home / "secret").write_text("x")
    for release, place in (("base", private_home / "envs/base"), ("candidate", p.path / ".venv")):
        place.parent.mkdir(exist_ok=True)
        subprocess.run(["cp", "-r", f"/opt/envs/{release}", str(place)], check=True)
        for side in p.sides(release):
            side["interpreter"] = str(place / "bin/python")
    p.write(".gitignore", ".venv/\n")
    commit(p.path)
    p.probe_file("extra.py", """
import os


def look(probe):
    home, checkout = probe.arguments
    probe.check(os.listdir(home) in ([], ["envs"]) if os.path.exists(home) else True)
    probe.check(os.listdir(checkout) == [".venv"] if os.path.exists(checkout) else True)
""")
    p.add_probe("look", "look")
    for side in p.registry["probes"]["look"].values():
        side["arguments"] = [str(private_home), str(p.path)]
    p.only("look")
    value = p.run("check")
    assert value["verdict"] == "PASS", value["findings"]


def test_temporary_directory_inside_the_repository_is_refused(project, monkeypatch):
    p = project()
    inside = p.path / "tmp"
    p.write("tmp/keep", "")
    commit(p.path)
    value = p.run("check", TMPDIR=str(inside))
    assert codes(value) == ["ISOLATION_REFUSED"] and os.listdir(inside) == ["keep"]


# Recovery ---------------------------------------------------------------

def slow_check(p, temporary):
    """Start a check and wait until the candidate migration is running."""
    p.write("shop/migrations/0011_slow.py", SLOW)
    commit(p.path)
    child = subprocess.Popen(p.argv("check", "--format", "json"), cwd=p.path, env=p.environment(), stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
    deadline = time.time() + 60
    while child.poll() is None and time.time() < deadline:
        for root in temporary.glob("rollbackproof-*"):
            if (root / "states/state2").exists():
                time.sleep(2)
                return child, root
        time.sleep(0.1)
    raise AssertionError("the migration did not start")


def sandboxes(root):
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if str(root).encode() in open(f"/proc/{pid}/cmdline", "rb").read() and open(f"/proc/{pid}/comm").read() == "bwrap\n":
                found.append(int(pid))
        except OSError:
            pass
    return found


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_interruption_cleans_up(project, temporary, private_home, number):
    p = project()
    child, root = slow_check(p, temporary)
    assert sandboxes(root)
    child.send_signal(number)
    out, err = child.communicate(timeout=30)
    value = json.loads(out)
    assert (child.returncode, value["coverage_complete"], codes(value), err) == (130, False, ["INTERRUPTED"], b"")
    assert not root.exists() and not leftovers(private_home) and not sandboxes(root)


@pytest.mark.parametrize("engine", ["sqlite", "postgres"])
def test_interruption_ends_every_parallel_probe(project, temporary, private_home, engine):
    p = project(engine=engine)
    p.probe_file("extra.py", "import time\n\n\ndef slow(probe):\n    time.sleep(120)\n")
    names = [f"slow{index}" for index in range(6)]
    for name in names:
        p.add_probe(name, "slow")
    p.only(*names)
    child = subprocess.Popen(p.argv("check", "--format", "json"), cwd=p.path, env=p.environment(), stdout=subprocess.PIPE)
    deadline, running = time.time() + 60, 0
    while running < 4 and child.poll() is None and time.time() < deadline:
        time.sleep(0.2)
        root = next(iter(temporary.glob("rollbackproof-*")), None)
        running = len(sandboxes(root)) // 2 if root else 0  # outer and inner bubblewrap share their arguments
    assert running >= 4
    began = time.time()
    child.send_signal(signal.SIGTERM)
    value = json.loads(child.communicate(timeout=30)[0])
    assert child.returncode == 130 and codes(value) == ["INTERRUPTED"] and time.time() - began < 15
    assert not sandboxes(root) and not root.exists() and not leftovers(private_home)


def test_killed_run_is_recovered_by_clean(project, temporary, private_home):
    p = project()
    neighbour = temporary / "rollbackproof-neighbour"
    neighbour.mkdir()
    (neighbour / "db.sqlite3").write_text("precious")
    child, root = slow_check(p, temporary)
    run_id = root.name.removeprefix("rollbackproof-")
    assert codes(p.run("clean", "--run", run_id)) == ["RUN_ACTIVE"]
    child.kill()
    child.communicate()
    deadline = time.time() + 5
    while sandboxes(root) and time.time() < deadline:
        time.sleep(0.1)
    assert not sandboxes(root)  # they do not outlive their owner
    assert p.run("plan")["scope"]["interrupted_runs"] == [run_id]
    head, status = git(p.path, "rev-parse", "HEAD"), git(p.path, "status", "--porcelain")
    value = p.run("clean", "--run", run_id)
    assert (value["verdict"], value["exit"]) == ("PASS", 0)
    assert not root.exists() and not leftovers(private_home)
    assert (neighbour / "db.sqlite3").read_text() == "precious"
    assert (git(p.path, "rev-parse", "HEAD"), git(p.path, "status", "--porcelain")) == (head, status) and status == ""
    assert codes(p.run("clean", "--run", run_id)) == ["RUN_UNKNOWN"]


def test_killed_migration_is_an_infrastructure_error(project, temporary, private_home):
    p = project()
    child, root = slow_check(p, temporary)
    for pid in sandboxes(root):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    value = json.loads(child.communicate(timeout=60)[0])
    assert "RESULT_INVALID" in codes(value) and "MIGRATION_FAILED" not in codes(value) and child.returncode == 4
    # The control of the previous release does not depend on the failed migration.
    assert {(r["cell"], r["outcome"]) for r in value["scope"]["completed"]} == {("A/A", "passed")}
    assert not root.exists() and not leftovers(private_home)


@pytest.fixture
def abandoned(temporary, private_home, tmp_path):
    """Resources of a run whose process is gone."""
    from rollbackproof.workspace import Workspace, state_directory

    workspace = Workspace.create(tmp_path / "checkout")
    (workspace.root / "data").write_text("x")
    workspace.release()
    return workspace, state_directory()


def clean(run_id):
    from rollbackproof import cli
    from rollbackproof.model import Stop

    try:
        result = cli.evaluate(type("Args", (), {"operation": "clean", "run": run_id}))
    except Stop as stop:
        return [stop.finding.code]
    return [f.code for f in result.findings]


def test_clean_removes_only_verified_resources(abandoned):
    workspace, state = abandoned
    locked = workspace.root / "locked"
    locked.mkdir()
    (locked / "file").touch()
    locked.chmod(0)
    (workspace.root / "link").symlink_to(state)
    assert clean(workspace.run_id) == []
    assert not workspace.root.exists() and os.listdir(state) == []


@pytest.mark.parametrize("damage", ["marker", "no_marker", "copy", "link"])
def test_clean_refuses_unverified_ownership(abandoned, tmp_path, damage):
    workspace, state = abandoned
    marker = workspace.root / ".rollbackproof-run"
    if damage == "marker":
        marker.write_text(f"{workspace.run_id} {'0' * 32}\n")
    elif damage == "no_marker":
        marker.unlink()
    else:
        moved = tmp_path / "moved"
        workspace.root.rename(moved)
        if damage == "link":
            workspace.root.symlink_to(moved)
        else:
            subprocess.run(["cp", "-r", str(moved), str(workspace.root)], check=True)
    assert clean(workspace.run_id) == ["OWNERSHIP_UNVERIFIED"]
    assert (workspace.root / "data").read_text() == "x"
    assert f"{workspace.run_id}.json" in os.listdir(state)


@pytest.mark.parametrize("change", [
    "", "{", {"schema_version": 2}, {"root": "/etc"}, {"root": "/tmp/../rollbackproof-x"}, {"extra": 1}, {"token": "x"},
    {"run_id": "0" * 32},
])
def test_damaged_journal_is_kept(abandoned, change):
    workspace, state = abandoned
    journal = state / f"{workspace.run_id}.json"
    text = change if isinstance(change, str) else json.dumps({**json.loads(journal.read_text()), **change})
    journal.write_text(text)
    assert clean(workspace.run_id) == ["STATE_UNSUPPORTED"]
    assert journal.read_text() == text and workspace.root.exists()


def test_interruption_before_the_directory_or_marker_exists(abandoned):
    workspace, state = abandoned
    for name in ("data", ".rollbackproof-run"):
        (workspace.root / name).unlink()
    journal = state / f"{workspace.run_id}.json"
    value = {**json.loads(journal.read_text()), "status": "creating", "device": 0, "inode": 0}
    journal.write_text(json.dumps(value))
    assert clean(workspace.run_id) == [] and not workspace.root.exists()
    journal.write_text(json.dumps(value))
    assert clean(workspace.run_id) == [] and os.listdir(state) == []


def test_journal_holds_only_identifiers(abandoned):
    workspace, state = abandoned
    value = json.loads((state / f"{workspace.run_id}.json").read_text())
    assert set(value) == {"schema_version", "run_id", "root", "token", "device", "inode", "status"}
    assert (state / f"{workspace.run_id}.json").stat().st_mode & 0o077 == 0 and workspace.root.stat().st_mode & 0o077 == 0
