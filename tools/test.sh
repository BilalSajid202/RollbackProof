#!/bin/sh
# Lint and run the suite in the development images, offline.
#   sh tools/test.sh ["3.11 3.12 3.13 3.14"] [pytest arguments]
# Versions run side by side, and each one spreads its tests over WORKERS processes.
set -u
root=$(cd "$(dirname "$0")/.." && pwd)
case $(uname -s) in MINGW*|MSYS*) root=$(cygpath -m "$root"); export MSYS_NO_PATHCONV=1;; esac
versions=${1:-3.12}; [ $# -gt 0 ] && shift
count=$(echo "$versions" | wc -w)
workers=${WORKERS:-$(( 8 / count > 1 ? 8 / count : 2 ))}
logs=$(mktemp -d)
for version in $versions; do
  # --privileged only lets bubblewrap create namespaces inside this disposable container.
  # The source is copied because a mounted directory can be slow.
  docker run --rm --privileged --network none -v "$root:/mnt:ro" --tmpfs /src:exec,mode=1777 --tmpfs /tmp:exec,mode=1777 "rollbackproof-dev:$version" sh -c '
    cp -r /mnt/src /mnt/tests /mnt/tools /mnt/examples /mnt/docs /mnt/pyproject.toml /mnt/README.md /mnt/LICENSE /mnt/RollbackProof-SRS.md /src/ && cd /src || exit 1
    [ ! -d /mnt/integrations ] || cp -r /mnt/integrations /src/
    python -m compileall -q src  # every test starts new processes
    ruff check --no-cache -q src tests tools & lint=$!
    workers=$1; shift
    python -m pytest -q -n "$workers" --dist worksteal "$@"; tests=$?
    wait $lint && exit $tests' sh "$workers" "$@" >"$logs/$version" 2>&1 &
  eval "pid_$(echo "$version" | tr . _)=$!"
done
status=0
for version in $versions; do
  eval "wait \$pid_$(echo "$version" | tr . _)" || status=1
  echo "== Python $version"; tail -${LINES_SHOWN:-40} "$logs/$version"
done
rm -r "$logs"
exit $status
