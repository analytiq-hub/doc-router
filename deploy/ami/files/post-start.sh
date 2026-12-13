#!/usr/bin/env bash
# DocRouter AMI: after the stack starts (systemd ExecStartPost; failure does not fail the unit).
#
# Once the bootstrap admin user exists, write /etc/docrouter/admin-initialized so firstboot.sh
# drops ADMIN_PASSWORD from .env, then recreate the app containers so it also leaves their
# environment, and reload nginx so it proxies to their new addresses. Retries for about 10 minutes;
# otherwise tries again on the next boot.
set -euo pipefail

CONF=${DOCROUTER_CONF:-/etc/docrouter}
APP=${DOCROUTER_APP:-/opt/docrouter}
[ -f "$CONF/admin-initialized" ] && exit 0

cd "$APP"
F=(-f docker-compose.embedded.yml -f docker-compose.ami.yml ${DOCROUTER_COMPOSE_EXTRA:-} --env-file .env)
env_value() { sed -n "s/^$1=//p" .env | tail -1; }
DB=$(env_value ENV)
ROOT_PW=$(env_value MONGODB_ROOT_PASSWORD)

for _ in $(seq 1 60); do
  # The password goes in through the environment, not the command line (visible in ps).
  n=$(docker compose "${F[@]}" exec -T -e ROOT_PW="$ROOT_PW" -e DB="$DB" mongodb mongosh --quiet --eval '
        db.getSiblingDB("admin").auth("root", process.env.ROOT_PW);
        print(db.getSiblingDB(process.env.DB).users.countDocuments({email: "admin"}))' 2>/dev/null || echo 0)
  if [ "${n//[^0-9]/}" -ge 1 ] 2>/dev/null; then
    touch "$CONF/admin-initialized"
    "$APP/firstboot.sh"                                  # rebuild .env without ADMIN_PASSWORD
    docker compose "${F[@]}" up -d --pull never backend queue-worker
    # Recreated containers can get other IP addresses; nginx resolved "backend" when it started, so
    # it would keep proxying to the old address (502). A reload makes it resolve the names again.
    docker compose "${F[@]}" exec -T nginx nginx -s reload \
      || docker compose "${F[@]}" restart nginx
    exit 0
  fi
  sleep 10
done
echo "post-start: admin user not found yet; will retry next boot" >&2
