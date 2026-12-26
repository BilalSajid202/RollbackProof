#!/bin/sh
# Run the suite without a container, on a DISPOSABLE Ubuntu or Debian machine such as a CI runner.
# It installs packages, creates /opt/envs and, where AppArmor blocks user namespaces, adds a profile for bubblewrap.
#   sh tools/test_native.sh [pytest arguments]
set -eu
cd "$(dirname "$0")/.."
root=''; [ "$(id -u)" = 0 ] || root=sudo
export DEBIAN_FRONTEND=noninteractive
$root apt-get update -q
$root apt-get install -qy --no-install-recommends bubblewrap git postgresql procps python3 python3-venv
$root mkdir -p /opt/envs && $root chown "$(id -u)" /opt/envs
(python3 -m venv /opt/envs/base && /opt/envs/base/bin/pip install -q "Django==4.2.*" "psycopg[binary]==3.2.*") & base=$!
(python3 -m venv /opt/envs/candidate && /opt/envs/candidate/bin/pip install -q "Django==5.2.*" "psycopg[binary]==3.2.*") & candidate=$!
(python3 -m venv /opt/envs/tests && /opt/envs/tests/bin/pip install -q pytest==9.2.0 pytest-xdist==3.9.0 setuptools==84.2.1 wheel==0.48.0) & tests=$!
wait "$base"; wait "$candidate"; wait "$tests"  # each failure ends the script
if [ "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null || echo 0)" = 1 ]; then
  $root cp docs/apparmor-bwrap /etc/apparmor.d/bwrap
  $root apparmor_parser -r /etc/apparmor.d/bwrap
fi
bwrap --version && python3 --version && ls -d /usr/lib/postgresql/*
exec /opt/envs/tests/bin/python -m pytest -q -n 4 --dist worksteal "$@"
