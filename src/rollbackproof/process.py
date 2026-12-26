"""Bounded child processes. Every child has a deadline, an output cap and an owner."""

from __future__ import annotations

import os
import selectors
import signal
import subprocess
import threading
import time
from dataclasses import dataclass


class Cancelled(Exception):
    """Another thread ended the run."""


@dataclass
class Completed:
    code: int
    stdout: bytes
    timed_out: bool = False
    overflow: bool = False

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out and not self.overflow


def find_executable(name: str) -> str | None:
    """Search absolute PATH entries only, never the working directory."""
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry and os.path.isabs(entry):
            path = os.path.join(entry, name)
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
    return None


def start(argv: list[str], env: dict[str, str], cwd: str, stdout=subprocess.PIPE, pass_fds=()) -> subprocess.Popen:
    # Raw output may quote application data, so stderr is never kept.
    return subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.PIPE, stdout=stdout, stderr=subprocess.DEVNULL,
                            start_new_session=True, pass_fds=pass_fds)


def stop(child: subprocess.Popen) -> None:
    """End the owned process group. The sandbox takes its whole process namespace with it."""
    if child.poll() is None:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            child.kill()
    child.wait()
    for stream in (child.stdin, child.stdout):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


def run(argv: list[str], *, env: dict[str, str], cwd: str = "/", stdin: bytes = b"", timeout: float = 60.0,
        max_output: int = 64 * 1024 * 1024, sink=None, pass_fds=(), cancel: threading.Event | None = None) -> Completed:
    """Run one child and wait for it on the starting thread, whose end would trigger the parent-death signal of the sandbox.

    ``sink`` receives output chunks instead of memory, for large Git objects.
    """
    deadline = time.monotonic() + timeout
    child = start(argv, env, cwd, pass_fds=pass_fds)
    chunks: list[bytes] = []
    size, sent, timed_out, overflow = 0, 0, False, False
    view = memoryview(stdin)
    try:
        with selectors.DefaultSelector() as selector:
            os.set_blocking(child.stdin.fileno(), False)
            selector.register(child.stdout, selectors.EVENT_READ)
            if stdin:
                selector.register(child.stdin, selectors.EVENT_WRITE)
            else:
                child.stdin.close()
            reading = True
            while reading:
                left = deadline - time.monotonic()
                if left <= 0:
                    timed_out = True
                    break
                if cancel is not None and cancel.is_set():
                    raise Cancelled
                for key, _ in selector.select(left if cancel is None else min(left, 0.2)):
                    if key.fileobj is child.stdin:
                        try:
                            sent += os.write(child.stdin.fileno(), view[sent:sent + 65536])
                        except BlockingIOError:
                            continue
                        except OSError:
                            sent = len(view)
                        if sent >= len(view):
                            selector.unregister(child.stdin)
                            child.stdin.close()
                        continue
                    chunk = os.read(child.stdout.fileno(), 1 << 20)
                    if not chunk:
                        reading = False
                        break
                    size += len(chunk)
                    if size > max_output:
                        overflow, reading = True, False
                        break
                    if sink is None:
                        chunks.append(chunk)
                    else:
                        sink(chunk)
        if not timed_out and not overflow:
            try:
                child.wait(max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                timed_out = True
    finally:
        stop(child)
    return Completed(child.returncode, b"".join(chunks), timed_out, overflow)
