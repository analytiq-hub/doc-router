#!/bin/sh
# Move an existing embedded install from mongodb-atlas-local to MongoDB Community Server + Search.
#
# Before: stop the stack (docker compose -f deploy/compose/docker-compose.embedded.yml down), pull
# the new version, run generate-env.sh on deploy/compose/.env. Then run this script from the repo
# root. It
#   1. starts the new database services (mongodb-secrets, mongodb, mongodb-init, mongot),
#   2. starts a temporary atlas-local container on the old data volume (read only use),
#   3. streams mongodump from it into mongorestore on the new database (as root),
#   4. runs migrate, which also recreates the knowledge base search indexes.
# The old volumes (<project>_doc-router-local-mongodb and -configdb) are left untouched; remove them
# once the new install works. Then start everything: docker compose -f ... up -d
set -eu
COMPOSE_FILE="${COMPOSE_FILE:-deploy/compose/docker-compose.embedded.yml}"
ENV_FILE="${ENV_FILE:-$(dirname "$COMPOSE_FILE")/.env}"
dc() { docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" "$@"; }

[ -f "$ENV_FILE" ] || { echo "missing $ENV_FILE" >&2; exit 1; }
ROOT_PW="$(sed -n 's/^MONGODB_ROOT_PASSWORD=//p' "$ENV_FILE" | tail -1)"
[ -n "$ROOT_PW" ] || { echo "MONGODB_ROOT_PASSWORD not set in $ENV_FILE (run generate-env.sh)" >&2; exit 1; }

PROJECT="$(dc config | sed -n 's/^name: //p' | head -1)"
OLD_VOLUME="${OLD_VOLUME:-${PROJECT}_doc-router-local-mongodb}"
OLD_CONFIG_VOLUME="${OLD_VOLUME}-configdb"
NETWORK="${PROJECT}_doc-router-local-network"
TMP=docrouter-atlas-local-export
docker volume inspect "$OLD_VOLUME" >/dev/null 2>&1 || { echo "old volume $OLD_VOLUME not found" >&2; exit 1; }

echo "Starting the new database services..."
dc up -d --wait mongodb mongot

echo "Starting a temporary atlas-local container on $OLD_VOLUME..."
docker rm -f "$TMP" >/dev/null 2>&1 || true
# Same hostname and both volumes as the old service, or atlas-local never becomes primary (its
# replica set member is named after the hostname; /data/configdb holds its runner state).
# Inside it, "mongodb" is the container itself, so the restore below targets the new service by IP.
docker run -d --name "$TMP" --hostname mongodb --network "$NETWORK" \
  -v "$OLD_VOLUME:/data/db" -v "$OLD_CONFIG_VOLUME:/data/configdb" \
  mongodb/mongodb-atlas-local:latest >/dev/null
trap 'docker rm -f "$TMP" >/dev/null 2>&1 || true' EXIT
NEW_IP="$(docker inspect -f "{{(index .NetworkSettings.Networks \"$NETWORK\").IPAddress}}" "$(dc ps -q mongodb)")"
[ -n "$NEW_IP" ] || { echo "cannot find the new mongodb container on $NETWORK" >&2; exit 1; }
i=0
until docker exec "$TMP" mongosh --quiet --eval 'quit(db.adminCommand("hello").isWritablePrimary ? 0 : 1)' >/dev/null 2>&1; do
  i=$((i + 1)); [ $i -lt 120 ] || { echo "atlas-local did not start" >&2; exit 1; }; sleep 1
done

echo "Copying data (mongodump | mongorestore)..."
docker exec -e ROOT_PW="$ROOT_PW" -e NEW_IP="$NEW_IP" "$TMP" sh -c '
  mongodump --quiet --archive |
  mongorestore --quiet --archive --drop \
    --nsExclude "admin.*" --nsExclude "config.*" --nsExclude "local.*" --nsExclude "__mdb_internal_search.*" \
    --uri "mongodb://root:${ROOT_PW}@${NEW_IP}:27017/?authSource=admin&directConnection=true"'

# Remove the export container before migrate: with hostname "mongodb" on the same network, the
# name would resolve to it instead of the new service.
docker rm -f "$TMP" >/dev/null

echo "Running migrate (schema + knowledge base search indexes)..."
dc run --rm migrate

echo "Done. Start the stack with: docker compose -f $COMPOSE_FILE up -d"
echo "After checking it, remove the old volumes: docker volume rm $OLD_VOLUME $OLD_CONFIG_VOLUME"
