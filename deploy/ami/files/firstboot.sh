#!/usr/bin/env bash
# DocRouter AMI: prepare the instance before the containers start (systemd ExecStartPre, every boot).
#
# - Once per instance: /etc/docrouter/secrets.env (ENV, APP_SECRET, admin bootstrap password = EC2
#   instance ID, MongoDB passwords) and a self-signed TLS certificate.
# - Every boot: rebuild /opt/docrouter/.env from secrets.env, the image tag, the public address
#   (PUBLIC_URL, unless the buyer set it), the instance's own addresses as allowed browser origins
#   (CORS_ORIGINS_EXTRA, added to the buyer's), the instance's region (AWS_REGION) and the buyer's
#   /etc/docrouter/override.env.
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
PUBLIC_DNS=$(md public-hostname 2>/dev/null || true)
PUBLIC_IP=$(md public-ipv4 2>/dev/null || true)
HOST=$PUBLIC_DNS
[ -n "$HOST" ] || HOST=$PUBLIC_IP
[ -n "$HOST" ] || HOST=$(md local-ipv4)

# The site is reached by public DNS name or by IP (the EC2 console shows the IP first): both are
# allowed browser origins, besides PUBLIC_URL (which stays the address for links and OAuth).
OWN_ORIGINS=""
for a in "$PUBLIC_DNS" "$PUBLIC_IP"; do
  [ -n "$a" ] && OWN_ORIGINS="${OWN_ORIGINS:+$OWN_ORIGINS,}https://$a"
done
BUYER_ORIGINS=$(sed -n 's/^CORS_ORIGINS_EXTRA=//p' "$OVERRIDE" 2>/dev/null | tail -1 || true)

# The instance's region: default for the AWS settings (S3, SES, Bedrock), unless override.env sets it.
REGION=$(md placement/region 2>/dev/null || true)
[[ "$REGION" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] || REGION=""

# 3. Self-signed TLS certificate, once (the buyer may replace the files).
if [ ! -s "$TLS/cert.pem" ] || [ ! -s "$TLS/key.pem" ]; then
  install -d -m 700 "$TLS"
  # Valid for the public DNS name and the IP addresses, so only the issuer is "unknown".
  SAN=""
  for a in "$HOST" "$PUBLIC_DNS" "$PUBLIC_IP"; do
    [ -n "$a" ] || continue
    if [[ "$a" =~ ^[0-9.]+$ ]]; then e="IP:$a"; else e="DNS:$a"; fi
    case ",$SAN," in *",$e,"*) ;; *) SAN="${SAN:+$SAN,}$e" ;; esac
  done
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
  if ! grep -q '^PUBLIC_URL=' "$OVERRIDE" 2>/dev/null; then
    echo "PUBLIC_URL=https://$HOST"
  fi
  echo "CORS_ORIGINS_EXTRA=${BUYER_ORIGINS:+$BUYER_ORIGINS,}$OWN_ORIGINS"
  if [ -n "$REGION" ] && ! grep -q '^AWS_REGION=' "$OVERRIDE" 2>/dev/null; then
    echo "AWS_REGION=$REGION"
  fi
  if [ -f "$OVERRIDE" ]; then
    grep -vE "^($PROTECTED|CORS_ORIGINS_EXTRA)=" "$OVERRIDE" || true
  fi
} > "$tmp"
mv "$tmp" "$ENV_FILE"
