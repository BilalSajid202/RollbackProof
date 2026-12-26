#!/bin/sh
# Run pilot pairs side by side, offline: sh tools/pilot/run.sh "v4.0 v4.1 sqlite" "v4.0 v4.1 postgres" ...
root=$(cd "$(dirname "$0")/../.." && pwd)
case $(uname -s) in MINGW*|MSYS*) root=$(cygpath -m "$root"); export MSYS_NO_PATHCONV=1;; esac
logs=$(mktemp -d); number=0
for pair in "$@"; do
  number=$((number + 1))
  # --privileged only lets bubblewrap create namespaces inside this disposable container.
  docker run --rm --privileged --network none -v "$root:/mnt:ro" --tmpfs /src:exec,mode=1777 --tmpfs /tmp:exec,mode=1777 rollbackproof-pilot \
    sh -c 'cp -r /mnt/src /mnt/tools /src/ && python tools/pilot/run.py "$@"' sh $pair >"$logs/$number" 2>&1 &
done
wait
number=0
for pair in "$@"; do number=$((number + 1)); cat "$logs/$number"; done
rm -r "$logs"
