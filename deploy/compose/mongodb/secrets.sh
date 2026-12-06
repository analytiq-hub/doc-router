#!/bin/sh
# Write the database secrets into the mongodb-secrets volume (runs on every `up`).
# Passwords come from .env (MONGODB_ROOT_PASSWORD, MONGODB_APP_PASSWORD, MONGOT_PASSWORD) and are
# rewritten each time, so changing the app or mongot password in .env takes effect on the next `up`
# (mongodb-init updates the users). The replica-set keyfile is internal: generated once, kept.
# mongod and mongodb-init run as uid 1000 (the server image user); mongot runs as root.
set -eu
umask 077
cd /secrets
for var in MONGODB_ROOT_PASSWORD MONGODB_APP_PASSWORD MONGOT_PASSWORD; do
  eval "val=\${$var:-}"
  if [ -z "$val" ]; then
    echo "$var is not set: run deploy/compose/mongodb/generate-env.sh <path to .env>" >&2
    exit 1
  fi
done
[ -s keyfile ] || head -c 756 /dev/urandom | base64 | tr -d '\n' > keyfile
printf '%s' "$MONGODB_ROOT_PASSWORD" > root_password
printf '%s' "$MONGODB_APP_PASSWORD" > app_password
printf '%s' "$MONGOT_PASSWORD" > mongot_password   # mongot requires no trailing newline
chown 1000:1000 keyfile root_password app_password mongot_password
chmod 400 keyfile root_password app_password mongot_password
echo "secrets ready"
