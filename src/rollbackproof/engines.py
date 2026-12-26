"""Schema states as disposable databases inside the run directory (DP-03, DP-04).

A state is only reachable through the engine object that created it. No existing
database is ever opened by name.
"""

from __future__ import annotations

import secrets
import shutil
import subprocess
import time
from pathlib import Path

from .model import Stop
from .process import stop
from .sandbox import Bind, Sandbox


class SQLite:
    vendor = "sqlite"

    def __init__(self, root: Path) -> None:
        self.folder = root / "states"
        self.count = 0

    def start(self) -> None:
        self.folder.mkdir()

    def stop(self) -> None:
        pass

    def create(self) -> str:
        self.count += 1
        name = f"state{self.count}"
        (self.folder / name).mkdir(mode=0o700)
        return name

    def fork(self, source: str) -> str:
        # No process has the source open, so the copy with its journal files is consistent.
        self.count += 1
        name = f"state{self.count}"
        try:
            shutil.copytree(self.folder / source, self.folder / name, symlinks=True)
        except (OSError, shutil.Error):
            raise Stop("DATABASE_FAILED", "a state could not be copied") from None
        return name

    def seal(self, name: str) -> None:
        """States are separate directories, and a sandbox sees only its own."""

    def drop(self, name: str) -> None:
        shutil.rmtree(self.folder / name, ignore_errors=True)

    def access(self, name: str) -> tuple[dict, list[Bind]]:
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": "/state/db.sqlite3"}, [("--bind", str(self.folder / name), "/state")]


class Postgres:
    vendor = "postgres"
    ADMIN, ROLE = "dp_admin", "dp_application"

    def __init__(self, root: Path, sandbox: Sandbox, binaries: str) -> None:
        self.root, self.sandbox, self.binaries = root / "postgres", sandbox, binaries
        self.roots = (str(Path(binaries).parent),)
        self.admin_password, self.password = secrets.token_hex(24), secrets.token_hex(24)
        self.prefix = "dp_" + secrets.token_hex(6)
        self.count = 0
        self.server: subprocess.Popen | None = None

    def start(self) -> None:
        for name in ("", "home", "socket"):
            (self.root / name).mkdir(mode=0o700)
        home: Bind = ("--bind", str(self.root / "home"), "/state")
        done = self.sandbox.run([f"{self.binaries}/initdb", "-D", "/state/data", "-U", self.ADMIN, "--pwfile=/rollbackproof/password",
                                 "--auth-local=scram-sha-256", "--auth-host=reject", "-E", "UTF8", "--locale=C", "--no-sync"],
                                roots=self.roots, binds=[home], data={"/rollbackproof/password": self.admin_password.encode()}, timeout=120)
        if not done.ok:
            raise Stop("DATABASE_FAILED", "the cluster could not be created")
        data = self.root / "home" / "data"
        with open(data / "postgresql.conf", "a", encoding="ascii") as stream:
            # Durability is irrelevant for a disposable cluster. Autovacuum would hold connections to a state being copied.
            stream.write("\nlisten_addresses = ''\nunix_socket_directories = '/socket'\nport = 5432\nmax_connections = 200\n"
                         "fsync = off\nsynchronous_commit = off\nfull_page_writes = off\nautovacuum = off\nlogging_collector = off\n"
                         "shared_buffers = 64MB\n")
        (data / "pg_hba.conf").write_text("local all all scram-sha-256\n")
        self.server = self.sandbox.background([f"{self.binaries}/postgres", "-D", "/state/data"], roots=self.roots,
                                              binds=[home, ("--bind", str(self.root / "socket"), "/socket")])
        deadline = time.monotonic() + 60
        while not self._sql("SELECT 1;", required=False):
            if self.server.poll() is not None or time.monotonic() > deadline:
                raise Stop("DATABASE_FAILED", "the server did not start")
            time.sleep(0.1)
        self._sql(f"CREATE ROLE {self.ROLE} LOGIN PASSWORD '{self.password}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;"
                  "REVOKE ALL ON DATABASE postgres, template1 FROM PUBLIC;")

    def stop(self) -> None:
        if self.server is not None:
            stop(self.server)
            self.server = None

    def _sql(self, script: str, required: bool = True) -> bool:
        password = f"*:*:*:{self.ADMIN}:{self.admin_password}\n".encode()
        done = self.sandbox.run(["/usr/bin/env", "PGPASSFILE=/rollbackproof/pgpass", "PGCONNECT_TIMEOUT=10", f"{self.binaries}/psql",
                                 "-X", "-q", "-At", "-w", "-v", "ON_ERROR_STOP=1", "-h", "/socket", "-U", self.ADMIN, "-d", "postgres",
                                 "-f", "-"],
                                roots=self.roots, binds=[("--ro-bind", str(self.root / "socket"), "/socket")], stdin=script.encode(),
                                data={"/rollbackproof/pgpass": password}, timeout=120)
        if required and not done.ok:
            raise Stop("DATABASE_FAILED", "a state could not be prepared")
        return done.ok

    def _name(self) -> str:
        self.count += 1
        return f"{self.prefix}_{self.count}"

    def _open(self, name: str) -> str:
        return f"REVOKE ALL ON DATABASE {name} FROM PUBLIC; GRANT CONNECT, CREATE, TEMPORARY ON DATABASE {name} TO {self.ROLE};"

    def _close(self, name: str) -> str:
        return (f"REVOKE ALL ON DATABASE {name} FROM {self.ROLE};"
                f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{name}';")

    def create(self) -> str:
        name = self._name()
        self._sql(f"CREATE DATABASE {name} TEMPLATE template0; {self._open(name)}\n\\connect {name}\n"
                  f"GRANT ALL ON SCHEMA public TO {self.ROLE};")
        return name

    def fork(self, source: str) -> str:
        name = self._name()
        self._sql(f"{self._close(source)} CREATE DATABASE {name} TEMPLATE {source}; {self._open(name)}")
        return name

    def seal(self, name: str) -> None:
        """Withdraw access, so that later steps cannot reach a retained state."""
        self._sql(self._close(name))

    def drop(self, name: str) -> None:
        self._sql(f"DROP DATABASE {name} WITH (FORCE);", required=False)

    def access(self, name: str) -> tuple[dict, list[Bind]]:
        return ({"ENGINE": "django.db.backends.postgresql", "NAME": name, "HOST": "/socket", "PORT": "5432", "USER": self.ROLE,
                 "PASSWORD": self.password}, [("--ro-bind", str(self.root / "socket"), "/socket")])
