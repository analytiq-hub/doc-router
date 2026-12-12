#!/usr/bin/env bash
# Local test of the AMI's first boot, HTTPS front end and bootstrap admin, on Docker.
#
#   deploy/ami/test/local-test.sh [--build] [--keep]
#
# Builds the release bundle, then runs firstboot.sh, the compose stack and post-start.sh inside an
# Alpine "host" container (bash, GNU tools and the docker CLI, as on the instance) against a fake
# instance metadata service. Then checks what a buyer sees: HTTPS on 8443 (80 -> 8080), the
# redirect, sign-in as admin with the instance ID, the forced password change, the Secure cookie,
# no published backend port, ADMIN_PASSWORD dropped after first start, secrets stable across
# reboots, and override.env unable to change ENV.
#
# --build  build the backend and frontend images from this checkout first (tag ami-local)
# --keep   leave the stack running (project docrouter-amitest) for manual checks
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
TAG=ami-local
IID=i-0123456789abcdef0
PROJECT=docrouter-amitest
BUILD=0; KEEP=0
for a in "$@"; do case "$a" in --build) BUILD=1 ;; --keep) KEEP=1 ;; *) echo "unknown option $a" >&2; exit 2 ;; esac; done

T=$(mktemp -d "${TMPDIR:-/tmp}/docrouter-ami-test.XXXXXX")
T=$(cd "$T" && pwd -P)                     # the docker daemon resolves bind mounts by real path
APP=$T/opt/docrouter; CONF=$T/etc/docrouter
pass=0; fail=0
ok()  { echo "  PASS  $*"; pass=$((pass + 1)); }
bad() { echo "  FAIL  $*"; fail=$((fail + 1)); }
check() { local name=$1; shift; if "$@" >/dev/null 2>&1; then ok "$name"; else bad "$name"; fi; }

compose_files="-f docker-compose.embedded.yml -f docker-compose.ami.yml -f $T/test-ports.yml"

cleanup() {
  if [ "$KEEP" = 0 ]; then
    host "cd $APP && docker compose $compose_files --env-file .env down -v" >/dev/null 2>&1 || true
    rm -rf "$T"
  else
    echo "Kept: project $PROJECT, files in $T"
  fi
}

# Run a command in the Alpine "host": same paths as on the Mac, docker socket, fake IMDS.
host() {
  docker run --rm -i -v /var/run/docker.sock:/var/run/docker.sock -v "$T:$T" -v "$ROOT/deploy/ami/test:/test:ro" \
    -e DOCROUTER_CONF="$CONF" -e DOCROUTER_APP="$APP" -e DOCROUTER_IMDS=http://127.0.0.1:9999 \
    -e DOCROUTER_TLS_DIR="$CONF/tls" -e COMPOSE_PROJECT_NAME="$PROJECT" \
    -e DOCROUTER_COMPOSE_EXTRA="-f $T/test-ports.yml" \
    docrouter-ami-testhost bash -c "python3 /test/fake-imds.py 9999 $IID '' 127.0.0.1 10.0.0.5 & sleep 0.5; $1"
}

echo "== host image"
docker build -q -t docrouter-ami-testhost - >/dev/null <<'EOF'
FROM alpine:3.20
RUN apk add --no-cache bash coreutils curl openssl python3 docker-cli docker-cli-compose sed grep
EOF

if [ "$BUILD" = 1 ]; then
  echo "== building images ($TAG)"
  (cd "$ROOT/deploy/compose" && IMAGE_TAG=$TAG MONGODB_ROOT_PASSWORD=x MONGODB_APP_PASSWORD=x MONGOT_PASSWORD=x \
    docker compose -f docker-compose.embedded.yml --env-file /dev/null build -q frontend backend)
fi

echo "== bundle"
"$ROOT/deploy/ami/build-bundle.sh" "$TAG" "$T/dist" >/dev/null
mkdir -p "$T/opt" "$CONF"
tar -C "$T/opt" -xzf "$T/dist/docrouter-ami-bundle-$TAG.tar.gz"
# Ports on the Mac (80/443 may be taken); the database on another loopback port.
cat > "$T/test-ports.yml" <<'EOF'
services:
  nginx:
    ports: !override
      - "8080:80"
      - "8443:443"
  mongodb:
    ports: !override
      - "127.0.0.1:27038:27017"
EOF
# The buyer sets a URL with the test port, and tries to change ENV (must be ignored).
printf 'PUBLIC_URL=https://localhost:8443\nENV=hacked\n' > "$CONF/override.env"
trap cleanup EXIT

echo "== first boot + start + post-start"
host "set -e; cd $APP && ./firstboot.sh && docker compose $compose_files --env-file .env pull -q mongodb-secrets mongodb mongot nginx \
      && docker compose $compose_files --env-file .env up -d --pull never --wait \
      && ./post-start.sh" 2>&1 | tail -5

# post-start.sh recreates the backend to drop ADMIN_PASSWORD: wait until the API answers again.
for _ in $(seq 1 60); do
  [ "$(curl -sk -o /dev/null -w '%{http_code}' https://localhost:8443/fastapi/v0/account/auth/capabilities)" = 200 ] && break
  sleep 2
done

echo "== checks"
check "secrets.env written, mode 600" bash -c "[ \"\$(stat -f %Lp '$CONF/secrets.env' 2>/dev/null || stat -c %a '$CONF/secrets.env')\" = 600 ]"
check "ENV=prod (override.env cannot change it)" grep -qx 'ENV=prod' "$APP/.env"
check "PUBLIC_URL from override.env" grep -qx 'PUBLIC_URL=https://localhost:8443' "$APP/.env"
check "AWS_REGION from the instance's region" grep -qx 'AWS_REGION=eu-west-1' "$APP/.env"
check "instance's own address allowed as an origin" grep -qx 'CORS_ORIGINS_EXTRA=https://127.0.0.1' "$APP/.env"
check "MongoDB passwords generated" bash -c "[ \$(grep -cE '^(MONGODB_ROOT_PASSWORD|MONGODB_APP_PASSWORD|MONGOT_PASSWORD)=[0-9a-f]{40}$' '$CONF/secrets.env') = 3 ]"
check "self-signed certificate" test -s "$CONF/tls/cert.pem"
check "HTTP redirects to HTTPS" bash -c "curl -s -o /dev/null -w '%{http_code} %{redirect_url}' http://localhost:8080/ | grep -q '^301 https://'"
check "HTTPS serves the app" bash -c "curl -sk https://localhost:8443/ | grep -qi '<html'"
check "API through nginx" bash -c "[ \$(curl -sk -o /dev/null -w '%{http_code}' https://localhost:8443/fastapi/v0/account/auth/capabilities) = 200 ]"
check "backend port not published" bash -c "! docker port ${PROJECT}-backend-1 2>/dev/null | grep -q ."
JAR=$T/cookies
check "sign in as admin with the instance ID" bash -c "[ \$(curl -sk -c '$JAR' -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -H 'Origin: https://localhost:8443' -H 'X-Requested-With: XMLHttpRequest' -d '{\"email\":\"admin\",\"password\":\"$IID\"}' https://localhost:8443/fastapi/v0/account/auth/login) = 200 ]"
check "session cookie is Secure" bash -c "grep -q '^#HttpOnly_localhost[[:space:]]FALSE[[:space:]]/[[:space:]]TRUE' '$JAR'"
check "password change required" bash -c "curl -sk -b '$JAR' https://localhost:8443/fastapi/v0/account/auth/session | grep -q '\"passwordChangeRequired\":true'"
check "admin-initialized marker" test -f "$CONF/admin-initialized"
check "ADMIN_PASSWORD dropped from .env" bash -c "! grep -q '^ADMIN_PASSWORD=' '$APP/.env'"
check "ADMIN_PASSWORD empty in the backend container" bash -c "docker inspect ${PROJECT}-backend-1 --format '{{range .Config.Env}}{{println .}}{{end}}' | grep -qx 'ADMIN_PASSWORD='"
before=$(sed -n 's/^APP_SECRET=//p' "$CONF/secrets.env")
host "cd $APP && ./firstboot.sh" >/dev/null 2>&1
check "APP_SECRET stable across reboots" bash -c "[ \"\$(sed -n 's/^APP_SECRET=//p' '$CONF/secrets.env')\" = '$before' ]"

echo "== reboot (down, first boot, up, post-start)"
host "set -e; cd $APP && docker compose $compose_files --env-file .env down && ./firstboot.sh \
      && docker compose $compose_files --env-file .env up -d --pull never --wait && ./post-start.sh" >/dev/null 2>&1
for _ in $(seq 1 60); do
  [ "$(curl -sk -o /dev/null -w '%{http_code}' https://localhost:8443/fastapi/v0/account/auth/capabilities)" = 200 ] && break
  sleep 2
done
check "after reboot: admin still signs in (data kept)" bash -c "[ \$(curl -sk -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -H 'Origin: https://localhost:8443' -H 'X-Requested-With: XMLHttpRequest' -d '{\"email\":\"admin\",\"password\":\"$IID\"}' https://localhost:8443/fastapi/v0/account/auth/login) = 200 ]"
check "after reboot: ADMIN_PASSWORD still absent" bash -c "! grep -q '^ADMIN_PASSWORD=' '$APP/.env'"

echo "== $pass passed, $fail failed"
[ "$fail" = 0 ]
