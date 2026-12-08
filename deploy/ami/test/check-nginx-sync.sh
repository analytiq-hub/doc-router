#!/usr/bin/env bash
# The AMI's nginx.ami.conf copies the location blocks of deploy/compose/nginx.conf. Fail when they
# drift (the only allowed difference: X-Forwarded-Proto is fixed to https).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
blocks() { sed -n '/^    location /,/^    }/p' "$1" | sed 's/X-Forwarded-Proto \$scheme/X-Forwarded-Proto https/'; }
if diff <(blocks "$ROOT/deploy/compose/nginx.conf") <(blocks "$ROOT/deploy/ami/files/nginx.ami.conf"); then
  echo "nginx location blocks in sync"
else
  echo "nginx.ami.conf location blocks differ from deploy/compose/nginx.conf" >&2
  exit 1
fi
