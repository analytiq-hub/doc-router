#!/usr/bin/env bash
# Last step of the Packer build, as root: nothing instance-specific or secret may stay in the AMI.
set -euo pipefail

# Trap 2: per-instance secrets and TLS key live in /etc/docrouter, created at first boot.
rm -rf /etc/docrouter /opt/docrouter/.env /tmp/docrouter-bundle.tar.gz
docker container prune -f
docker volume prune -af                     # no database in the image
docker network prune -f

apt-get -y autoremove --purge
apt-get clean
rm -rf /var/lib/apt/lists/*

# No credentials, keys or history from the build.
rm -f /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys
rm -f /root/.bash_history /home/*/.bash_history /root/.lesshst /root/.viminfo
rm -f /etc/ssh/ssh_host_*                   # cloud-init generates new host keys on first boot

# Fresh identity per instance.
truncate -s 0 /etc/machine-id
rm -f /var/lib/dbus/machine-id
cloud-init clean --logs --seed

# Logs from the build.
find /var/log -type f \( -name '*.gz' -o -name '*.[0-9]' \) -delete
find /var/log -type f -exec truncate -s 0 {} +
journalctl --rotate >/dev/null 2>&1 || true
journalctl --vacuum-time=1s >/dev/null 2>&1 || true

# Checks.
fail=0
[ ! -e /etc/docrouter ] || { echo "/etc/docrouter still exists" >&2; fail=1; }
[ -z "$(docker ps -aq)" ] || { echo "containers left" >&2; fail=1; }
[ -z "$(docker volume ls -q)" ] || { echo "volumes left" >&2; fail=1; }
ls /home/*/.ssh/authorized_keys /root/.ssh/authorized_keys >/dev/null 2>&1 && { echo "authorized_keys left" >&2; fail=1; }
systemctl is-enabled docrouter.service >/dev/null || { echo "docrouter.service not enabled" >&2; fail=1; }
exit $fail
