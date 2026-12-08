#!/usr/bin/env bash
# DocRouter AMI: prepare the instance before the containers start (systemd ExecStartPre, every boot).
#
# - Once per instance: /etc/docrouter/secrets.env (ENV, APP_SECRET, admin bootstrap password = EC2
#   instance ID, MongoDB passwords) and a self-signed TLS certificate.
# - Every boot: rebuild /opt/docrouter/.env from secrets.env, the image tag, the public address
#   (NEXTAUTH_URL, unless the buyer set it) and the buyer's /etc/docrouter/override.env.
#
# Idempotent. Fails (and so fails the unit) instead of writing bad state when instance metadata is
# unavailable. Paths and the metadata endpoint can be overridden for local testing
# (deploy/ami/test/local-test.sh); never set these on an instance.
set -euo pipefail

CONF=${DOCROUTER_CONF:-/etc/docrouter}
APP=${DOCROUTER_APP:-/opt/docrouter}
IMDS=${DOCROUTER_IMDS:-http://169.254.169.254}
SECRETS=$CONF/secrets.env           # once per instance; never rewritten (only missing keys added)
OVERRIDE=$CONF/override.env         # optional, buyer-owned; never touched
ADMIN_DONE=$CONF/admin-initialized  # written by post-start.sh
TLS=$CONF/tls
ENV_FILE=$APP/.env                  # rebuilt every boot

# Keys the buyer may not override: changing ENV or APP_SECRET loses the database or the stored
# (encrypted) LLM / SMTP keys; the MongoDB passwords belong to the existing database users.
PROTECTED='ENV|APP_SECRET|ADMIN_EMAIL|ADMIN_PASSWORD|IMAGE_TAG|COMPOSE_PROJECT_NAME|MONGODB_ROOT_PASSWORD|MONGODB_APP_PASSWORD|MONGOT_PASSWORD'

imds_token() {
  local t
  for _ in $(seq 1 30); do
    if t=$(curl -sf -m 2 -X PUT "$IMDS/latest/api/token" \
             -H 'X-aws-ec2-metadata-token-ttl-seconds: 300') && [ -n "$t" ]; then
      echo "$t"; return 0
    fi
    sleep 2
  done
  echo "firstboot: instance metadata unavailable" >&2
  return 1
}
TOKEN=$(imds_token)
md() { curl -sf -m 2 -H "X-aws-ec2-metadata-token: $TOKEN" "$IMDS/latest/meta-data/$1"; }

# Alphanumeric, so the passwords can go into MONGODB_URI without URL-encoding.
password() { openssl rand -hex 20; }

install -d -m 700 "$CONF"
umask 077

# 1. Per-instance secrets: validated, written once, atomically (tmp + mv).
if [ ! -s "$SECRETS" ]; then
  IID=$(md instance-id)             # plain assignment: a failure aborts under set -e
  [[ "$IID" =~ ^i-[0-9a-f]{8,17}$ ]] || { echo "firstboot: bad instance id '$IID'" >&2; exit 1; }
  APP_SECRET=$(openssl rand -base64 32)
  [ -n "$APP_SECRET" ]
  tmp=$(mktemp "$CONF/.secrets.XXXXXX")
  {
    echo "ENV=prod"
    echo "APP_SECRET=$APP_SECRET"
    echo "ADMIN_EMAIL=admin"
    echo "ADMIN_PASSWORD=$IID"
  } > "$tmp"
  sync "$tmp"
  mv "$tmp" "$SECRETS"
  echo "DocRouter: sign in as 'admin' with the EC2 instance ID as password" > /dev/console 2>/dev/null || true
fi

# Database passwords: added when missing (new instance, or secrets.env from an older version).
for key in MONGODB_ROOT_PASSWORD MONGODB_APP_PASSWORD MONGOT_PASSWORD; do
  if ! grep -q "^$key=." "$SECRETS"; then
    tmp=$(mktemp "$CONF/.secrets.XXXXXX")
    cat "$SECRETS" > "$tmp"
    echo "$key=$(password)" >> "$tmp"
    sync "$tmp"
    mv "$tmp" "$SECRETS"
  fi
done

# 2. Public address, with fallbacks (VPCs without DNS hostnames have no public-hostname).
HOST=$(md public-hostname 2>/dev/null || true)
[ -n "$HOST" ] || HOST=$(md public-ipv4 2>/dev/null || true)
[ -n "$HOST" ] || HOST=$(md local-ipv4)

# 3. Self-signed TLS certificate, once (the buyer may replace the files).
if [ ! -s "$TLS/cert.pem" ] || [ ! -s "$TLS/key.pem" ]; then
  install -d -m 700 "$TLS"
  if [[ "$HOST" =~ ^[0-9.]+$ ]]; then SAN="IP:$HOST"; else SAN="DNS:$HOST"; fi
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=$HOST" \
    -addext "subjectAltName=$SAN" -keyout "$TLS/key.pem.tmp" -out "$TLS/cert.pem.tmp" 2>/dev/null
  mv "$TLS/key.pem.tmp" "$TLS/key.pem"
  mv "$TLS/cert.pem.tmp" "$TLS/cert.pem"
  chmod 644 "$TLS/cert.pem"         # nginx reads it; the key stays 600
fi

# 4. Rebuild .env atomically. ADMIN_PASSWORD only until the admin user exists.
tmp=$(mktemp "$APP/.env.XXXXXX")
{
  if [ -f "$ADMIN_DONE" ]; then grep -v '^ADMIN_PASSWORD=' "$SECRETS"; else cat "$SECRETS"; fi
  echo "IMAGE_TAG=$(cat "$APP/IMAGE_TAG")"
  echo "COMPOSE_PROJECT_NAME=docrouter"
  if ! grep -q '^NEXTAUTH_URL=' "$OVERRIDE" 2>/dev/null; then
    echo "NEXTAUTH_URL=https://$HOST"
  fi
  if [ -f "$OVERRIDE" ]; then
    grep -vE "^($PROTECTED)=" "$OVERRIDE" || true
  fi
} > "$tmp"
mv "$tmp" "$ENV_FILE"
