#!/usr/bin/env bash
# Tests docrouter-disk-grow in a privileged Ubuntu 24.04 container, on a partitioned loop device (ext4,
# then XFS): nothing to grow; enlarge the disk; grown to fill it; run again: nothing to grow.
#
#   deploy/ami/test/disk-grow-test.sh
#
# Needs Docker with privileged containers (loop devices). The EBS case (Modify volume on a real
# instance) is in instance-test.sh.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
exec docker run --rm --privileged -v "$ROOT/deploy/ami/files/docrouter-disk-grow:/usr/local/bin/docrouter-disk-grow:ro" \
  ubuntu:24.04 bash -c '
set -euo pipefail
apt-get update -qq >/dev/null && apt-get install -y -qq cloud-guest-utils e2fsprogs xfsprogs fdisk util-linux >/dev/null 2>&1
pass=0; fail=0
ok() { echo "  PASS  $1"; pass=$((pass+1)); }
bad() { echo "  FAIL  $1"; fail=$((fail+1)); }
export DOCROUTER_DISK_GROW_MOUNT=/mnt/t
mkdir -p /mnt/t

for fs in ext4 xfs; do
  echo "== $fs"
  img=/tmp/disk-$fs.img
  truncate -s 400M "$img"
  echo ",,L" | sfdisk -q "$img"
  loop=$(losetup -fP --show "$img")
  part=${loop}p1
  # Containers do not get partition device nodes from udev: create the node from sysfs.
  if [ ! -b "$part" ]; then
    mm=$(cat "/sys/class/block/$(basename "$part")/dev"); mknod "$part" b "${mm%%:*}" "${mm##*:}"
  fi
  if [ "$fs" = ext4 ]; then mkfs.ext4 -q "$part"; else mkfs.xfs -q "$part"; fi
  mount "$part" /mnt/t
  size() { df -B1M --output=size /mnt/t | tail -1 | tr -d " "; }

  out=$(docrouter-disk-grow 2>&1) && rc=0 || rc=$?
  if [ $rc = 0 ] && grep -q "Nothing to grow" <<<"$out"; then ok "full-size disk: nothing to grow"; else bad "full-size disk: $out"; fi

  before=$(size)
  truncate -s 800M "$img"; losetup -c "$loop"
  out=$(docrouter-disk-grow 2>&1) && rc=0 || rc=$?
  after=$(size)
  if [ $rc = 0 ] && [ "$after" -gt $((before + 300)) ] && grep -q "Grown:" <<<"$out"; then
    ok "enlarged disk: grown ${before}M -> ${after}M"
  else
    bad "enlarged disk (rc $rc, ${before}M -> ${after}M): $out"
  fi

  out=$(docrouter-disk-grow 2>&1) && rc=0 || rc=$?
  if [ $rc = 0 ] && grep -q "already fills the disk" <<<"$out" && grep -q "Nothing to grow" <<<"$out"; then
    ok "second run: nothing to grow"
  else
    bad "second run: $out"
  fi

  umount /mnt/t; losetup -d "$loop"; rm -f "$img"
done

echo "== not a partition (container overlay root)"
out=$(DOCROUTER_DISK_GROW_MOUNT=/ docrouter-disk-grow 2>&1) && rc=0 || rc=$?
if [ $rc != 0 ] && grep -q "nothing to grow" <<<"$out"; then ok "refuses: $out"; else bad "overlay root: $out"; fi

echo "== $pass passed, $fail failed"
[ "$fail" = 0 ]
'
