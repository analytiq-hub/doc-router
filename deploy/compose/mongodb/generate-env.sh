#!/bin/sh
# Add random MongoDB passwords to an .env file, keeping any that are already set.
# Usage: deploy/compose/mongodb/generate-env.sh [path/to/.env]   (default: ./.env)
# Passwords are alphanumeric so they can go into MONGODB_URI without URL-encoding.
set -eu
ENV_FILE="${1:-.env}"
touch "$ENV_FILE"
# A file without a final newline would glue the first new line onto its last line.
if [ -s "$ENV_FILE" ] && [ -n "$(tail -c 1 "$ENV_FILE")" ]; then
  echo >> "$ENV_FILE"
fi
gen() { LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 40; }
for var in MONGODB_ROOT_PASSWORD MONGODB_APP_PASSWORD MONGOT_PASSWORD; do
  if grep -q "^${var}=." "$ENV_FILE"; then
    echo "$var already set in $ENV_FILE"
  else
    printf '%s=%s\n' "$var" "$(gen)" >> "$ENV_FILE"
    echo "$var added to $ENV_FILE"
  fi
done
chmod 600 "$ENV_FILE"
