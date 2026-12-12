#!/usr/bin/env bash
# Runs as root on the Packer build instance (Ubuntu 24.04). Expects the release bundle at
# /tmp/docrouter-bundle.tar.gz and VERSION (the release tag) in the environment.
#
# Never starts DocRouter: the backend would create the admin user with build-time credentials and
# bake it into every buyer's copy. Only installs, pulls images and enables the units.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
: "${VERSION:?}"
BUNDLE=/tmp/docrouter-bundle.tar.gz
APP=/opt/docrouter

echo "== wait for cloud-init (it holds the apt lock on first boot)"
cloud-init status --wait >/dev/null || true

echo "== OS updates"
apt-get update
apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold dist-upgrade
apt-get install -y ca-certificates curl gnupg openssl cloud-guest-utils

echo "== Docker Engine + Compose plugin (Docker's apt repository)"
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
# /etc/os-release also defines VERSION (Ubuntu's), so read it in a subshell.
CODENAME=$(. /etc/os-release && echo "$VERSION_CODENAME")
OS_NAME=$(. /etc/os-release && echo "$PRETTY_NAME")
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $CODENAME stable" \
  > /etc/apt/sources.list.d/docker.list

echo "== MongoDB Database Tools (mongodump / mongorestore for docrouter-backup and -restore)"
curl -fsSL https://www.mongodb.org/static/pgp/server-8.0.asc | gpg --dearmor -o /etc/apt/keyrings/mongodb-server-8.0.gpg
echo "deb [arch=amd64,arm64 signed-by=/etc/apt/keyrings/mongodb-server-8.0.gpg] https://repo.mongodb.org/apt/ubuntu $CODENAME/mongodb-org/8.0 multiverse" \
  > /etc/apt/sources.list.d/mongodb-org-8.0.list

apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin mongodb-database-tools

# The overlay uses !reset / !override: Compose >= 2.24.4.
v=$(docker compose version --short)
[ "$(printf '%s\n' 2.24.4 "$v" | sort -V | head -1)" = 2.24.4 ] || { echo "docker compose $v is older than 2.24.4" >&2; exit 1; }
mongodump --version | head -1

# Bounded container logs; containers keep running while the Docker daemon restarts for updates.
cat > /etc/docker/daemon.json <<'EOF'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "50m", "max-file": "5" },
  "live-restore": true
}
EOF
systemctl enable docker
systemctl restart docker

echo "== DocRouter $VERSION"
[ -s "$BUNDLE" ] || { echo "missing $BUNDLE" >&2; exit 1; }
rm -rf "$APP"
tar -C /opt -xzf "$BUNDLE"
[ "$(cat "$APP/IMAGE_TAG")" = "$VERSION" ] || { echo "bundle is $(cat "$APP/IMAGE_TAG"), expected $VERSION" >&2; exit 1; }
chown -R root:root "$APP"
for s in docrouter-backup docrouter-restore docrouter-upgrade docrouter-disk-grow; do
  ln -sf "$APP/$s" "/usr/local/bin/$s"
done

echo "== pre-pull images (the instance runs them with --pull never)"
cd "$APP"
F=(-f docker-compose.embedded.yml -f docker-compose.ami.yml)
# Placeholder values only so Compose can interpolate the files; nothing is started and no .env is written.
dummy=(env ENV=build APP_SECRET=build PUBLIC_URL=https://build.invalid IMAGE_TAG="$VERSION"
       MONGODB_ROOT_PASSWORD=build MONGODB_APP_PASSWORD=build MONGOT_PASSWORD=build)
images=$("${dummy[@]}" docker compose "${F[@]}" --env-file /dev/null config --images 2>/dev/null | sort -u)
[ -n "$images" ] || { echo "no images in the compose files" >&2; exit 1; }
for img in $images; do
  docker pull -q "$img"
done

# What the AMI contains, by digest (vulnerability reports, support).
{
  echo "# DocRouter Community Edition $VERSION, built $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "# base: $OS_NAME, kernel $(ls /boot/vmlinuz-* | sed 's|.*/vmlinuz-||' | sort -V | tail -1)"
  echo "# docker $(docker version --format '{{.Server.Version}}'), compose $v, $(mongodump --version | head -1)"
  for img in $images; do
    echo "$img $(docker image inspect --format '{{index .RepoDigests 0}}' "$img")"
  done
} > "$APP/IMAGES.lock"
cat "$APP/IMAGES.lock"

echo "== systemd units (enabled, not started)"
install -m 644 docrouter.service docrouter-backup.service docrouter-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable docrouter.service docrouter-backup.timer

# Trap 1: the stack must not have run during the build.
if [ -n "$(docker ps -aq)" ] || [ -n "$(docker volume ls -q)" ]; then
  echo "containers or volumes exist after install: the stack was started" >&2
  exit 1
fi
echo "== install done"
