"""Code that runs inside the sandbox with the interpreter of one release.

Standard library only. It verifies the boundary first. Until then neither
site-packages nor project code is importable, because the interpreter was
started with -I and -S. Exactly one JSON object leaves through the original
standard output, and the result never contains exception text.
"""

import hashlib
import importlib
import json
import os
import re
import resource
import site
import sys
import types

WRITABLE = ("/tmp", "/state", "/dev", "/proc")
NAMESPACES = ("net", "pid", "mnt", "ipc", "uts", "user")
FLAGS = {}


class Skip(BaseException):
    pass


class Blocked(Exception):
    pass


class Failure(Exception):
    """A bounded outcome of one step."""

    def __init__(self, status, phase="", reason="", **extra):
        super().__init__(status)
        self.report = dict(status=status, phase=phase, reason=reason, **extra)


# Boundary ---------------------------------------------------------------

def boundary_problem(config):
    """Return why this process is not isolated, or an empty string."""
    try:
        for name in NAMESPACES:
            if os.readlink("/proc/self/ns/" + name) == config["host"][name]:
                return "namespace " + name
        with open("/proc/net/dev") as stream:
            if {line.split(":")[0].strip() for line in stream if ":" in line} != {"lo"}:
                return "network interface"
        with open("/proc/net/route") as stream:
            if len(stream.read().splitlines()) > 1:
                return "network route"
        with open("/proc/self/status") as stream:
            status = dict(line.rstrip("\n").split(":\t", 1) for line in stream if ":\t" in line)
        if status["NoNewPrivs"].strip() != "1" or any(int(status[k], 16) for k in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")):
            return "privileges"
        if os.getuid() == 0 or os.geteuid() == 0:
            return "user"
        with open("/proc/self/mountinfo") as stream:
            for line in stream:
                fields = line.split()
                place = fields[4]
                if "ro" not in fields[5].split(",") and not any(place == w or place.startswith(w + "/") for w in WRITABLE):
                    return "writable mount"
        for path in ("/run", "/var", "/root", "/sys", "/etc/shadow", *config["hidden"]):
            if not os.path.lexists(path):
                continue
            leading = {v[len(path):].strip("/").split("/")[0] for v in config["visible"] if v.startswith(path.rstrip("/") + "/")}
            if not os.path.isdir(path) or set(os.listdir(path)) - leading:
                return "host directory"
        if set(os.environ) - {"PATH", "HOME", "LANG", "LC_CTYPE", "PWD"}:
            return "environment"
    except (OSError, ValueError, KeyError, IndexError):
        return "unreadable"
    return ""


def limit_resources(memory):
    for kind, value in ((resource.RLIMIT_AS, memory), (resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, 4 << 30)):
        resource.setrlimit(kind, (value, value))


# Settings ---------------------------------------------------------------

def vendor_of(engine):
    last = str(engine).rpartition(".")[2]
    return {"sqlite3": "sqlite", "spatialite": "sqlite", "postgresql": "postgres", "postgis": "postgres", "dummy": ""}.get(last, "other")


def generate_settings(config):
    """Supply the project settings with every outside connection replaced."""
    project = importlib.import_module(config["settings"])
    place = os.path.realpath(getattr(project, "__file__", None) or "/")
    if not place.startswith("/source/"):
        raise Failure("failed", "startup", "SETTINGS_NOT_FROM_RELEASE")
    module = types.ModuleType("rollbackproof_settings")
    module.__file__ = "/rollbackproof/settings.py"
    for name in dir(project):
        if name.isupper():
            setattr(module, name, getattr(project, name))
    databases = getattr(module, "DATABASES", None) or {}
    if set(databases) - {"default"}:
        raise Failure("settings", "startup", "MULTIPLE_DATABASES")
    replaced = getattr(module, "MIGRATION_MODULES", {})
    if not isinstance(replaced, dict) or any(value is None for value in replaced.values()):
        raise Failure("settings", "startup", "MIGRATIONS_DISABLED")
    original = databases.get("default", {})
    FLAGS["project_engine"] = vendor_of(original.get("ENGINE", "dummy"))
    database = dict(config["database"], ATOMIC_REQUESTS=bool(original.get("ATOMIC_REQUESTS", False)), CONN_MAX_AGE=0)
    module.DATABASES = {"default": database}
    module.CACHES = {alias: {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": alias}
                     for alias in {"default", *(getattr(module, "CACHES", None) or {})}}
    mailbox = "django.core.mail.backends.locmem.EmailBackend"
    if hasattr(module, "MAILERS"):  # Django 6.1 or later refuses to start with both settings
        module.MAILERS = {alias: {"BACKEND": mailbox} for alias in module.MAILERS or {}}
    else:
        module.EMAIL_BACKEND = mailbox
    module.LOGGING_CONFIG = None
    module.MEDIA_ROOT = "/tmp/media"
    module.ALLOWED_HOSTS = ["*"]
    # Worker tasks run in this process, never through a broker.
    module.CELERY_TASK_ALWAYS_EAGER = module.CELERY_ALWAYS_EAGER = True
    module.CELERY_TASK_EAGER_PROPAGATES = module.CELERY_EAGER_PROPAGATES_EXCEPTIONS = True
    module.CELERY_BROKER_URL = module.BROKER_URL = "memory://"
    module.TASKS = {alias: {"BACKEND": "django.tasks.backends.immediate.ImmediateBackend"}
                    for alias in {"default", *(getattr(module, "TASKS", None) or {})}}
    sys.modules[module.__name__] = module


def block_migrations():
    """A probe that migrates or builds a test database would replace the schema under test."""
    from django.db.backends.base.creation import BaseDatabaseCreation
    from django.db.migrations.executor import MigrationExecutor

    def refuse(*args, **kwargs):
        FLAGS["blocked"] = True
        raise Blocked("the database is supplied by RollbackProof")

    MigrationExecutor.migrate = refuse
    BaseDatabaseCreation.create_test_db = refuse
    BaseDatabaseCreation.clone_test_db = refuse
    BaseDatabaseCreation.destroy_test_db = refuse


# Schema -----------------------------------------------------------------

POSTGRES_SCHEMA = (
    "SELECT 'relation', n.nspname, c.relname, c.relkind::text, c.oid::text, '' FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace"
    " WHERE {visible}",
    "SELECT 'column', c.relname, a.attname, format_type(a.atttypid, a.atttypmod),"
    " a.attnotnull::text || a.attidentity::text || a.attgenerated::text, coalesce(pg_get_expr(d.adbin, d.adrelid), '')"
    " FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid"
    " JOIN pg_namespace n ON n.oid=c.relnamespace LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum"
    " WHERE a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r','p','v','m','f') AND {visible}",
    "SELECT 'constraint', conrelid::regclass::text, conname, pg_get_constraintdef(k.oid), convalidated::text, '' FROM pg_constraint k"
    " JOIN pg_namespace n ON n.oid=k.connamespace WHERE {visible}",
    "SELECT 'index', schemaname, tablename, indexname, indexdef, '' FROM pg_indexes WHERE schemaname NOT IN ('pg_catalog',"
    " 'information_schema')",
    "SELECT 'trigger', tgrelid::regclass::text, tgname, pg_get_triggerdef(t.oid), tgenabled::text, '' FROM pg_trigger t"
    " WHERE NOT tgisinternal",
    "SELECT 'enum', n.nspname, t.typname, e.enumlabel, e.enumsortorder::text, '' FROM pg_enum e JOIN pg_type t ON t.oid=e.enumtypid"
    " JOIN pg_namespace n ON n.oid=t.typnamespace",
    "SELECT 'function', n.nspname, p.proname, md5(pg_get_functiondef(p.oid)), '', '' FROM pg_proc p JOIN pg_namespace n"
    " ON n.oid=p.pronamespace WHERE p.prokind IN ('f','p') AND {visible}",
)
VISIBLE = "n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp%'"


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def skip_durability(sender, connection, **kwargs):
    """A disposable database needs no disk synchronization. Transactions behave the same without it."""
    if connection.vendor == "sqlite":
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA synchronous=OFF")


class Schema:
    """Read the schema through its own connection to the supplied database."""

    def __init__(self, config):
        from django.db import connection

        self.connection, self.vendor = connection, config["vendor"]
        self.path = config["database"]["NAME"]
        # Closing a descriptor of a SQLite file would drop its locks, so this one stays open until the process ends.
        self.held = os.open(self.path, os.O_RDONLY) if self.vendor == "sqlite" and os.path.exists(self.path) else None

    def rows(self, statement):
        with self.connection.cursor() as cursor:
            cursor.execute(statement)
            return [list(row) for row in cursor.fetchall()]

    def migrations(self):
        exists = "SELECT 1 FROM sqlite_master WHERE name='django_migrations'" if self.vendor == "sqlite" else \
            "SELECT 1 FROM pg_class WHERE relname='django_migrations'"
        return sorted(self.rows("SELECT app, name FROM django_migrations")) if self.rows(exists) else []

    def identity(self):
        """Return the logical schema digest and a value that also changes when the database is replaced."""
        if self.vendor == "sqlite":
            logical = self.rows("SELECT type, name, tbl_name, coalesce(sql, '') FROM sqlite_master")
            info = os.stat(self.path)
            held = os.fstat(self.held) if self.held is not None else info
            physical = [self.rows("PRAGMA schema_version"), info.st_ino, held.st_ino, held.st_nlink]
        else:
            found = [row for statement in POSTGRES_SCHEMA for row in self.rows(statement.format(visible=VISIBLE))]
            logical = [row[:4] if row[0] == "relation" else row for row in found]
            physical = [self.rows("SELECT oid::text FROM pg_database WHERE datname=current_database()"),
                        sorted(row[4] for row in found if row[0] == "relation")]
        logical = fingerprint([sorted(logical), self.migrations()])
        return logical, fingerprint([logical, physical])

    def tables(self):
        """Map each table to its columns. The value tells whether an insert must name the column."""
        result = {}
        if self.vendor == "sqlite":
            for (name,) in self.rows("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                quoted = name.replace('"', '""')
                result[name] = {row[1]: bool(row[3] and row[4] is None and not row[5] and row[6] == 0)
                                for row in self.rows('PRAGMA table_xinfo("%s")' % quoted)}
        else:
            for table, column, needed in self.rows(
                    "SELECT c.relname, a.attname, a.attnotnull AND NOT a.atthasdef AND a.attidentity='' FROM pg_attribute a"
                    " JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace"
                    " WHERE a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r','p') AND " + VISIBLE):
                result.setdefault(table, {})[column] = needed
        return result

    def contents(self):
        """Digest all rows, to tell whether a loader wrote anything."""
        parts = []
        for table in sorted(self.tables()):
            if table == "django_migrations":
                continue
            quoted = '"%s"' % table.replace('"', '""')
            count = self.rows("SELECT count(*) FROM " + quoted)[0][0]
            parts.append([table, count])
            if count <= 100000:
                parts.append(sorted(hashlib.sha256(repr(r).encode("utf-8", "backslashreplace")).hexdigest()
                                    for r in self.rows("SELECT * FROM " + quoted)))
        return fingerprint(parts)


def model_columns():
    from django.apps import apps

    result = {}
    for model in apps.get_models(include_auto_created=True):
        meta = model._meta
        if meta.managed and not meta.proxy and '"' not in meta.db_table:
            columns = result.setdefault(meta.db_table, set())
            columns.update(f.column for f in meta.local_concrete_fields if f.column)
    return {table: sorted(columns) for table, columns in result.items()}


# Steps ------------------------------------------------------------------

def state_of(error):
    cause = getattr(error, "__cause__", None)
    return getattr(cause, "sqlstate", None) or getattr(cause, "pgcode", None)


def reason_of(error):
    """Map an exception to a bounded code. Its text may quote data and is dropped."""
    names = [c.__name__ for c in type(error).__mro__]
    if "MemoryError" in names:
        return "MEMORY_LIMIT"
    if "AssertionError" in names:
        return "ASSERTION_FAILED"
    if isinstance(error, SystemExit):
        return "EXIT_REQUESTED"
    state = state_of(error)
    if state in ("42703", "42P01", "42883", "3F000") or \
            "OperationalError" in names and re.search(r"no such (table|column)|has no column", str(error)):
        return "SCHEMA_OBJECT_MISSING"
    for name, code in (("IntegrityError", "CONSTRAINT_VIOLATED"), ("DataError", "VALUE_REJECTED"), ("DatabaseError", "DATABASE_ERROR"),
                       ("ImportError", "IMPORT_FAILED"), ("ImproperlyConfigured", "SETTINGS_REJECTED"),
                       ("ObjectDoesNotExist", "ROW_MISSING"), ("FieldError", "FIELD_UNKNOWN"),
                       ("LookupError", "VALUE_UNKNOWN"), ("ValueError", "VALUE_REJECTED"), ("OSError", "SYSTEM_ERROR")):
        if name in names:
            return code
    return "OTHER_EXCEPTION"


def places_of(error):
    """Name the innermost line of the probe and of the release. Lines are numbers only, their text may hold data."""
    found, trace = {}, error.__traceback__
    while trace is not None:
        name = trace.tb_frame.f_code.co_filename
        for kind in ("probes", "source"):
            if name.startswith("/" + kind + "/"):
                found[kind] = [kind, name[len(kind) + 2:], trace.tb_lineno]
        trace = trace.tb_next
    return [found[kind] for kind in ("probes", "source") if kind in found]


class Probe:
    """The object passed to a probe function. Only its checks count as assertions."""

    def __init__(self, arguments):
        self.arguments = tuple(arguments)
        self.assertions = 0
        self.failed = False

    def check(self, condition):
        self.assertions += 1
        if not condition:
            self.failed = True
            raise AssertionError

    def equal(self, first, second):
        self.check(first == second)

    def skip(self):
        raise Skip


def load_callable(name):
    module, _, function = name.partition(":")
    if "rollbackproof_probes" not in sys.modules:
        package = types.ModuleType("rollbackproof_probes")
        package.__path__ = ["/probes"]
        sys.modules["rollbackproof_probes"] = package
    return getattr(importlib.import_module("rollbackproof_probes." + module), function)


def start(config, blocked):
    """Boot the release as one of its own processes would."""
    try:
        generate_settings(config)
        os.environ["DJANGO_SETTINGS_MODULE"] = "rollbackproof_settings"
        if blocked:
            block_migrations()
        from django.db.backends.signals import connection_created

        connection_created.connect(skip_durability, dispatch_uid="rollbackproof")
        schema = Schema(config)
        before = schema.identity()
        import django

        django.setup()
    except (Failure, Skip):
        raise
    except BaseException as error:
        raise Failure("failed", "startup", reason_of(error), places=places_of(error)) from None
    return schema, before


def reset_connection():
    from django.db import connections

    connections.close_all()


def step_migrate(config):
    from django.db.migrations.executor import MigrationExecutor  # imported before start() so that it can be observed

    original = MigrationExecutor.apply_migration

    def observed(self, state, migration, *args, **kwargs):
        FLAGS["migration"] = "%s.%s" % (migration.app_label, migration.name)
        result = original(self, state, migration, *args, **kwargs)
        FLAGS["applied"] = FLAGS.get("applied", 0) + 1
        return result

    MigrationExecutor.apply_migration = observed
    schema, _ = start(config, blocked=False)
    from django.core.management import call_command

    try:
        call_command("migrate", interactive=False, verbosity=0)
    except BaseException as error:
        # Insufficient privilege, unsupported feature and missing extension file say nothing about the release.
        status = "limitation" if state_of(error) in ("42501", "0A000", "58P01") else "failed"
        raise Failure(status, "migration", reason_of(error), migration=FLAGS.get("migration", ""), places=places_of(error)) from None
    reset_connection()
    return {"schema": schema.identity()[0], "tables": schema.tables(), "models": model_columns(), "applied": FLAGS.get("applied", 0),
            "project_engine": FLAGS["project_engine"]}


def step_fixture(config):
    schema, before = start(config, blocked=True)
    contents = schema.contents()
    for index, name in enumerate(config["callables"]):
        try:
            load_callable(name)()
        except BaseException as error:
            raise Failure("failed", "fixture", reason_of(error), index=index, places=places_of(error)) from None
        reset_connection()
        after = schema.contents()
        if after == contents:
            raise Failure("no_rows", "fixture", "NO_ROWS_WRITTEN", index=index)
        contents = after
    if FLAGS.get("blocked") or schema.identity() != before:
        raise Failure("changed", "fixture", "SCHEMA_CHANGED")
    return {"schema": before[0]}


def step_probe(config):
    schema, before = start(config, blocked=True)
    if before[0] != config["schema"]:
        raise Failure("mismatch", "startup", "SCHEMA_MISMATCH")
    probe, failure = Probe(config["arguments"]), None
    try:
        function = load_callable(config["callable"])
        function(probe)
        if probe.failed:
            failure = Failure("failed", "probe", "ASSERTION_FAILED")
        elif not probe.assertions:
            failure = Failure("no_assertions", "probe", "NO_ASSERTIONS")
    except Skip:
        failure = Failure("skipped", "probe", "SKIPPED")
    except BaseException as error:
        skipped = type(error).__name__ in ("SkipTest", "Skipped")
        reason = reason_of(error)
        failure = Failure("skipped", "probe", "SKIPPED") if skipped else \
            Failure("memory" if reason == "MEMORY_LIMIT" else "failed", "probe", reason, places=places_of(error))
    try:
        reset_connection()
        changed = schema.identity() != before
    except BaseException:
        changed = True
    if changed or FLAGS.get("blocked"):
        raise Failure("changed", "probe", "SCHEMA_CHANGED")
    if failure:
        failure.report["assertions"] = probe.assertions
        raise failure
    return {"assertions": probe.assertions}


def main():
    channel = os.dup(1)
    config = json.loads(sys.stdin.buffer.read())
    null = os.open(os.devnull, os.O_RDWR)
    for number in (0, 1, 2):
        os.dup2(null, number)
    report = {"run": config["run"], "task": config["task"]}
    problem = boundary_problem(config)
    try:
        if problem:
            raise Failure("boundary", "startup", problem)
        if config["step"] == "boundary":
            details = {}
        else:
            limit_resources(config["memory"])
            os.environ.update(config["environment"])
            sys.path.insert(0, os.path.normpath("/source/" + config["source_root"]))
            os.chdir(sys.path[0])
            site.main()
            details = {"migrate": step_migrate, "fixture": step_fixture, "probe": step_probe}[config["step"]](config)
        report.update(status="passed", phase="", reason="", **details)
    except Failure as failure:
        report.update(failure.report)
    except BaseException as error:
        report.update(status="failed", phase="startup", reason=reason_of(error))
    data = json.dumps(report).encode() + b"\n"
    while data:
        data = data[os.write(channel, data):]
    # Threads and exit handlers of the application must not outlive or alter the result.
    os._exit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
