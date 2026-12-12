#!/usr/bin/env bash
# Usage: deploy/ami/build-bundle.sh <version> [out-dir]
#
# Builds docrouter-ami-bundle-<version>.tar.gz (+ .sha256): the exact contents of /opt/docrouter on
# an AMI instance. The Packer build installs it, docrouter-upgrade downloads it from the GitHub
# release, so both install identical files.
set -euo pipefail
VERSION=${1:?usage: build-bundle.sh <version> [out-dir]}
OUT=${2:-dist}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
B="$STAGE/docrouter"
mkdir -p "$B/mongodb"
cp "$ROOT"/deploy/ami/files/* "$B/"
cp "$ROOT/deploy/compose/docker-compose.embedded.yml" "$B/"
cp "$ROOT"/deploy/compose/mongodb/{mongod.conf,mongot.yml,secrets.sh,mongodb-init.js} "$B/mongodb/"
echo "$VERSION" > "$B/IMAGE_TAG"
chmod 755 "$B"/*.sh "$B"/docrouter-backup "$B"/docrouter-restore "$B"/docrouter-upgrade "$B"/docrouter-disk-grow "$B/mongodb/secrets.sh"

mkdir -p "$OUT"
TARBALL="$OUT/docrouter-ami-bundle-$VERSION.tar.gz"
# No macOS extended attributes / AppleDouble files (GNU tar on the instance warns about them).
if tar --version 2>/dev/null | grep -q bsdtar; then
  COPYFILE_DISABLE=1 tar --no-xattrs --no-mac-metadata --uid 0 --gid 0 -C "$STAGE" -czf "$TARBALL" docrouter
else
  tar --owner=0 --group=0 --no-xattrs -C "$STAGE" -czf "$TARBALL" docrouter
fi
(cd "$OUT" && shasum -a 256 "$(basename "$TARBALL")" > "$(basename "$TARBALL").sha256")
echo "$TARBALL"
