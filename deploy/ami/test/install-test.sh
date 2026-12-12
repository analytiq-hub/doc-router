#!/usr/bin/env bash
# Runs install.sh and cleanup.sh (the Packer provisioners) in a privileged Ubuntu 24.04 container
# with systemd and its own Docker daemon, then checks the result. Catches script errors before an
# AWS build. Needs published images for <version> (default v47.0.2); pulls a few GB.
#
#   deploy/ami/test/install-test.sh [version] [--keep]
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
VERSION=v47.0.2; KEEP=0
for a in "$@"; do case "$a" in --keep) KEEP=1 ;; v*) VERSION=$a ;; *) echo "unknown option $a" >&2; exit 2 ;; esac; done
NAME=docrouter-ami-installtest
T=$(mktemp -d "${TMPDIR:-/tmp}/docrouter-ami-install.XXXXXX")

cleanup() {
  if [ "$KEEP" = 0 ]; then docker rm -f "$NAME" >/dev/null 2>&1 || true; docker volume rm "$NAME-docker" "$NAME-containerd" >/dev/null 2>&1 || true; fi
  rm -rf "$T"
}
trap cleanup EXIT

echo "== image (Ubuntu 24.04 + systemd + cloud-init)"
docker build -q -t "$NAME" - >/dev/null <<'EOF'
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y systemd systemd-sysv cloud-init curl ca-certificates openssh-server sudo \
 && (id ubuntu || useradd -m -s /bin/bash ubuntu) && mkdir -p /home/ubuntu/.ssh && echo "ssh-ed25519 AAAA test" > /home/ubuntu/.ssh/authorized_keys \
 && rm -f /etc/machine-id && systemd-machine-id-setup
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
EOF

"$ROOT/deploy/ami/build-bundle.sh" "$VERSION" "$T" >/dev/null
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" --privileged --cgroupns=host -v /sys/fs/cgroup:/sys/fs/cgroup:rw \
  -v "$NAME-docker:/var/lib/docker" -v "$NAME-containerd:/var/lib/containerd" --tmpfs /run --tmpfs /run/lock "$NAME" >/dev/null
for _ in $(seq 1 30); do docker exec "$NAME" systemctl is-system-running 2>/dev/null | grep -qE 'running|degraded' && break; sleep 1; done

docker cp "$T/docrouter-ami-bundle-$VERSION.tar.gz" "$NAME:/tmp/docrouter-bundle.tar.gz"
docker cp "$ROOT/deploy/ami/install.sh" "$NAME:/tmp/install.sh"
docker cp "$ROOT/deploy/ami/cleanup.sh" "$NAME:/tmp/cleanup.sh"

echo "== install.sh"
docker exec -e VERSION="$VERSION" "$NAME" bash /tmp/install.sh > "$T/install.log" 2>&1 || { tail -40 "$T/install.log"; exit 1; }
grep -A20 '^# DocRouter' "$T/install.log" | sed -n '1,12p'
echo "== cleanup.sh"
docker exec "$NAME" bash /tmp/cleanup.sh > "$T/cleanup.log" 2>&1 || { tail -40 "$T/cleanup.log"; exit 1; }

pass=0; fail=0
check() { local n=$1; shift; if docker exec "$NAME" bash -c "$*" >/dev/null 2>&1; then echo "  PASS  $n"; pass=$((pass+1)); else echo "  FAIL  $n"; fail=$((fail+1)); fi; }
echo "== checks"
check "docrouter.service enabled, not started" "systemctl is-enabled docrouter.service && ! systemctl is-active docrouter.service"
check "backup timer enabled" "systemctl is-enabled docrouter-backup.timer"
check "no /etc/docrouter" "[ ! -e /etc/docrouter ]"
check "no .env" "[ ! -e /opt/docrouter/.env ]"
check "IMAGE_TAG is $VERSION" "[ \"\$(cat /opt/docrouter/IMAGE_TAG)\" = $VERSION ]"
check "images pre-pulled (6)" "[ \$(grep -c '@sha256:' /opt/docrouter/IMAGES.lock) = 6 ]"
check "no containers, no volumes" "[ -z \"\$(docker ps -aq)\" ] && [ -z \"\$(docker volume ls -q)\" ]"
check "compose >= 2.24.4" "v=\$(docker compose version --short); [ \"\$(printf '%s\n' 2.24.4 \$v | sort -V | head -1)\" = 2.24.4 ]"
check "mongodump installed" "mongodump --version"
check "commands on PATH" "command -v docrouter-backup && command -v docrouter-restore && command -v docrouter-upgrade && command -v docrouter-disk-grow"
check "growpart installed" "command -v growpart"
check "disk-grow refuses a root that is not a partition" "docrouter-disk-grow 2>&1 | grep -q 'nothing to grow'"
check "docker log rotation" "grep -q max-size /etc/docker/daemon.json"
check "no authorized_keys" "! ls /home/*/.ssh/authorized_keys /root/.ssh/authorized_keys"
check "machine-id empty" "[ ! -s /etc/machine-id ]"
check "bundle removed" "[ ! -e /tmp/docrouter-bundle.tar.gz ]"
echo "== $pass passed, $fail failed"
[ "$fail" = 0 ]
