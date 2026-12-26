"""Hardened access to the local Git object store (DP-01, DPQ-01).

Only plumbing that reads objects and lists paths is used. Filters, text
conversion, hooks and remote helpers are disabled, because repository
configuration could make them run project code.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path

from .config import is_remote_path
from .model import Stop
from .process import Completed, find_executable, run

_KEEP = ("PATH", "HOME", "XDG_CONFIG_HOME", "TMPDIR")
_FIXED = {
    "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1",
    "GIT_ALLOW_PROTOCOL": "none",  # overrides every protocol.*.allow setting
    "GIT_GRAFT_FILE": os.devnull,
}
_OPTIONS = ("--no-pager", "--literal-pathspecs", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
            "-c", f"core.hooksPath={os.devnull}", "-c", "core.sshCommand=", "-c", "credential.helper=")
_OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
MAX_FILES = 200_000
MAX_BYTES = 2 * 1024 * 1024 * 1024


class Git:
    def __init__(self, directory: Path) -> None:
        if is_remote_path(str(directory)):
            raise Stop("REPOSITORY_UNAVAILABLE", "the work tree is on a remote path")
        enclosing = next((p for p in (directory, *directory.parents) if os.path.lexists(p / ".git")), None)
        if enclosing is None:
            raise Stop("REPOSITORY_UNAVAILABLE", "the current directory is not inside a work tree")
        found = find_executable("git")
        if found is None or Path(os.path.realpath(found)).is_relative_to(os.path.realpath(enclosing)):
            raise Stop("GIT_UNAVAILABLE")
        self.executable = found
        self.root = directory
        self._filters: list[str] = []
        self._trees: dict[str, dict[str, tuple[str, str, int]]] = {}
        listed = self.call("rev-parse", "--show-toplevel")
        if not listed.ok or not listed.stdout.strip():
            raise Stop("REPOSITORY_UNAVAILABLE", "Git does not accept the work tree")
        top = Path(os.fsdecode(listed.stdout.rstrip(b"\n")))
        # core.worktree in the repository configuration could point elsewhere.
        if os.path.realpath(top) != os.path.realpath(enclosing):
            raise Stop("REPOSITORY_UNAVAILABLE", "the repository redirects its work tree")
        self.root = top
        self._disable_filters()

    def call(self, *args: str, stdin: bytes = b"", sink=None, max_output: int = 256 * 1024 * 1024, timeout: float = 120) -> Completed:
        env = {**{key: os.environ[key] for key in _KEEP if key in os.environ}, **_FIXED}
        try:
            return run([self.executable, *_OPTIONS, *self._filters, *args], env=env, cwd=str(self.root), stdin=stdin,
                       timeout=timeout, max_output=max_output, sink=sink)
        except OSError:
            raise Stop("GIT_UNAVAILABLE") from None

    def output(self, *args: str, **options) -> bytes:
        done = self.call(*args, **options)
        if not done.ok:
            raise Stop("OBJECT_MISSING", "Git could not read the repository")
        return done.stdout

    def _disable_filters(self) -> None:
        """Comparing a modified file would otherwise run its configured clean filter."""
        listed = self.call("config", "-z", "--name-only", "--get-regexp", r"^filter\.")
        drivers = {key.rpartition(".")[0] for key in listed.stdout.decode("utf-8", "surrogateescape").split("\0") if key}
        for driver in sorted(drivers):
            if "=" in driver:
                raise Stop("REPOSITORY_UNAVAILABLE", "a filter driver name is not supported")
            for setting in ("clean=", "smudge=", "process=", "required=false"):
                self._filters += ["-c", f"{driver}.{setting}"]

    def _commit(self, expression: str) -> str | None:
        done = self.call("rev-parse", "--verify", "--quiet", "--end-of-options", expression + "^{commit}")
        value = done.stdout.decode("ascii", "replace").strip()
        return value if done.ok and _OID.fullmatch(value) else None

    def resolve(self, reference: str) -> str:
        """Resolve a commit, refusing names that mean different commits as tag and branch."""
        name = re.split(r"[~^]", reference, maxsplit=1)[0]
        suffix = reference[len(name):]
        if name == "HEAD" or _OID.fullmatch(name) or name.startswith("refs/"):
            names = [name]
        else:
            wanted = [f"refs/{kind}/{name}" for kind in ("heads", "tags", "remotes")]
            listed = self.output("for-each-ref", "--format=%(refname)", *wanted).decode("utf-8", "surrogateescape")
            names = [line for line in listed.splitlines() if line in wanted]
            if not names and re.fullmatch(r"[0-9a-f]{7,64}", name):
                names = [name]
        commits = {self._commit(item + suffix) for item in names}
        if len(commits) != 1 or None in commits:
            raise Stop("REFERENCE_UNAVAILABLE")
        return commits.pop()

    def names_checkout(self, reference: str, commit: str) -> bool:
        """Tell whether the reference stands for the checked-out state, whose local changes would be missed."""
        name = re.split(r"[~^]", reference, maxsplit=1)[0]
        branch = self.call("symbolic-ref", "--quiet", "HEAD").stdout.decode("utf-8", "surrogateescape").strip()
        return commit == self._commit("HEAD") and name in ("HEAD", branch, branch.removeprefix("refs/heads/"), branch.removeprefix("refs/"))

    def is_dirty(self) -> bool:
        staged = self.call("diff-index", "--cached", "--quiet", "--no-ext-diff", "HEAD", "--")
        if staged.timed_out or staged.code not in (0, 1):
            raise Stop("OBJECT_MISSING", "Git could not compare the index")
        if staged.code or self.output("ls-files", "-z", "--modified", "--deleted", "--others", "--exclude-standard"):
            return True
        # Flags that hide a changed file from Git: assume-unchanged (lower case) and skip-worktree (S).
        for record in self.output("ls-files", "-z", "-v", "--full-name").split(b"\0"):
            hidden = record[:1].islower() or record[:1] == b"S"
            if hidden and os.path.lexists(os.path.join(os.fsencode(self.root), record[2:])):
                return True
        return False

    def tree(self, commit: str) -> dict[str, tuple[str, str, int]]:
        """Map path to (mode, object ID, size). A blob that is not local makes this fail."""
        if commit in self._trees:
            return self._trees[commit]
        done = self.call("ls-tree", "-r", "-z", "-l", "--full-tree", commit)
        if not done.ok:
            raise Stop("OBJECT_MISSING")
        entries, total = {}, 0
        for record in done.stdout.split(b"\0"):
            if not record:
                continue
            meta, _, raw = record.partition(b"\t")
            mode, kind, oid, size = meta.decode("ascii").split()
            path = os.fsdecode(raw)
            if kind != "blob":
                raise Stop("SOURCE_UNSUPPORTED", "a release contains a submodule")
            if not size.isdigit():
                raise Stop("OBJECT_MISSING")
            if any(part in ("", ".", "..") or part.lower() == ".git" for part in path.split("/")):
                raise Stop("SOURCE_UNSUPPORTED", "a release contains an unsafe path")
            entries[path] = (mode, oid, int(size))
            total += int(size)
        if len(entries) > MAX_FILES or total > MAX_BYTES:
            raise Stop("SOURCE_UNSUPPORTED", "a release is too large")
        links = [path for path, entry in entries.items() if entry[0] == "120000"]
        for path, target in zip(links, self.blobs([entries[p][1] for p in links])):
            text = os.fsdecode(target)
            inside = os.path.normpath(os.path.join(os.path.dirname(path), text))
            if text.startswith("/") or inside == ".." or inside.startswith("../") or "\0" in text:
                raise Stop("SOURCE_UNSUPPORTED", "a release contains a link that leaves the tree")
        self._trees[commit] = entries
        return entries

    def blobs(self, oids: list[str]) -> list[bytes]:
        result: list[bytes] = []
        self._stream(oids, result.append)
        return result

    def _stream(self, oids: list[str], emit) -> None:
        """Read blobs in order without holding more than one of them."""
        if not oids:
            return
        buffer, pending, received = bytearray(), -1, 0

        def feed(chunk: bytes) -> None:
            nonlocal pending, received
            buffer.extend(chunk)
            while True:
                if pending < 0:
                    end = buffer.find(b"\n")
                    if end < 0:
                        return
                    header = bytes(buffer[:end]).split(b" ")
                    if len(header) != 3 or header[1] != b"blob":
                        raise Stop("OBJECT_MISSING")
                    pending = int(header[2])
                    del buffer[: end + 1]
                if len(buffer) < pending + 1:
                    return
                emit(bytes(buffer[:pending]))
                del buffer[: pending + 1]
                pending, received = -1, received + 1

        done = self.call("cat-file", "--batch", stdin="".join(f"{oid}\n" for oid in oids).encode(), sink=feed,
                         max_output=MAX_BYTES + 256 * MAX_FILES, timeout=600)
        if not done.ok or received != len(oids):
            raise Stop("OBJECT_MISSING")

    def read(self, commit: str, path: str) -> bytes | None:
        entry = self.tree(commit).get(path)
        return None if entry is None or entry[0] == "120000" else self.blobs([entry[1]])[0]

    def materialize(self, commit: str, target: Path) -> None:
        """Write the exact committed bytes to a new directory. The checkout is never touched."""
        entries = sorted(self.tree(commit).items(), key=lambda item: item[1][0] == "120000")  # links last
        remaining = iter(entries)

        def write(data: bytes) -> None:
            path, (mode, _, _) = next(remaining)
            place = target / path
            place.parent.mkdir(parents=True, exist_ok=True)
            if mode == "120000":
                os.symlink(data, os.fsencode(place))
                return
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(place, flags, stat.S_IRWXU if mode == "100755" else 0o600), "wb") as stream:
                stream.write(data)

        target.mkdir()
        self._stream([entry[1] for _, entry in entries], write)
