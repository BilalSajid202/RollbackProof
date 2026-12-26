"""Owned resources of one run: temporary root, marker, lock and journal (DP-09)."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import tempfile
import time
import uuid
from pathlib import Path

from .config import user_directory
from .model import Stop
from .strictjson import JsonProblem, loads

VERSION = 1
MARKER = ".rollbackproof-run"
_KEYS = {"schema_version", "run_id", "root", "token", "device", "inode", "status"}


def state_directory() -> Path:
    return user_directory("XDG_STATE_HOME", ".local/state") / "rollbackproof" / "runs"


def _write_atomic(path: Path, data: bytes) -> None:
    temporary = path.with_name(path.name + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


class Workspace:
    """Create with ``create`` or reopen an interrupted one with ``reopen``. The lock lives as long as the process."""

    def __init__(self, run_id: str, root: Path, token: str, lock: int) -> None:
        self.run_id, self.root, self.token, self._lock = run_id, root, token, lock
        self.device = self.inode = 0

    @classmethod
    def create(cls, repository: Path) -> Workspace:
        states, temporary = state_directory(), Path(os.path.realpath(tempfile.gettempdir()))
        for place in (Path(os.path.realpath(states)), temporary):
            if place.is_relative_to(os.path.realpath(repository)):
                raise Stop("ISOLATION_REFUSED", "the state or temporary directory lies inside the examined repository")
        states.mkdir(mode=0o700, parents=True, exist_ok=True)
        run_id, token = uuid.uuid4().hex, uuid.uuid4().hex
        lock = os.open(states / f"{run_id}.lock", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self = cls(run_id, temporary / f"rollbackproof-{run_id}", token, lock)
        # The journal exists before the directory, so an interruption at any point leaves a trace.
        self._record("creating")
        self.root.mkdir(mode=0o700)
        (self.root / MARKER).write_text(f"{run_id} {token}\n")
        info = os.lstat(self.root)
        self.device, self.inode = info.st_dev, info.st_ino
        self._record("active")
        return self

    @property
    def journal(self) -> Path:
        return state_directory() / f"{self.run_id}.json"

    def _record(self, status: str) -> None:
        value = {"schema_version": VERSION, "run_id": self.run_id, "root": str(self.root),
                 "token": hashlib.sha256(self.token.encode()).hexdigest() if len(self.token) == 32 else self.token,
                 "device": self.device, "inode": self.inode, "status": status}
        _write_atomic(self.journal, json.dumps(value).encode() + b"\n")

    @classmethod
    def reopen(cls, run_id: str) -> Workspace:
        journal = state_directory() / f"{run_id}.json"
        try:
            with os.fdopen(os.open(journal, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                data = stream.read(65537)
        except FileNotFoundError:
            raise Stop("RUN_UNKNOWN") from None
        except OSError:
            raise Stop("STATE_UNSUPPORTED") from None
        try:
            value = loads(data)
        except JsonProblem:
            value = None
        if not isinstance(value, dict) or set(value) != _KEYS or value["schema_version"] != VERSION or value["run_id"] != run_id \
                or value["status"] not in ("creating", "active", "cleaning") or type(value["device"]) is not int \
                or type(value["inode"]) is not int or not isinstance(value["token"], str) \
                or not re.fullmatch(r"[0-9a-f]{64}", value["token"]) or not isinstance(value["root"], str) \
                or os.path.normpath(value["root"]) != value["root"] or os.path.basename(value["root"]) != f"rollbackproof-{run_id}" \
                or not value["root"].startswith("/"):
            raise Stop("STATE_UNSUPPORTED")
        lock = os.open(state_directory() / f"{run_id}.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(lock)
            raise Stop("RUN_ACTIVE") from None
        self = cls(run_id, Path(value["root"]), value["token"], lock)
        self.device, self.inode = value["device"], value["inode"]
        return self

    def verify(self) -> bool:
        """Confirm ownership again before removal. Return False when nothing is left to remove."""
        problem = Stop("OWNERSHIP_UNVERIFIED")
        try:
            info = os.lstat(self.root)
        except FileNotFoundError:
            return False
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise problem
        marker = self.root / MARKER
        try:
            with os.fdopen(os.open(marker, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                text = stream.read(200).decode("ascii", "replace").split()
        except FileNotFoundError:
            # Interrupted between the directory and its marker: only an empty directory is safe to remove.
            if not self.inode and not os.listdir(self.root):
                return True
            raise problem from None
        except OSError:
            raise problem from None
        expected = self.token if len(self.token) == 64 else hashlib.sha256(self.token.encode()).hexdigest()
        if len(text) != 2 or text[0] != self.run_id or hashlib.sha256(text[1].encode()).hexdigest() != expected \
                or self.inode and (info.st_dev, info.st_ino) != (self.device, self.inode):
            raise problem
        return True

    def destroy(self) -> None:
        """Stop owned processes and remove owned files. The journal goes last."""
        self._record("cleaning")
        self._stop_processes()
        if self.verify():
            _remove(self.root)
            if os.path.lexists(self.root):
                raise Stop("CLEANUP_INCOMPLETE")
        self.journal.unlink(missing_ok=True)
        (state_directory() / f"{self.run_id}.lock").unlink(missing_ok=True)
        self.release()

    def release(self) -> None:
        if self._lock >= 0:
            os.close(self._lock)
            self._lock = -1

    def _stop_processes(self) -> None:
        deadline = time.monotonic() + 10
        while owned := owned_processes(self.root):
            if time.monotonic() > deadline:
                raise Stop("CLEANUP_INCOMPLETE")
            for pid in owned:
                try:
                    handle = os.pidfd_open(pid)
                except OSError:
                    continue
                try:
                    if pid in owned_processes(self.root, pid):  # the ID could have been reused before the handle was opened
                        signal.pidfd_send_signal(handle, signal.SIGKILL)
                except OSError:
                    pass
                finally:
                    os.close(handle)
            time.sleep(0.05)


def owned_processes(root: Path, only: int | None = None) -> list[int]:
    """Find sandboxes that were started with a directory of this run. The run ID makes the path unique."""
    prefix, found = os.fsencode(root) + b"/", []
    for name in [str(only)] if only else os.listdir("/proc"):
        if not name.isdigit() or int(name) == os.getpid():
            continue
        try:
            with open(f"/proc/{name}/comm", "rb") as stream:
                if stream.read().strip() != b"bwrap":
                    continue
            with open(f"/proc/{name}/cmdline", "rb") as stream:
                arguments = stream.read().split(b"\0")
            state = Path(f"/proc/{name}/stat").read_bytes().rpartition(b")")[2].split()[0]
        except OSError:
            continue
        if state != b"Z" and any(a.startswith(prefix) for a in arguments):
            found.append(int(name))
    return found


def _remove(root: Path) -> None:
    """Remove the tree without following links, also when application code took permissions away."""
    for folder, names, _ in os.walk(root, followlinks=False, onerror=None):
        for name in names:
            path = os.path.join(folder, name)
            if not os.path.islink(path):
                os.chmod(path, 0o700)
    try:
        shutil.rmtree(root)
    except OSError:
        raise Stop("CLEANUP_INCOMPLETE") from None


def interrupted_runs() -> list[str]:
    """List journals that no living process holds. Nothing is changed."""
    found = []
    try:
        names = sorted(os.listdir(state_directory()))
    except OSError:
        return found
    for name in names:
        if not re.fullmatch(r"[0-9a-f]{32}\.json", name):
            continue
        run_id = name.removesuffix(".json")
        try:
            lock = os.open(state_directory() / f"{run_id}.lock", os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            found.append(run_id)
            continue
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            found.append(run_id)
        except OSError:
            pass
        finally:
            os.close(lock)
    return found[:20]
