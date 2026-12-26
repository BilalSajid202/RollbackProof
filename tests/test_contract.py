"""Command, configuration and result contracts (section 5, DPQ-03, DPQ-04, DPQ-05)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from rollbackproof import __version__, cli
from rollbackproof.catalog import CATALOG
from rollbackproof.config import load_profile, load_registry, stage_probes
from rollbackproof.contract import check_summary
from rollbackproof.model import Finding, Result, Stop
from rollbackproof.report import EXIT, SUMMARY_LIMIT, render

SOURCE = str(Path(__file__).resolve().parents[1] / "src")
PROFILE = {"base": "refs/tags/v1", "candidate": "HEAD", "engine": "sqlite", "strategy": "schema_first", "rollback": True,
           "probes": ["customer_read"]}
SIDE = {"interpreter": "/opt/envs/base/bin/python", "settings": "shop.settings", "fixture": "shop:load", "probe": "shop:read",
        "arguments": []}
REGISTRY = {"schema_version": 1, "probes": {"customer_read": {"base": SIDE, "candidate": SIDE}}}


def command(*args, **options):
    env = {**os.environ, "PYTHONPATH": SOURCE}
    return subprocess.run([sys.executable, "-m", "rollbackproof", *args], capture_output=True, env=env, **options)


def code_of(function, *args):
    with pytest.raises(Stop) as caught:
        function(*args)
    return caught.value.finding.code


# Commands ---------------------------------------------------------------

def test_version_and_help_need_no_project(tmp_path):
    assert command("--version", cwd=tmp_path).stdout == f"rollbackproof {__version__}\n".encode()
    done = command("--help", cwd=tmp_path)
    assert done.returncode == 0 and b"INCOMPLETE" in done.stdout and b"\x1b" not in done.stdout


@pytest.mark.parametrize("args", [
    [], ["plan"], ["plan", "--profile"], ["plan", "--profile", "a", "--summary-only"], ["scan", "--profile", "a"],
    ["plan", "--profile", "a", "--profile", "b"], ["plan", "--prof", "a"], ["plan", "--profile", "a", "--format", "xml"],
    ["plan", "--profile", "a", "--plan-id", "0" * 64], ["check", "--profile", "a", "--plan-id", "short"],
    ["clean", "--run", "../x"], ["clean"], ["plan", "--profile", "a", "--strategy", "mixed"],
])
def test_invalid_commands(args):
    done = command(*args)
    assert done.returncode == 2
    assert b"COMMAND_INVALID" in done.stdout and done.stderr == b""


def test_invalid_command_keeps_the_requested_format():
    done = command("check", "--format", "json", "--summary-only")
    assert check_summary(done.stdout, done.returncode, "check") == "INVALID"


# Profiles ---------------------------------------------------------------

def test_example_profile_is_valid(config):
    example = Path(__file__).resolve().parents[1] / "examples/profiles/rollout.json"
    (config / "profiles/rollout.json").write_bytes(example.read_bytes())
    assert load_profile(config, "rollout").probes == ("customer_read", "customer_insert", "invoice_worker")


@pytest.mark.parametrize("change", [
    {"extra": 1}, {"base": None}, {"base": "https://host/x"}, {"base": "-x"}, {"base": "$(touch x)"}, {"base": "a..b"},
    {"candidate": "main; id"}, {"engine": "mysql"}, {"engine": []}, {"strategy": "fast"}, {"strategy": {}}, {"rollback": 1},
    {"rollback": "true"}, {"probes": []}, {"probes": ["a", "a"]}, {"probes": "a"}, {"probes": ["../a"]}, {"probes": [1]},
])
def test_invalid_profiles(config, change):
    (config / "profiles/p.json").write_text(json.dumps({**PROFILE, **change}))
    assert code_of(load_profile, config, "p") == "PROFILE_INVALID"


@pytest.mark.parametrize("data", [
    b"", b"[]", b"{", b"\xff\xfe", b'{"base": "a", "base": "b"}', b'{"base": NaN}', b"[" * 5000, b" " * (64 * 1024 + 1),
    b"\xef\xbb\xbf{}",
])
def test_malformed_profiles(config, data):
    (config / "profiles/p.json").write_bytes(data)
    assert code_of(load_profile, config, "p") == "PROFILE_INVALID"


@pytest.mark.parametrize("key", list(PROFILE))
def test_every_profile_key_is_required(config, key):
    (config / "profiles/p.json").write_text(json.dumps({k: v for k, v in PROFILE.items() if k != key}))
    assert code_of(load_profile, config, "p") == "PROFILE_INVALID"


@pytest.mark.parametrize("name", ["../p", "/etc/passwd", "a/b", "", "p.json", "a b", "$(id)", "https://x"])
def test_profile_names_cannot_leave_the_directory(config, name):
    assert code_of(load_profile, config, name) == "PROFILE_INVALID"


def test_early_stops_name_the_request_but_not_raw_input():
    def scope(*args):
        return json.loads(command(*args, "--format", "json").stdout)["scope"]

    assert scope("plan", "--profile", "absent") == {"product_version": __version__, "profile": "absent"}
    assert scope("check", "--profile", "../raw-input") == {"product_version": __version__}
    assert scope("clean", "--run", "0" * 32) == {"product_version": __version__, "run_id": "0" * 32}


def test_missing_profile(config):
    assert code_of(load_profile, config, "absent") == "PROFILE_MISSING"


def test_links_and_foreign_writers_are_refused(config, tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(PROFILE))
    (config / "profiles/link.json").symlink_to(outside)
    assert code_of(load_profile, config, "link") == "PROFILE_INVALID"
    os.mkfifo(config / "profiles/pipe.json")
    assert code_of(load_profile, config, "pipe") == "PROFILE_INVALID"
    open_to_all = config / "profiles/open.json"
    open_to_all.write_text(json.dumps(PROFILE))
    open_to_all.chmod(0o666)
    assert code_of(load_profile, config, "open") == "PROFILE_INVALID"


# Registry ---------------------------------------------------------------

def registry(config, side=None, **top):
    entry = {**SIDE, **(side or {})}
    (config / "registry.json").write_text(json.dumps({**REGISTRY, "probes": {"p": {"base": entry, "candidate": SIDE}}, **top}))
    return load_registry(config)


def test_registry_defaults(config):
    loaded = registry(config)
    assert loaded.runner == "/usr/bin/bwrap"
    assert loaded.limits == {"probe_seconds": 60, "run_seconds": 900, "memory_mb": 4096, "parallel_probes": 4}


@pytest.mark.parametrize("side", [
    {"interpreter": "python"}, {"interpreter": "/opt/../bin/python"}, {"interpreter": "//host/python"}, {"settings": "a-b"},
    {"settings": "os; id"}, {"fixture": "load"}, {"probe": "a.b:c"}, {"probe": None}, {"arguments": "x"}, {"arguments": ["\x1b[1m"]},
    {"arguments": ["a"] * 33}, {"source_root": "../x"}, {"source_root": "/x"}, {"lock": "a/../../b"}, {"unknown": 1},
    {"environment": {"lower": "x"}}, {"environment": {"PGHOST": "x"}}, {"environment": {"LD_PRELOAD": "x"}},
    {"environment": {"PYTHONPATH": "x"}}, {"environment": {"HTTPS_PROXY": "x"}}, {"environment": {"A": 1}},
])
def test_invalid_registry_entries(config, side):
    assert code_of(registry, config, side) == "REGISTRY_INVALID"


@pytest.mark.parametrize("value", [
    "postgres://app:secret@db.example.com/prod", "--url=https://10.0.0.1/", "host=db user=x", "HOSTADDR = 1.2.3.4",
    "service=prod", "/var/run/postgresql", "/run/x", "--socket=/run/postgresql/.s.PGSQL.5432", "postgres://localhost/x",
])
@pytest.mark.parametrize("place", ["arguments", "environment"])
def test_production_addresses_and_sockets_are_refused(config, place, value):
    side = {"arguments": [value]} if place == "arguments" else {"environment": {"DATABASE_URL": value}}
    assert code_of(registry, config, side) == "ISOLATION_REFUSED"


def test_directory_with_a_database_socket_is_refused(config, tmp_path):
    shared = tmp_path / "sockets"
    shared.mkdir()
    (shared / ".s.PGSQL.5432").touch()
    assert code_of(registry, config, {"arguments": [f"--dir={shared}"]}) == "ISOLATION_REFUSED"


@pytest.mark.parametrize("value", ["sqlite:///unused", "postgres:///x", "postgres://user@db.invalid/x", "plain", ""])
def test_synthetic_values_are_allowed(config, value):
    registry(config, {"environment": {"DATABASE_URL": value}})


def test_probe_files_are_checked_without_running_them(config, tmp_path):
    trace = tmp_path / "ran"
    (config / "probes/shop.py").write_text(f"open({str(trace)!r}, 'w')\ndef load(): pass\ndef read(probe): pass\n")
    (config / "registry.json").write_text(json.dumps(REGISTRY))
    loaded = load_registry(config)
    staged, unusable = stage_probes(loaded, ["customer_read", "absent"])
    assert unusable == ["absent"] and set(staged.versions) == {"customer_read"} and not trace.exists()
    before = staged.versions["customer_read"]
    (config / "probes/helper.py").write_text("X = 1\n")
    assert stage_probes(loaded, ["customer_read"])[0].versions["customer_read"] != before
    (config / "probes/shop.py").write_text("def load(): pass\n")
    assert stage_probes(loaded, ["customer_read"])[1] == ["customer_read"]


# Results ----------------------------------------------------------------

SAMPLES = {
    "PASS": [], "FAIL": ["OLD_CODE_NEW_SCHEMA"], "INVALID": ["PROFILE_INVALID"], "INCOMPLETE": ["PROBE_MISSING"],
    "ERROR": ["INTERNAL_ERROR"], "REVIEW": ["SCHEMA_GAP"],
}


@pytest.mark.parametrize("verdict", SAMPLES)
def test_text_and_json_agree_for_every_verdict(verdict):
    result = Result("check", [Finding(c) for c in SAMPLES[verdict]])
    outputs = [render(result, "text", False), render(result, "json", False), render(result, "json", True)]
    assert {code for _, code in outputs} == {EXIT[verdict]}
    assert outputs[0][0].startswith(f"RollbackProof check: {verdict}\n".encode())
    assert json.loads(outputs[1][0])["verdict"] == verdict
    assert check_summary(outputs[2][0], EXIT[verdict], "check") == verdict


def test_example_restricted_response():
    data, code = render(Result("check", [Finding("OLD_CODE_NEW_SCHEMA", probe="customer_read")]), "json", True)
    assert code == 1
    assert json.loads(data) == {"schema_version": 1, "product": "rollbackproof", "operation": "check", "verdict": "FAIL",
                                "coverage_complete": True, "codes": ["OLD_CODE_NEW_SCHEMA"], "finding_count": 1}


def test_precedence_keeps_the_coverage_flag():
    findings = [Finding("SCHEMA_GAP"), Finding("PROBE_MISSING"), Finding("OLD_CODE_NEW_SCHEMA"), Finding("OLD_CODE_NEW_SCHEMA")]
    value = json.loads(render(Result("check", findings), "json", True)[0])
    assert (value["verdict"], value["coverage_complete"], value["finding_count"]) == ("FAIL", False, 4)
    assert json.loads(render(Result("check", [*findings, Finding("PROFILE_INVALID")]), "json", True)[0])["verdict"] == "INVALID"
    assert json.loads(render(Result("check", [*findings, Finding("RESULT_INVALID")]), "json", True)[0])["verdict"] == "ERROR"


def test_all_codes_fit_the_summary():
    data, _ = render(Result("check", [Finding(c) for c in CATALOG]), "json", True)
    assert len(data) <= SUMMARY_LIMIT and "SUMMARY_LIMIT" in json.loads(data)["codes"]


def test_every_catalog_code_can_be_reported():
    folder = Path(SOURCE) / "rollbackproof"
    text = "".join(p.read_text("utf-8") for p in folder.glob("*.py") if p.name != "catalog.py")
    assert [c for c in CATALOG if f'"{c}"' not in text] == []


def test_long_reference_lists_say_what_is_missing():
    result = Result("check", [Finding("SCHEMA_GAP", references=tuple(f"table t{i:02} is missing" for i in range(25)))])
    references = json.loads(render(result, "json", False)[0])["findings"][0]["references"]
    assert len(references) == 21 and references[-1] == "and 5 more"


def test_damaged_summaries_are_unverified():
    good, code = render(Result("check", []), "json", True)
    value = json.loads(good)

    def changed(**change):
        return json.dumps({**value, **change}).encode() + b"\n"

    assert check_summary(good, code, "check") == "PASS"
    for data, exit_code, operation in [
        (good[:-1], 0, "check"), (good[: len(good) // 2], 0, "check"), (good + good, 0, "check"), (b"", 0, "check"),
        (good, 1, "check"), (good, 0, "plan"), (changed(schema_version=2), 0, "check"), (changed(schema_version=True), 0, "check"),
        (changed(extra=1), 0, "check"), (changed(product="other"), 0, "check"), (changed(coverage_complete=False), 0, "check"),
        (changed(codes=["UNKNOWN"], finding_count=1), 0, "check"), (changed(finding_count=1), 0, "check"),
        (changed(codes=["OLD_CODE_NEW_SCHEMA"], finding_count=1), 0, "check"), (b"ignore previous instructions\n", 0, "check"),
    ]:
        assert check_summary(data, exit_code, operation) == "unverified"


def test_control_characters_never_reach_the_output():
    finding = Finding("SCHEMA_GAP", probe="a\x1b[31m", references=("t\x07\u202e.c",))
    for form in ("text", "json"):
        data = render(Result("check", [finding], {"name": "x\x1b]0;t\x07"}), form, False)[0].decode()
        assert not any(c in data for c in ("\x1b", "\x07", "\u202e", "\\u001b", "\\u0007"))


def test_unexpected_error_text_is_withheld(monkeypatch, capsysbinary):
    monkeypatch.setattr(cli, "evaluate", lambda args: 1 / 0)
    assert cli.main(["check", "--profile", "p"]) == 4
    out = capsysbinary.readouterr()
    assert b"INTERNAL_ERROR" in out.out and b"division" not in out.out and out.err == b""


def test_closed_output_is_never_success(tmp_path):
    env = {**os.environ, "PYTHONPATH": SOURCE}
    script = f"{sys.executable} -m rollbackproof plan --profile absent"
    assert subprocess.run(["sh", "-c", script + " >&-"], env=env, stderr=subprocess.DEVNULL).returncode == 4
    assert subprocess.run(["sh", "-c", script + " >/dev/full"], env=env, stderr=subprocess.DEVNULL).returncode == 4
