"""Schema states, probes, attribution and rollback (DP-04 to DP-08, DPQ-04, DPQ-05)."""

import json
import subprocess
import time

import pytest
from support import codes, commit, leftovers

from rollbackproof.contract import check_summary

ENGINES = pytest.mark.parametrize("engine", ["sqlite", "postgres"])


def found(value, code):
    return sorted((f["cell"], f.get("probe", ""), f.get("reason", "")) for f in value["findings"] if f["code"] == code)


def outcomes(value):
    return {(r["cell"], r["probe"]): r["outcome"] for r in value["scope"]["completed"]}


@ENGINES
def test_compatible_release_passes(project, private_home, engine):
    p = project(engine=engine)
    value = p.run("check")
    assert (value["verdict"], value["exit"], value["coverage_complete"], value["finding_count"]) == ("PASS", 0, True, 0)
    assert len(outcomes(value)) == 12 and set(outcomes(value).values()) == {"passed"} and value["scope"]["skipped"] == []
    assert all(r["assertions"] >= 1 for r in value["scope"]["completed"])
    assert not leftovers(private_home)


@ENGINES
def test_old_reader_of_a_renamed_column(project, engine):
    p = project("rename", engine)
    p.only("customer_read")
    value = p.run("check")
    assert (value["verdict"], codes(value)) == ("FAIL", ["OLD_CODE_NEW_SCHEMA"])
    assert value["coverage_complete"] and value["finding_count"] == 1
    assert found(value, "OLD_CODE_NEW_SCHEMA") == [("A/B", "customer_read", "SCHEMA_OBJECT_MISSING")]
    assert value["findings"][0]["references"][0] == "column shop_customer.full_name is missing"
    assert outcomes(value)["B/B", "customer_read"] == "passed"


def test_parallel_probes_do_not_change_the_result(project):
    p = project("enum")
    p.only("customer_read", "customer_insert", "invoice_worker", rollback=True)
    seen = []
    for limit in (1, 8):
        p.registry["limits"] = {"parallel_probes": limit}
        p.save()
        value = p.run("check")
        seen.append((value["findings"], outcomes(value)))
    assert seen[0] == seen[1]


def test_new_code_on_the_old_schema(project):
    p = project("rename")
    p.only("customer_read", strategy="code_first")
    value = p.run("check")
    assert codes(value) == ["NEW_CODE_OLD_SCHEMA"] and value["exit"] == 1
    p.only("customer_read", strategy="mixed")
    assert codes(p.run("check")) == ["NEW_CODE_OLD_SCHEMA", "OLD_CODE_NEW_SCHEMA"]


@ENGINES
def test_rollback_failure_is_not_hidden_by_a_clean_fixture(project, engine):
    p = project("enum", engine)
    p.only("customer_read", "invoice_worker", rollback=True)
    value = p.run("check")
    assert codes(value) == ["ROLLBACK_AFTER_WRITE"] and value["exit"] == 1
    assert found(value, "ROLLBACK_AFTER_WRITE") == [("A/B after B writes", "invoice_worker", "VALUE_UNKNOWN")]
    assert outcomes(value)["A/B", "invoice_worker"] == "passed"


def test_disabled_rollback_is_reported_as_untested(project):
    p = project("enum")
    p.only("invoice_worker")
    value = p.run("check")
    assert value["verdict"] == "PASS" and value["scope"]["rollback"] == "untested"
    assert "A/B after B writes" in [c["cell"] for c in value["scope"]["omitted_cells"]]


@ENGINES
def test_failing_data_migration_on_a_populated_table(project, private_home, engine):
    p = project(engine=engine)
    p.write("shop/migrations/0011_strict.py", """
from django.db import migrations


def strict(apps, editor):
    for customer in apps.get_model("shop", "Customer").objects.all():
        raise ValueError("secret-row-marker \\x1b[31m" + customer.email)


class Migration(migrations.Migration):
    dependencies = [("shop", "0010_fill_segment")]
    operations = [migrations.RunPython(strict)]
""")
    commit(p.path)
    p.only("customer_read", rollback=True)
    value = p.run("check")
    assert codes(value) == ["CELL_NOT_EXECUTED", "MIGRATION_FAILED"]
    assert (value["verdict"], value["coverage_complete"]) == ("FAIL", False)
    failure = next(f for f in value["findings"] if f["code"] == "MIGRATION_FAILED")
    assert failure["references"] == ["migration shop.0011_strict", "release file shop/migrations/0011_strict.py, line 7"]
    assert failure["reason"] == "VALUE_REJECTED"
    assert outcomes(value) == {("A/A", "customer_read"): "passed"}  # the original state still serves the control
    assert b"marker" not in value["raw"] and b"x1b" not in value["raw"] and not leftovers(private_home)


def test_broken_base_fixture_withholds_attribution(project):
    p = project("rename")
    p.probe_file("shop_common.py", (p.config / "probes/shop_common.py").read_text().replace("full_name=f", "nickname=f"))
    value = p.run("check")
    assert codes(value) == ["CELL_NOT_EXECUTED", "FIXTURE_FAILED"] and value["exit"] == 3


def test_mail_never_leaves_with_either_kind_of_settings(project):
    p = project()
    settings = (p.path / "site_config/settings.py").read_text()
    p.write("site_config/settings.py", settings + """
MAILERS = {"default": {"BACKEND": "django.core.mail.backends.smtp.EmailBackend", "OPTIONS": {"host": "smtp.invalid"}}, "bulk": {}}
""")
    commit(p.path)
    p.probe_file("extra.py", """
MAILBOX = "django.core.mail.backends.locmem.EmailBackend"


def old(probe):
    import rollbackproof_settings
    probe.equal(rollbackproof_settings.EMAIL_BACKEND, MAILBOX)
    probe.check(not hasattr(rollbackproof_settings, "MAILERS"))


def new(probe):
    import rollbackproof_settings
    probe.equal(rollbackproof_settings.MAILERS, {"default": {"BACKEND": MAILBOX}, "bulk": {"BACKEND": MAILBOX}})
    probe.check(not hasattr(rollbackproof_settings, "EMAIL_BACKEND"))
""")
    p.add_probe("mail", "old")
    p.registry["probes"]["mail"]["candidate"]["probe"] = "extra:new"
    p.only("mail")
    assert p.run("check")["verdict"] == "PASS"


def test_failures_name_the_line_but_never_its_text(project):
    p = project()
    p.write("shop/worker.py", "def advance_invoices():\n    raise RuntimeError('secret-row-marker')\n")
    commit(p.path)
    p.probe_file("extra.py", """
def forged(probe):
    code = compile("def f(): raise RuntimeError", "/source/secret-path-marker", "exec")
    scope = {}
    exec(code, scope)
    scope["f"]()


def wrong(probe):
    value = "secret-row-marker"
    probe.equal(value, "other")
""")
    p.add_probe("forged", "forged")
    p.add_probe("wrong", "wrong")
    p.only("invoice_worker", "forged", "wrong")
    value = p.run("check")
    where = {(f["cell"], f["probe"]): f.get("references") for f in value["findings"] if f["code"].endswith("CONTROL_FAILED")}
    line = 1 + (p.config / "probes/shop_common.py").read_text().splitlines().index(
        "    probe.equal(advance_invoices(), Invoice.objects.count())")
    assert where["B/B", "invoice_worker"] == [f"probe file shop_common.py, line {line}", "release file shop/worker.py, line 2"]
    assert where["A/A", "forged"] == ["probe file extra.py, line 6"]
    assert where["A/A", "wrong"] == ["probe file extra.py, line 11"]
    assert b"marker" not in value["raw"]


def test_fixture_without_rows_is_refused(project):
    p = project()
    p.probe_file("extra.py", "def nothing(): pass\n")
    for side in p.sides("candidate"):
        side["fixture"] = "extra:nothing"
    p.only("customer_read", rollback=True)
    value = p.run("check")
    assert codes(value) == ["CELL_NOT_EXECUTED", "ROLLBACK_NO_WRITES"] and value["exit"] == 3
    for side in p.sides("base"):
        side["fixture"] = "extra:nothing"
    p.save()
    assert codes(p.run("check")) == ["CELL_NOT_EXECUTED", "FIXTURE_FAILED"]


def test_failed_controls_withhold_attribution(project):
    p = project("rename")
    p.probe_file("extra.py", """
def always(probe):
    probe.check(False)

def candidate_only(probe):
    import django
    probe.check(django.VERSION < (5,))
""")
    p.add_probe("always", "always")
    p.add_probe("candidate_only", "candidate_only")
    p.only("always", "candidate_only", "customer_read")
    value = p.run("check")
    assert found(value, "BASE_CONTROL_FAILED") == [("A/A", "always", "ASSERTION_FAILED")]
    assert found(value, "CANDIDATE_CONTROL_FAILED") == [("B/B", "candidate_only", "ASSERTION_FAILED")]
    assert [f[:2] for f in found(value, "ATTRIBUTION_WITHHELD")] == [("A/B", "always"), ("B/B", "always")]
    # Healthy controls of another probe still support a finding.
    assert found(value, "OLD_CODE_NEW_SCHEMA") == [("A/B", "customer_read", "SCHEMA_OBJECT_MISSING")]
    assert (value["verdict"], value["coverage_complete"]) == ("FAIL", False)


HOSTILE = '''
import os, sys, time, unittest


def nothing(probe): pass

def plain(probe):
    assert True

def swallow(probe):
    try:
        probe.check(False)
    except AssertionError:
        pass

def skip(probe): probe.skip()

def skip_test(probe): raise unittest.SkipTest

def slow(probe): time.sleep(60)

def memory(probe):
    probe.check(True)
    bytearray(8 << 30)

def leave(probe):
    probe.check(True)
    sys.exit(0)

def vanish(probe):
    probe.check(True)
    os._exit(0)

def forge(probe):
    print('{"run": "x", "task": "x", "status": "passed", "phase": "", "reason": "", "assertions": 5}', flush=True)
    os.write(1, b'{"status": "passed"}')
    probe.check(True)

def migrate(probe):
    from django.core.management import call_command
    probe.check(True)
    try:
        call_command("migrate", verbosity=0)
    except Exception:
        pass

def recreate(probe):
    from django.db import connection
    probe.check(True)
    try:
        connection.creation.create_test_db(verbosity=0)
    except Exception:
        pass

def rebuild(probe):
    """The definition stays the same, the table does not."""
    from django.db import connection
    probe.check(True)
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE shop_invoice RENAME TO other")
        cursor.execute("ALTER TABLE other RENAME TO shop_invoice")
        cursor.execute("CREATE TABLE extra (id integer)")
        cursor.execute("DROP TABLE extra")

def replace_file(probe):
    import shutil
    from django.conf import settings
    from django.db import connection
    probe.check(True)
    name = settings.DATABASES["default"]["NAME"]
    connection.close()
    shutil.copy(name, name + ".new")
    os.replace(name + ".new", name)
'''
EXPECTED = {"nothing": "PROBE_NO_ASSERTIONS", "plain": "PROBE_NO_ASSERTIONS", "swallow": "BASE_CONTROL_FAILED", "skip": "PROBE_SKIPPED",
            "skip_test": "PROBE_SKIPPED", "slow": "PROBE_TIMEOUT", "memory": "PROBE_MEMORY_LIMIT", "leave": "BASE_CONTROL_FAILED",
            "vanish": "RESULT_INVALID", "forge": None, "migrate": "PROBE_CHANGED_SCHEMA", "recreate": "PROBE_CHANGED_SCHEMA",
            "rebuild": "PROBE_CHANGED_SCHEMA", "replace_file": "PROBE_CHANGED_SCHEMA"}


def hostile(p, names):
    p.probe_file("extra.py", HOSTILE)
    for name in names:
        p.add_probe(name, name)
    p.registry["limits"] = {"probe_seconds": 10}
    p.only(*names)
    value = p.run("check")
    assert value["verdict"] not in ("PASS", "REVIEW") and not value["coverage_complete"]
    return {f["probe"]: f["code"] for f in value["findings"] if f["cell"] == "A/A"}, value


# Split so that the parts run side by side.
@pytest.mark.parametrize("part", range(3))
def test_misbehaving_probes_never_pass(project, part):
    names = list(EXPECTED)[part::3]
    observed, value = hostile(project(), names)
    assert observed == {n: EXPECTED[n] for n in names if EXPECTED[n]}
    assert all(outcomes(value)["A/A", n] == "passed" for n in names if EXPECTED[n] is None)


def test_replaced_postgres_schema_is_noticed(project):
    observed, _ = hostile(project(engine="postgres"), ["migrate", "recreate"])
    assert set(observed.values()) == {"PROBE_CHANGED_SCHEMA"}


def test_probes_start_from_clean_state(project):
    p = project()
    p.probe_file("extra.py", """
def wipe(probe):
    from shop.models import Customer
    probe.check(Customer.objects.count() == 50)
    Customer.objects.all().delete()
""")
    p.add_probe("first", "wipe")
    p.add_probe("second", "wipe")
    p.only("first", "second", rollback=False)
    assert p.run("check")["verdict"] == "PASS"


def test_missing_worker_is_incomplete_but_others_run(project):
    p = project("rename")
    p.profile.update(probes=["customer_read", "billing_worker"], rollback=False)
    p.save()
    value = p.run("check")
    assert codes(value) == ["OLD_CODE_NEW_SCHEMA", "PROBE_MISSING"]
    assert (value["verdict"], value["exit"], value["coverage_complete"]) == ("FAIL", 1, False)
    assert {r["probe"] for r in value["scope"]["skipped"]} == {"billing_worker"}


def test_untested_table_needs_review(project):
    p = project()
    p.write("shop/models.py", (p.path / "shop/models.py").read_text().replace('    note = models.TextField(blank=True, default="")\n', ""))
    p.write("shop/migrations/0011_drop_note.py", """
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("shop", "0010_fill_segment")]
    operations = [migrations.RemoveField("invoice", "note")]
""")
    commit(p.path)
    p.only("customer_read")
    value = p.run("check")
    assert (value["verdict"], value["exit"], codes(value)) == ("REVIEW", 5, ["SCHEMA_GAP"])
    assert value["findings"][0]["references"] == ["column shop_invoice.note is missing"]


def test_untested_table_is_reported_for_a_rollback_without_that_cell(project):
    """Code first does not require old code on the new schema, but a rollback runs exactly that."""
    p = project("rename")
    p.only("invoice_worker", strategy="code_first", rollback=True)
    value = p.run("check")
    assert found(value, "SCHEMA_GAP") == [("A/B after B writes", "", ""), ("B/A", "", "")] and value["exit"] == 5


def test_stricter_column_needs_review(project):
    p = project()
    p.profile["base"] = p.candidate  # there, segment is nullable
    p.write("shop/models.py", (p.path / "shop/models.py").read_text().replace("max_length=20, null=True", "max_length=20"))
    p.write("shop/migrations/0011_required.py", """
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("shop", "0010_fill_segment")]
    operations = [migrations.RunSQL("UPDATE shop_customer SET segment = 'x'"),
                  migrations.AlterField("customer", "segment", models.CharField(max_length=20))]
""")
    commit(p.path)
    p.only("invoice_worker")
    value = p.run("check")
    assert codes(value) == ["SCHEMA_GAP"]
    assert value["findings"][0]["references"] == ["column shop_customer.segment is stricter: it became required"]


@pytest.mark.parametrize("statement", ["CREATE EXTENSION file_fdw", "CREATE EXTENSION not_installed", "CREATE ROLE other"])
def test_missing_privilege_is_not_blamed_on_the_release(project, statement):
    p = project(engine="postgres")
    p.write("shop/migrations/0011_privileged.py", f"""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("shop", "0010_fill_segment")]
    operations = [migrations.RunSQL({statement!r})]
""")
    commit(p.path)
    p.only("customer_read")
    value = p.run("check")
    assert codes(value) == ["CELL_NOT_EXECUTED", "ENGINE_LIMITATION"] and value["exit"] == 3


def test_trusted_extension_and_concurrent_index_work(project):
    p = project(engine="postgres")
    p.write("shop/migrations/0011_index.py", """
from django.db import migrations


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("shop", "0010_fill_segment")]
    operations = [migrations.RunSQL("CREATE EXTENSION citext"),
                  migrations.RunSQL("CREATE INDEX CONCURRENTLY extra ON shop_customer (full_name)")]
""")
    commit(p.path)
    p.only("customer_read")
    assert p.run("check")["verdict"] == "PASS"


def test_forgotten_migration_needs_review(project):
    p = project()
    p.write("shop/models.py", (p.path / "shop/models.py").read_text() + "    extra = models.CharField(max_length=5, null=True)\n")
    commit(p.path)
    p.only("customer_read")
    value = p.run("check")
    assert found(value, "SCHEMA_GAP") == [("B/B", "", "")] and value["exit"] == 5


@pytest.mark.parametrize("text, code", [
    ('DATABASES["replica"] = dict(DATABASES["default"])', "SETTINGS_UNSUPPORTED"),
    ('MIGRATION_MODULES = {"shop": None}', "MIGRATIONS_DISABLED"),
    ('raise RuntimeError("settings-marker")', "CANDIDATE_STARTUP_FAILED"),
])
def test_unusable_candidate_settings(project, text, code):
    p = project()
    p.write("site_config/settings.py", (p.path / "site_config/settings.py").read_text() + text + "\n")
    commit(p.path)
    p.only("customer_read")
    value = p.run("check")
    assert codes(value) == sorted(["CELL_NOT_EXECUTED", code]) and b"settings-marker" not in value["raw"]


def test_other_engine_needs_review(project):
    p = project()
    for release in ("base", "candidate"):
        for side in p.sides(release):
            del side["environment"]["SHOP_ENGINE"]  # the project then selects PostgreSQL
    p.only("customer_read")
    value = p.run("check")
    assert (codes(value), value["exit"]) == (["ENGINE_DIFFERS"], 5)


def test_run_limit(project, private_home):
    p = project()
    p.probe_file("extra.py", "import time\n\n\ndef slow(probe):\n    time.sleep(50)\n    probe.check(True)\n")
    p.add_probe("slow", "slow")
    p.registry["limits"] = {"run_seconds": 5}
    p.only("slow")
    value = p.run("check")
    assert codes(value) == ["CELL_NOT_EXECUTED", "RUN_TIMEOUT"] and value["exit"] == 3 and not leftovers(private_home)


def test_plan_id_and_moved_references(project):
    p = project()
    p.only("customer_read")
    plan_id = p.run("plan")["scope"]["plan_id"]
    assert p.run("check", "--plan-id", plan_id)["verdict"] == "PASS"
    commit(p.path, "moved")
    value = p.run("check", "--plan-id", plan_id)
    assert codes(value) == ["CELL_NOT_EXECUTED", "PLAN_CHANGED"] and not value["scope"]["completed"]


def test_reference_moved_during_the_run(project, tmp_path):
    p = project()
    p.only("customer_read")
    place = tmp_path / "temporary"
    place.mkdir()
    child = subprocess.Popen(p.argv("check", "--format", "json"), cwd=p.path, env=p.environment(TMPDIR=str(place)), stdout=subprocess.PIPE)
    deadline = time.time() + 60
    while not list(place.iterdir()):
        assert child.poll() is None and time.time() < deadline, "the check never started"
        time.sleep(0.05)
    commit(p.path, "moved")
    value = json.loads(child.communicate(timeout=60)[0])
    assert (codes(value), child.returncode) == (["REFERENCE_MOVED"], 5)
    assert value["scope"]["releases"]["candidate"]["commit"] == p.candidate


def test_evidence_must_name_both_releases(project):
    p = project()
    p.only("customer_read")
    (p.config / "evidence").mkdir()
    record = {"schema_version": 1, "evidence_id": "run-7", "base": p.base, "candidate": p.candidate}
    place = p.config / "evidence/run-7.json"
    place.write_text(json.dumps(record))
    assert p.run("check", "--evidence", "run-7")["scope"]["proofrun_evidence"] == "run-7"
    place.write_text(json.dumps({**record, "base": p.candidate}))
    value = p.run("check", "--evidence", "run-7")
    assert (codes(value), value["exit"]) == (["EVIDENCE_MISMATCH"], 2) and b"run-7" not in value["raw"]
    assert codes(p.run("check", "--evidence", "absent")) == ["EVIDENCE_MISMATCH"]


def test_restricted_summary_and_text_agree_with_the_full_result(project):
    p = project("rename")
    p.only("customer_read")
    brief = subprocess.run(p.argv("check", "--format", "json", "--summary-only"), cwd=p.path, env=p.environment(), capture_output=True)
    assert check_summary(brief.stdout, brief.returncode, "check") == "FAIL" and brief.stderr == b""
    assert json.loads(brief.stdout)["codes"] == ["OLD_CODE_NEW_SCHEMA"]
    text = subprocess.run(p.argv("check"), cwd=p.path, env=p.environment(), capture_output=True)
    assert text.returncode == brief.returncode == 1 and text.stdout.startswith(b"RollbackProof check: FAIL\nCoverage complete: yes\n")
    for marker in (b"secret-marker", b"password-marker", b"example.invalid", b"\x1b", str(p.path).encode()):
        assert marker not in text.stdout + brief.stdout
