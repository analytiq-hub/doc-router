#!/usr/bin/env bash
# Launch a DocRouter AMI in the test account and check it from outside (HTTPS) and inside (SSH).
#
#   deploy/ami/test/instance-test.sh up <ami-id> [instance-type]   launch (key pair, security group, instance)
#   deploy/ami/test/instance-test.sh check                         run the checks (~10 min with stop/start)
#   ADMIN_PW=<password> deploy/ami/test/instance-test.sh check      after you changed the admin password
#   deploy/ami/test/instance-test.sh ssh                           shell on the instance
#   deploy/ami/test/instance-test.sh down                          terminate, delete key pair and security group
#
# State (instance ID, key, address) is kept in deploy/ami/dist/instance-test/ between commands.
# AWS profile: AMI_TEST_PROFILE (default analytiq-test-admin, account 930338548263), region us-east-1.
# The security group allows 80/443/22 only from this machine's public IP.
#
# Covers the scriptable part of the Phase 4 checklist (docs/aws_marketplace_ami_plan.md): image
# hygiene, first boot and secrets, HTTPS, bootstrap admin, closed ports, log rotation, backup and
# restore, docrouter-disk-grow after enlarging the root volume, stop/start with a new public address,
# login throttling. The browser checks and the
# webhook / SSRF checks stay manual.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
S="$ROOT/deploy/ami/dist/instance-test"
export AWS_PROFILE=${AMI_TEST_PROFILE:-analytiq-test-admin}
export AWS_REGION=${AMI_TEST_REGION:-us-east-1}
export AWS_PAGER=""
NAME=docrouter-ami-test

state() { [ -f "$S/state" ] || { echo "no test instance; run: $0 up <ami-id>" >&2; exit 1; }; . "$S/state"; }
save() { printf 'AMI=%s\nIID=%s\nSG=%s\nKEY=%s\n' "$AMI" "$IID" "$SG" "$KEY" > "$S/state"; }
host() { aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].PublicDnsName' --output text; }
SSHO=(-o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 -o LogLevel=ERROR)
rsh() { ssh -i "$S/key.pem" "${SSHO[@]}" -o UserKnownHostsFile="$S/known_hosts" "ubuntu@$H" "$@"; }

wait_api() {   # first boot: firstboot.sh, compose up, migrate, post-start
  for _ in $(seq 1 90); do
    [ "$(curl -sk -m 5 -o /dev/null -w '%{http_code}' "https://$H/fastapi/v0/account/auth/capabilities")" = 200 ] && return 0
    sleep 10
  done
  return 1
}
wait_ssh() { for _ in $(seq 1 60); do rsh true 2>/dev/null && return 0; sleep 5; done; return 1; }

cmd_up() {
  AMI=${1:?usage: $0 up <ami-id> [instance-type]}; TYPE=${2:-m6i.xlarge}
  [ ! -f "$S/state" ] || { echo "a test instance exists ($S/state); run: $0 down" >&2; exit 1; }
  mkdir -p "$S"; chmod 700 "$S"
  aws sts get-caller-identity --query Account --output text
  MYIP=$(curl -fsS https://checkip.amazonaws.com | tr -d '[:space:]')
  KEY="$NAME-$(date +%Y%m%d%H%M%S)"
  aws ec2 create-key-pair --key-name "$KEY" --key-type ed25519 --query KeyMaterial --output text > "$S/key.pem"
  chmod 600 "$S/key.pem"
  VPC=$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)
  SG=$(aws ec2 create-security-group --group-name "$KEY" --description "DocRouter AMI test from $MYIP" --vpc-id "$VPC" --query GroupId --output text)
  IID=""; save
  for p in 22 80 443; do
    aws ec2 authorize-security-group-ingress --group-id "$SG" --protocol tcp --port $p --cidr "$MYIP/32" >/dev/null
  done
  IID=$(aws ec2 run-instances --image-id "$AMI" --instance-type "$TYPE" --key-name "$KEY" --security-group-ids "$SG" \
    --metadata-options HttpTokens=required,HttpEndpoint=enabled \
    --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$NAME}]" "ResourceType=volume,Tags=[{Key=Name,Value=$NAME}]" \
    --query 'Instances[0].InstanceId' --output text)
  save
  echo "instance $IID ($TYPE) from $AMI; waiting for it to run..."
  aws ec2 wait instance-running --instance-ids "$IID"
  H=$(host)
  echo "waiting for DocRouter on https://$H/ (first boot takes a few minutes)..."
  wait_api || { echo "DocRouter did not answer; inspect with: $0 ssh" >&2; exit 1; }
  echo
  echo "Up: https://$H/   sign in as admin / $IID   (self-signed certificate)"
  echo "Next: $0 check"
}

pass=0; fail=0; skipped=0
ok()   { echo "  PASS  $*"; pass=$((pass + 1)); }
bad()  { echo "  FAIL  $*"; fail=$((fail + 1)); }
skip() { echo "  SKIP  $*"; skipped=$((skipped + 1)); }
check()  { local n=$1; shift; if "$@" >/dev/null 2>&1; then ok "$n"; else bad "$n"; fi; }
rcheck() { local n=$1; shift; if rsh "$*" >/dev/null 2>&1; then ok "$n"; else bad "$n"; fi; }
login() {  # login <password> [cookie-jar] [email] -> HTTP status
  local body
  body=$(python3 -c 'import json,sys; print(json.dumps({"email": sys.argv[1], "password": sys.argv[2]}))' "${3:-admin}" "$1")
  curl -sk -m 15 ${2:+-c "$2"} -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' \
    -H "Origin: https://$H" -H 'X-Requested-With: XMLHttpRequest' \
    -d "$body" "https://$H/fastapi/v0/account/auth/login"
}
# The admin password: the instance ID until it is changed; after that, ADMIN_PW=<new password>.
admin_pw() { printf '%s' "${ADMIN_PW:-$IID}"; }
admin_ok() { [ "$(login "$(admin_pw)")" = 200 ]; }

cmd_check() {
  state; H=$(host)
  echo "== $IID  https://$H/"
  [ -n "${ADMIN_PW:-}" ] && echo "   (admin password from ADMIN_PW)"
  wait_api || { echo "DocRouter is not answering" >&2; exit 1; }
  wait_ssh || { echo "no SSH" >&2; exit 1; }
  PUB=$(ssh-keygen -y -f "$S/key.pem" | cut -d' ' -f2)

  echo "== image hygiene"
  rcheck "only the launch key for ubuntu" "[ \$(grep -c . ~/.ssh/authorized_keys) = 1 ] && grep -q '$PUB' ~/.ssh/authorized_keys"
  # cloud-init (disable_root) gives root the launch key behind a "Please login as ubuntu" command.
  rcheck "root: only the launch key, login refused" "[ \$(sudo grep -c . /root/.ssh/authorized_keys) = 1 ] && sudo grep -q 'Please login as the user' /root/.ssh/authorized_keys && sudo grep -q '$PUB' /root/.ssh/authorized_keys"
  rcheck "no shell history from the build" "! sudo test -s /root/.bash_history"
  rcheck "machine-id set on this instance" "test -s /etc/machine-id"
  rcheck "SSH host keys generated on this instance" "ls /etc/ssh/ssh_host_ed25519_key.pub && [ \$(stat -c %Y /etc/ssh/ssh_host_ed25519_key.pub) -ge \$(( \$(date +%s) - \$(cut -d. -f1 /proc/uptime) - 600 )) ]"
  rcheck "running images match IMAGES.lock" "for d in \$(awk '!/^#/{print \$2}' /opt/docrouter/IMAGES.lock); do sudo docker image inspect \"\$d\" >/dev/null || exit 1; done"
  rcheck "IMAGE_TAG matches the AMI build" "sudo grep -qx \"IMAGE_TAG=\$(cat /opt/docrouter/IMAGE_TAG)\" /opt/docrouter/.env"

  echo "== first boot and secrets"
  rcheck "docrouter.service active" "systemctl is-active docrouter.service"
  rcheck "secrets.env root:root 600" "[ \"\$(sudo stat -c '%U:%G %a' /etc/docrouter/secrets.env)\" = 'root:root 600' ]"
  rcheck "ENV=prod" "sudo grep -qx ENV=prod /opt/docrouter/.env"
  rcheck "PUBLIC_URL is https://<public DNS>" "sudo grep -qx 'PUBLIC_URL=https://$H' /opt/docrouter/.env"
  rcheck "TLS certificate for this host" "sudo openssl x509 -in /etc/docrouter/tls/cert.pem -noout -subject | grep -q '$H'"
  rcheck "admin-initialized marker" "sudo test -f /etc/docrouter/admin-initialized"
  rcheck "ADMIN_PASSWORD not in .env" "! sudo grep -q '^ADMIN_PASSWORD=' /opt/docrouter/.env"
  for c in backend queue-worker; do
    rcheck "ADMIN_PASSWORD empty in $c" "sudo docker inspect docrouter-$c-1 --format '{{range .Config.Env}}{{println .}}{{end}}' | grep -qx 'ADMIN_PASSWORD='"
  done

  echo "== HTTPS and the bootstrap admin"
  check "HTTP redirects to HTTPS" bash -c "curl -s -m 10 -o /dev/null -w '%{http_code} %{redirect_url}' http://$H/ | grep -q '^301 https://'"
  check "HTTPS serves the app" bash -c "curl -sk -m 10 https://$H/ | grep -qi '<html'"
  JAR="$S/cookies"; rm -f "$JAR"
  if [ -n "${ADMIN_PW:-}" ]; then signin="sign in as admin (ADMIN_PW)"; else signin="sign in as admin with the instance ID"; fi
  if [ "$(login "$(admin_pw)" "$JAR")" = 200 ]; then ok "$signin"; else bad "$signin"; fi
  check "session cookie Secure and HttpOnly" bash -c "grep -q '^#HttpOnly_$H[[:space:]].*[[:space:]]TRUE[[:space:]]' '$JAR'"
  if [ -n "${ADMIN_PW:-}" ]; then
    skip "password change required (only before the first change)"
  else
    check "password change required" bash -c "curl -sk -m 10 -b '$JAR' https://$H/fastapi/v0/account/auth/session | grep -q '\"passwordChangeRequired\":true'"
  fi
  check "wrong password refused" bash -c "[ \$(curl -sk -m 15 -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -H 'Origin: https://$H' -H 'X-Requested-With: XMLHttpRequest' -d '{\"email\":\"admin\",\"password\":\"wrong\"}' https://$H/fastapi/v0/account/auth/login) = 401 ]"
  IP=$(aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)
  # Sent to the DNS name (where the session cookie belongs) with the Origin a browser on the IP sends.
  check "same site opened by IP: changes accepted (origin https://$IP)" bash -c "! curl -sk -m 15 -b '$JAR' -H 'Content-Type: application/json' -H 'Origin: https://$IP' -H 'X-Requested-With: XMLHttpRequest' -d '{}' https://$H/fastapi/v0/account/auth/email-change | grep -q 'Cross-origin request rejected'"
  rcheck "certificate covers the DNS name and the IP" "sudo openssl x509 -in /etc/docrouter/tls/cert.pem -noout -ext subjectAltName | grep -q 'DNS:$H' && sudo openssl x509 -in /etc/docrouter/tls/cert.pem -noout -ext subjectAltName | grep -q 'IP Address:$IP'"
  check "cross-origin POST with the session cookie refused" bash -c "curl -sk -m 15 -b '$JAR' -H 'Content-Type: application/json' -H 'Origin: https://evil.example' -H 'X-Requested-With: XMLHttpRequest' -d '{}' https://$H/fastapi/v0/account/auth/email-change | grep -q 'Cross-origin request rejected'"

  echo "== ports and host"
  rcheck "nothing listens on 8000" "! sudo ss -tlnH | awk '{print \$4}' | grep -qE ':8000\$'"
  rcheck "MongoDB only on 127.0.0.1:27018" "[ \"\$(sudo ss -tlnH | awk '{print \$4}' | grep -E ':2701[78]\$' | sort -u | tr '\n' ' ')\" = '127.0.0.1:27018 ' ]"
  rcheck "only 22, 80, 443 on public addresses" "[ -z \"\$(sudo ss -tlnH | awk '{print \$4}' | grep -vE '^(127\\.|\\[::1\\]|127\\.0\\.0\\.53|127\\.0\\.0\\.54)' | grep -vE ':(22|80|443)\$')\" ]"
  rcheck "Docker log rotation" "sudo docker info --format '{{.LoggingDriver}}' | grep -qx json-file && grep -q max-size /etc/docker/daemon.json"
  rcheck "backup timer active" "systemctl is-active docrouter-backup.timer"
  rcheck "IMDSv2 required" "[ \$(curl -s -o /dev/null -w '%{http_code}' http://169.254.169.254/latest/meta-data/instance-id) = 401 ]"

  echo "== backup and restore"
  B=$(rsh "sudo docrouter-backup 2>/dev/null | tail -1" || true)
  if [ -n "$B" ] && rsh "sudo test -s '$B'"; then ok "docrouter-backup wrote $B"; else bad "docrouter-backup"; fi
  rcheck "backup holds the database and secrets" "sudo tar -tf '$B' | grep -q db.archive.gz && sudo tar -tf '$B' | grep -q secrets.env"
  if [ -n "$B" ] && rsh "sudo docrouter-restore '$B'" >"$S/restore.log" 2>&1; then ok "docrouter-restore"; else bad "docrouter-restore (see $S/restore.log)"; fi
  wait_api || true
  check "admin signs in after restore" admin_ok

  echo "== disk grow (root volume +2 GiB, then docrouter-disk-grow)"
  VOL=$(aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].BlockDeviceMappings[0].Ebs.VolumeId' --output text)
  VSIZE=$(aws ec2 describe-volumes --volume-ids "$VOL" --query 'Volumes[0].Size' --output text)
  rcheck "docrouter-disk-grow: nothing to grow before" "sudo docrouter-disk-grow | grep -q 'Nothing to grow'"
  DF0=$(rsh "df -B1G --output=size / | tail -1 | tr -d ' '")
  if aws ec2 modify-volume --volume-id "$VOL" --size $((VSIZE + 2)) >/dev/null; then
    for _ in $(seq 1 60); do   # the new size can be used once the modification is optimizing or completed
      st=$(aws ec2 describe-volumes-modifications --volume-ids "$VOL" --query 'VolumesModifications[0].ModificationState' --output text)
      [ "$st" = optimizing ] || [ "$st" = completed ] && break
      sleep 5
    done
    sleep 5   # the kernel sees the new disk size shortly after
    rsh "sudo docrouter-disk-grow" >"$S/disk-grow.log" 2>&1 || true
    DF1=$(rsh "df -B1G --output=size / | tail -1 | tr -d ' '")
    if [ "$DF1" -gt "$DF0" ]; then ok "root filesystem grown ${DF0}G -> ${DF1}G"; else bad "root filesystem not grown (${DF0}G -> ${DF1}G, see $S/disk-grow.log)"; fi
    rcheck "docrouter-disk-grow: nothing to grow after" "sudo docrouter-disk-grow | grep -q 'Nothing to grow'"
  else
    bad "modify-volume $VOL (a volume can be modified once every 6 hours)"
  fi
  check "DocRouter still answers" bash -c "[ \"\$(curl -sk -m 10 -o /dev/null -w '%{http_code}' https://$H/fastapi/v0/account/auth/capabilities)\" = 200 ]"

  echo "== stop / start (new public address)"
  aws ec2 stop-instances --instance-ids "$IID" >/dev/null && aws ec2 wait instance-stopped --instance-ids "$IID"
  aws ec2 start-instances --instance-ids "$IID" >/dev/null && aws ec2 wait instance-running --instance-ids "$IID"
  OLD=$H; H=$(host)
  echo "  address: $OLD -> $H"
  if wait_api; then ok "DocRouter back after stop/start"; else bad "DocRouter back after stop/start"; fi
  wait_ssh || true
  rcheck "PUBLIC_URL follows the new address" "sudo grep -qx 'PUBLIC_URL=https://$H' /opt/docrouter/.env"
  check "admin still signs in (data kept)" admin_ok
  rcheck "ADMIN_PASSWORD still absent" "! sudo grep -q '^ADMIN_PASSWORD=' /opt/docrouter/.env"

  echo "== login throttling (a throwaway email; admin is not locked)"
  codes=""; for _ in 1 2 3 4 5 6; do codes="$codes $(login wrong '' "throttle-$IID@example.com")"; done
  if [[ "$codes" == *429* ]]; then ok "repeated failures answer 429 ($codes )"; else bad "no 429 after 6 failures ($codes )"; fi

  echo "== $pass passed, $fail failed, $skipped skipped"
  echo "Manual: browser sign-in and password change, webhook / HTTP node to 169.254.169.254 and"
  echo "internal hosts refused, an extraction with an LLM key. Then: $0 down"
  [ "$fail" = 0 ]
}

cmd_ssh() { state; H=$(host); rsh "$@"; }

cmd_down() {
  state
  if [ -n "$IID" ]; then
    aws ec2 terminate-instances --instance-ids "$IID" >/dev/null
    echo "terminating $IID..."; aws ec2 wait instance-terminated --instance-ids "$IID"
  fi
  aws ec2 delete-security-group --group-id "$SG" || echo "security group $SG not deleted" >&2
  aws ec2 delete-key-pair --key-name "$KEY"
  rm -rf "$S"
  echo "test instance removed"
}

case "${1:-}" in
  up) shift; cmd_up "$@" ;;
  check) cmd_check ;;
  ssh) shift; cmd_ssh "$@" ;;
  down) cmd_down ;;
  *) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
