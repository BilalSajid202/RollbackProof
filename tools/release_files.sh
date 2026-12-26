#!/bin/sh
# Build what a release publishes and refuse a tag that does not match: sh tools/release_files.sh TAG PRERELEASE OUTPUT
# OUTPUT/wheel goes to the package index, OUTPUT/bundle to the release page. The wheel is the same file in both.
set -eu
tag=$1; prerelease=$2; output=$3
cd "$(dirname "$0")/.."
version=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/rollbackproof/__init__.py)
[ "$tag" = "v$version" ] || { echo "The tag is $tag, but the package is version $version." >&2; exit 1; }
case $version in *[a-z]*) expected=true;; *) expected=false;; esac
[ "$prerelease" = "$expected" ] || { echo "Version $version needs a release with pre-release set to $expected." >&2; exit 1; }
[ ! -e "$output" ] || { echo "$output already exists." >&2; exit 1; }
mkdir -p "$output/wheel" "$output/bundle"
work=$(mktemp -d)
python tools/build_bundle.py "$work"
name=rollbackproof-$version-offline
grep -q '"modified": false' "$work/$name/release/inventory.json" || { echo "The checkout has local changes." >&2; exit 1; }
cp "$work/$name"/wheelhouse/*.whl "$output/wheel/"
tar -C "$work" --sort=name --owner=0 --group=0 --numeric-owner -czf "$output/bundle/$name.tar.gz" "$name"
cd "$output/bundle" && sha256sum "$name.tar.gz" >"$name.tar.gz.sha256"
