#!/bin/sh
# Stop an upgrade that would start an empty database next to an unmigrated atlas-local volume.
# Usage: check-legacy-volume.sh <compose file> <env file>
set -eu
COMPOSE_FILE="$1"; ENV_FILE="$2"
PROJECT="$(docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" config 2>/dev/null | sed -n 's/^name: //p' | head -1)"
[ -n "$PROJECT" ] || exit 0
if docker volume inspect "${PROJECT}_doc-router-local-mongodb" >/dev/null 2>&1 &&
   ! docker volume inspect "${PROJECT}_doc-router-mongodb-data" >/dev/null 2>&1; then
  cat >&2 <<MSG
This install still has its data in the old mongodb-atlas-local volume
(${PROJECT}_doc-router-local-mongodb). Starting now would create an empty database.
Migrate it first (from the repository root):
  docker compose -f $COMPOSE_FILE --env-file $ENV_FILE down
  COMPOSE_FILE=$COMPOSE_FILE ENV_FILE=$ENV_FILE deploy/compose/mongodb/migrate-from-atlas-local.sh
MSG
  exit 1
fi
