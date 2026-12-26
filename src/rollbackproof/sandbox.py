"""The isolation boundary (DP-03, DPQ-07).

bubblewrap builds an empty file system with fresh namespaces. The harness then
compares what it sees with the host and refuses to load anything otherwise, so
a runner that ignores its arguments is noticed.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import threading
import uuid
from importlib import resources
from pathlib import Path

from .model import Stop
from .process import Completed, run, start
from .strictjson import JsonProblem, loads

NAMESPACES = ("net", "pid", "mnt", "ipc", "uts", "user")
_ETC = {
    "/etc/passwd": b"rollbackproof:x:1000:1000::/tmp:/bin/false\n",
    "/etc/group": b"rollbackproof:x:1000:\n",
    "/etc/hosts": b"127.0.0.1 localhost\n::1 localhost\n",
    "/etc/nsswitch.conf": b"passwd: files\ngroup: files\nhosts: files\n",
}
_MAX_RESULT = 8 * 1024 * 1024
Bind = tuple[str, str, str]  # option, source, destination


class Sandbox:
    def __init__(self, runner: str, hidden: tuple[str, ...]) -> None:
        self.runner, self.hidden = runner, hidden
        try:
            info = os.stat(runner)
        except OSError:
            raise Stop("RUNNER_UNAVAILABLE") from None
        if not stat.S_ISREG(info.st_mode) or not os.access(runner, os.X_OK):
            raise Stop("RUNNER_UNAVAILABLE")
        if info.st_mode & stat.S_IWOTH or any(Path(os.path.realpath(runner)).is_relative_to(h) for h in hidden):
            raise Stop("ISOLATION_UNVERIFIED", "the runner is not a trusted executable")
        self.cancel = threading.Event()  # set once to end every running child
        self.host = {name: os.readlink(f"/proc/self/ns/{name}") for name in NAMESPACES}
        self.harness = resources.files("rollbackproof").joinpath("harness.py").read_bytes()

    def _arguments(self, roots: tuple[str, ...], binds: list[Bind], data: dict[str, bytes]) -> tuple[list[str], list[int]]:
        argv = [self.runner, "--unshare-user", "--unshare-pid", "--unshare-net", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try",
                "--uid", "1000", "--gid", "1000", "--hostname", "rollbackproof", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
                "--clearenv", "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp", "--setenv", "LANG", "C.UTF-8",
                "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--ro-bind", "/usr", "/usr"]
        for name in ("/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32"):
            if os.path.islink(name):
                argv += ["--symlink", os.readlink(name), name]
            elif os.path.isdir(name):
                argv += ["--ro-bind", name, name]
        for name in ("/etc/ld.so.cache", "/etc/alternatives"):
            argv += ["--ro-bind-try", name, name]
        for root in roots:
            if not Path(root).is_relative_to("/usr"):
                argv += ["--ro-bind", root, root]
        for option, source, target in binds:
            argv += [option, source, target]
        descriptors = []
        try:
            for target, content in {**_ETC, **data}.items():
                descriptor = os.memfd_create("rollbackproof")
                descriptors.append(descriptor)
                os.write(descriptor, content)
                os.lseek(descriptor, 0, os.SEEK_SET)
                argv += ["--ro-bind-data", str(descriptor), target]
        except BaseException:
            _close(descriptors)
            raise
        return [*argv, "--remount-ro", "/", "--chdir", "/", "--"], descriptors

    def run(self, command: list[str], *, roots: tuple[str, ...] = (), binds: list[Bind] | None = None, data: dict[str, bytes] | None = None,
            stdin: bytes = b"", timeout: float = 60) -> Completed:
        argv, descriptors = self._arguments(roots, binds or [], data or {})
        try:
            return run([*argv, *command], env={}, stdin=stdin, timeout=timeout, max_output=_MAX_RESULT, pass_fds=descriptors,
                       cancel=self.cancel)
        except OSError:
            raise Stop("RUNNER_UNAVAILABLE") from None
        finally:
            _close(descriptors)

    def background(self, command: list[str], *, roots: tuple[str, ...], binds: list[Bind]) -> subprocess.Popen:
        argv, descriptors = self._arguments(roots, binds, {})
        try:
            return start([*argv, *command], {}, "/", stdout=subprocess.DEVNULL, pass_fds=descriptors)
        except OSError:
            raise Stop("RUNNER_UNAVAILABLE") from None
        finally:
            _close(descriptors)

    def step(self, interpreter: str, roots: tuple[str, ...], config: dict, *, binds: list[Bind] | None = None, timeout: float = 60) -> dict:
        """Run the harness once and return its report. Anything but one matching object is an invalid result."""
        nonce, task = uuid.uuid4().hex, uuid.uuid4().hex
        visible = [*roots, *(target for _, _, target in binds or [])]
        payload = json.dumps({**config, "run": nonce, "task": task, "host": self.host, "hidden": list(self.hidden),
                              "visible": visible}).encode()
        done = self.run([interpreter, "-I", "-S", "-B", "/rollbackproof/harness.py"], roots=roots, binds=binds, stdin=payload,
                        timeout=timeout, data={"/rollbackproof/harness.py": self.harness})
        if done.timed_out:
            return {"status": "timeout", "phase": "", "reason": "TIMEOUT"}
        return parse_report(done, nonce, task)

    def verify(self, interpreter: str, roots: tuple[str, ...]) -> None:
        report = self.step(interpreter, roots, {"step": "boundary"}, timeout=20)
        if report["status"] != "passed":
            raise Stop("ISOLATION_UNVERIFIED")


def parse_report(done: Completed, nonce: str, task: str) -> dict:
    invalid = {"status": "invalid", "phase": "", "reason": "RESULT_INVALID"}
    if done.overflow or not done.stdout.endswith(b"\n") or done.stdout.count(b"\n") != 1:
        return invalid
    try:
        value = loads(done.stdout)
    except JsonProblem:
        return invalid
    if not isinstance(value, dict) or value.get("run") != nonce or value.get("task") != task \
            or any(not isinstance(value.get(k), str) for k in ("status", "phase", "reason")) \
            or (value["status"] == "passed") != (done.code == 0):
        return invalid
    if value["status"] == "boundary":
        raise Stop("ISOLATION_UNVERIFIED")
    return value


def _close(descriptors: list[int]) -> None:
    for descriptor in descriptors:
        os.close(descriptor)
