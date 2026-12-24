#!/usr/bin/env bash
# Launch the CloudFormation template (deploy/ami/cloudformation/docrouter.yaml) in the test account and
# check the stack from outside (HTTPS) and inside (SSH).
#
#   deploy/ami/test/cfn-test.sh up <ami-id> [region] [--kms]   create the stack (new VPC; SSH and HTTPS from this IP)
#   deploy/ami/test/cfn-test.sh check                           outputs, HTTPS, override.env, instance role, Check AWS setup
#   deploy/ami/test/cfn-test.sh update                          instance type change keeps the instance and its data;
#                                                               a DiskSizeGiB change is a replacement (change set only)
#   deploy/ami/test/cfn-test.sh ssh                             shell on the instance
#   deploy/ami/test/cfn-test.sh down                            delete the stack (protection off, bucket emptied)
#
# The AMI must exist in the region (Marketplace copies it; for a test, aws ec2 copy-image from us-east-1).
# --kms: a KMS key is created for the bucket and the disk (and scheduled for deletion by down).
# State in deploy/ami/dist/cfn-test/. AWS profile: AMI_TEST_PROFILE (default analytiq-test-admin).
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
TEMPLATE="$ROOT/deploy/ami/cloudformation/docrouter.yaml"
S="$ROOT/deploy/ami/dist/cfn-test"
export AWS_PROFILE=${AMI_TEST_PROFILE:-analytiq-test-admin}
export AWS_PAGER=""
NAME=docrouter-cfn-test

state() {
  [ -f "$S/state" ] || { echo "no test stack; run: $0 up <ami-id> [region]" >&2; exit 1; }
  . "$S/state"; export AWS_REGION=$REGION
}
save() {
  printf 'STACK=%s\nREGION=%s\nKEY=%s\nAMI=%s\nKMS=%s\n' "$STACK" "$REGION" "$KEY" "$AMI" "${KMS:-}" > "$S/state"
}
output() { aws cloudformation describe-stacks --stack-name "$STACK" --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
SSHO=(-o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 -o LogLevel=ERROR)
rsh() { ssh -i "$S/key.pem" "${SSHO[@]}" -o UserKnownHostsFile="$S/known_hosts" "ubuntu@$H" "$@"; }
wait_api() {
  for _ in $(seq 1 90); do
    [ "$(curl -sk -m 5 -o /dev/null -w '%{http_code}' "https://$H/fastapi/v0/account/auth/capabilities")" = 200 ] && return 0
    sleep 10
  done
  return 1
}
wait_ssh() { for _ in $(seq 1 60); do rsh true 2>/dev/null && return 0; sleep 5; done; return 1; }
host_of() { aws ec2 describe-instances --instance-ids "$1" --query 'Reservations[0].Instances[0].PublicDnsName' --output text; }

pass=0; fail=0
ok()  { echo "  PASS  $*"; pass=$((pass + 1)); }
bad() { echo "  FAIL  $*"; fail=$((fail + 1)); }
check()  { local n=$1; shift; if "$@" >/dev/null 2>&1; then ok "$n"; else bad "$n"; fi; }
rcheck() { local n=$1; shift; if rsh "$*" >/dev/null 2>&1; then ok "$n"; else bad "$n"; fi; }
summary() { echo "== $pass passed, $fail failed"; [ "$fail" = 0 ]; }

cmd_up() {
  AMI=${1:?usage: $0 up <ami-id> [region] [--kms]}; shift
  REGION=us-east-1; USE_KMS=0
  for a in "$@"; do case "$a" in --kms) USE_KMS=1 ;; *) REGION=$a ;; esac; done
  export AWS_REGION=$REGION
  [ ! -f "$S/state" ] || { echo "a test stack exists ($S/state); run: $0 down" >&2; exit 1; }
  mkdir -p "$S"; chmod 700 "$S"
  aws sts get-caller-identity --query Account --output text
  MYIP=$(curl -fsS https://checkip.amazonaws.com | tr -d '[:space:]')
  STACK="$NAME-$(date +%Y%m%d%H%M%S)"; KEY=$STACK; KMS=""
  save  # from here on, down removes whatever was created, even if up stops partway
  aws ec2 create-key-pair --key-name "$KEY" --key-type ed25519 --query KeyMaterial --output text > "$S/key.pem"
  chmod 600 "$S/key.pem"
  if [ "$USE_KMS" = 1 ]; then
    ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
    # The key policy lets the account (and so IAM policies, the instance role's included) use the key.
    KMS=$(aws kms create-key --description "$STACK (DocRouter CloudFormation test)" \
      --policy "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Principal\":{\"AWS\":\"arn:aws:iam::$ACCOUNT:root\"},\"Action\":\"kms:*\",\"Resource\":\"*\"}]}" \
      --query KeyMetadata.Arn --output text)
  fi
  save
  aws cloudformation create-stack --stack-name "$STACK" --template-body "file://$TEMPLATE" \
    --capabilities CAPABILITY_IAM --enable-termination-protection \
    --parameters ParameterKey=ImageId,ParameterValue="$AMI" ParameterKey=SshCidr,ParameterValue="$MYIP/32" \
      ParameterKey=HttpsCidr,ParameterValue="$MYIP/32" ParameterKey=KeyName,ParameterValue="$KEY" \
      ${KMS:+ParameterKey=KmsKeyArn,ParameterValue=$KMS} >/dev/null
  echo "stack $STACK in $REGION from $AMI${KMS:+ (KMS key $KMS)}; waiting for it..."
  aws cloudformation wait stack-create-complete --stack-name "$STACK" || {
    aws cloudformation describe-stack-events --stack-name "$STACK" \
      --query "StackEvents[?contains(ResourceStatus,'FAILED')].[LogicalResourceId,ResourceStatusReason]" --output text | head
    exit 1
  }
  H=$(host_of "$(output InstanceId)")
  echo "waiting for DocRouter on https://$H/ (first boot takes a few minutes)..."
  wait_api || { echo "DocRouter did not answer; inspect with: $0 ssh" >&2; exit 1; }
  echo "Up: $(output SiteUrl)   $(output FirstSignIn)"
  echo "Next: $0 check"
}

cmd_check() {
  state
  IID=$(output InstanceId); BUCKET=$(output BucketName); H=$(host_of "$IID")
  echo "== $STACK ($REGION)  https://$H/"
  wait_api || { echo "DocRouter is not answering" >&2; exit 1; }
  wait_ssh || true

  echo "== stack"
  check "outputs: site URL, first sign-in, bucket" bash -c "[ -n '$(output SiteUrl)' ] && [ -n '$BUCKET' ] && [ -n '$(output FirstSignIn)' ]"
  check "termination protection on the instance" bash -c "[ \"\$(aws ec2 describe-instance-attribute --instance-id $IID --attribute disableApiTermination --query DisableApiTermination.Value --output text)\" = True ]"
  check "bucket: public access blocked" bash -c "aws s3api get-public-access-block --bucket $BUCKET --query 'PublicAccessBlockConfiguration.[BlockPublicAcls,IgnorePublicAcls,BlockPublicPolicy,RestrictPublicBuckets]' --output text | grep -qx \$'True\tTrue\tTrue\tTrue'"
  check "bucket: lifecycle expires only textract/tmp/" bash -c "[ \"\$(aws s3api get-bucket-lifecycle-configuration --bucket $BUCKET --query 'length(Rules[?Expiration])' --output text)\" = 1 ] && aws s3api get-bucket-lifecycle-configuration --bucket $BUCKET --query 'Rules[?Expiration].[Prefix,Filter.Prefix]' --output text | grep -q 'textract/tmp/'"
  if [ -n "$KMS" ]; then
    check "bucket: encrypted with the KMS key" bash -c "aws s3api get-bucket-encryption --bucket $BUCKET --query 'ServerSideEncryptionConfiguration.Rules[0].ApplyServerSideEncryptionByDefault.KMSMasterKeyID' --output text | grep -qx '$KMS'"
  else
    check "bucket: SSE-S3" bash -c "aws s3api get-bucket-encryption --bucket $BUCKET --query 'ServerSideEncryptionConfiguration.Rules[0].ApplyServerSideEncryptionByDefault.SSEAlgorithm' --output text | grep -qx AES256"
  fi
  check "root disk encrypted" bash -c "aws ec2 describe-volumes --filters Name=attachment.instance-id,Values=$IID --query 'Volumes[0].Encrypted' --output text | grep -qx True"

  echo "== instance"
  check "HTTPS answers" bash -c "[ \"\$(curl -sk -m 10 -o /dev/null -w '%{http_code}' https://$H/)\" = 200 ]"
  check "sign in as admin with the instance ID" bash -c "[ \"\$(curl -sk -m 15 -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -H 'Origin: https://$H' -H 'X-Requested-With: XMLHttpRequest' -d '{\"email\":\"admin\",\"password\":\"$IID\"}' https://$H/fastapi/v0/account/auth/login)\" = 200 ]"
  rcheck "override.env written by the stack (bucket)" "sudo grep -qx 'AWS_S3_BUCKET_NAME=$BUCKET' /etc/docrouter/override.env"
  rcheck "the bucket reaches DocRouter" "sudo docker exec docrouter-backend-1 printenv AWS_S3_BUCKET_NAME | grep -qx '$BUCKET'"
  rcheck "AWS_REGION is the stack's region" "sudo grep -qx 'AWS_REGION=$REGION' /opt/docrouter/.env"

  echo "== Check AWS setup (the instance role, from the backend container)"
  rsh "sudo docker exec -w /app/packages/python docrouter-backend-1 python3 -c '
import asyncio, json
import analytiq_data as ad
async def main():
    try:
        return await ad.aws.run_setup_check(ad.common.get_analytiq_client(), save=False)
    finally:
        await ad.blobstore.close_clients()  # the shared S3 client: no unclosed-session noise at exit
r = asyncio.run(main())
for c in r[\"checks\"]:
    print(c[\"status\"], c[\"name\"], \"-\", c[\"detail\"])
'" > "$S/setup-check.txt" 2>&1 || true
  sed 's/^/    /' "$S/setup-check.txt"
  check "credentials: the stack's instance role" grep -q "^ok Credentials.*assumed-role/$STACK-InstanceRole" "$S/setup-check.txt"
  check "bucket location: the stack's bucket in $REGION" grep -q "^ok Bucket location - $BUCKET is in $REGION" "$S/setup-check.txt"
  check "bucket upload (with encryption)" grep -q "^ok Bucket upload" "$S/setup-check.txt"
  check "Textract answers in $REGION" grep -q "^ok Textract - Textract answers in $REGION" "$S/setup-check.txt"
  check "the check ran, and no check failed" bash -c "grep -q ' Credentials ' '$S/setup-check.txt' && ! grep -q '^failed' '$S/setup-check.txt'"
  summary
}

cmd_update() {
  state
  IID=$(output InstanceId); H=$(host_of "$IID")
  TYPE=$(aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].InstanceType' --output text)
  NEW=m7i.xlarge; [ "$TYPE" = m7i.xlarge ] && NEW=m6i.xlarge
  echo "== update: InstanceType $TYPE -> $NEW (stop/start, same instance and disk)"
  wait_ssh || true
  rsh "echo $STACK | sudo tee /var/lib/docrouter-cfn-test-marker >/dev/null"
  # Every parameter keeps its value (an omitted parameter would take its default), except the one changed.
  PARAMS=()
  for p in ImageId DiskSizeGiB HttpsCidr SshCidr KeyName VpcId SubnetId BedrockScope SesFromEmail KmsKeyArn; do
    PARAMS+=("ParameterKey=$p,UsePreviousValue=true")
  done
  aws cloudformation update-stack --stack-name "$STACK" --template-body "file://$TEMPLATE" --capabilities CAPABILITY_IAM \
    --parameters "${PARAMS[@]}" ParameterKey=InstanceType,ParameterValue=$NEW >/dev/null
  aws cloudformation wait stack-update-complete --stack-name "$STACK"
  check "same instance after the update" bash -c "[ '$(output InstanceId)' = '$IID' ]"
  check "instance type is $NEW" bash -c "[ \"\$(aws ec2 describe-instances --instance-ids $IID --query 'Reservations[0].Instances[0].InstanceType' --output text)\" = $NEW ]"
  H=$(host_of "$IID")
  if wait_api; then ok "DocRouter back after the update"; else bad "DocRouter back after the update"; fi
  wait_ssh || true
  rcheck "data on the disk kept" "sudo grep -qx $STACK /var/lib/docrouter-cfn-test-marker"
  check "admin still signs in (database kept)" bash -c "[ \"\$(curl -sk -m 15 -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -H 'Origin: https://$H' -H 'X-Requested-With: XMLHttpRequest' -d '{\"email\":\"admin\",\"password\":\"$IID\"}' https://$H/fastapi/v0/account/auth/login)\" = 200 ]"

  echo "== change set: DiskSizeGiB change (not executed)"
  CS="disk-$(date +%H%M%S)"
  aws cloudformation create-change-set --stack-name "$STACK" --change-set-name "$CS" --template-body "file://$TEMPLATE" \
    --capabilities CAPABILITY_IAM --parameters "${PARAMS[@]/ParameterKey=DiskSizeGiB,UsePreviousValue=true/ParameterKey=DiskSizeGiB,ParameterValue=200}" \
      ParameterKey=InstanceType,UsePreviousValue=true >/dev/null
  aws cloudformation wait change-set-create-complete --stack-name "$STACK" --change-set-name "$CS" || true
  REPL=$(aws cloudformation describe-change-set --stack-name "$STACK" --change-set-name "$CS" \
    --query "Changes[?ResourceChange.LogicalResourceId=='Instance'].ResourceChange.Replacement" --output text)
  PROPS=$(aws cloudformation describe-change-set --stack-name "$STACK" --change-set-name "$CS" \
    --query "Changes[?ResourceChange.LogicalResourceId=='Instance'].ResourceChange.Details[].Target.Name" --output text)
  aws cloudformation delete-change-set --stack-name "$STACK" --change-set-name "$CS"
  # CloudFormation says Conditional for any block device change (only a DeleteOnTermination change is done in
  # place): either way, not an online resize. Modify volume + docrouter-disk-grow is the way to grow the disk.
  check "a DiskSizeGiB change would replace the instance (Replacement=$REPL, changes $PROPS)" \
    bash -c "[[ '$REPL' == True || '$REPL' == Conditional ]] && [[ '$PROPS' == *BlockDeviceMappings* ]]"
  summary
}

cmd_ssh() { state; H=$(host_of "$(output InstanceId)"); rsh "$@"; }

cmd_down() {
  state
  IID=$(output InstanceId 2>/dev/null || true); BUCKET=$(output BucketName 2>/dev/null || true)
  aws cloudformation update-termination-protection --stack-name "$STACK" --no-enable-termination-protection >/dev/null || true
  [ -n "$IID" ] && [ "$IID" != None ] && aws ec2 modify-instance-attribute --instance-id "$IID" --no-disable-api-termination || true
  # Every step runs even if one fails; the state is kept (so down can run again) unless all succeeded.
  # The instance may still write to the bucket until it is terminated, which stops the bucket's delete:
  # then the bucket is emptied again and the delete retried.
  local left=0 try
  for try in 1 2 3; do
    [ -n "$BUCKET" ] && [ "$BUCKET" != None ] && aws s3 rm "s3://$BUCKET" --recursive --quiet || true
    aws cloudformation delete-stack --stack-name "$STACK" || true
    echo "deleting $STACK..."
    aws cloudformation wait stack-delete-complete --stack-name "$STACK" 2>/dev/null && break
    echo "the stack was not deleted (attempt $try); emptying the bucket again" >&2
    [ "$try" = 3 ] && left=1
  done
  aws ec2 delete-key-pair --key-name "$KEY" >/dev/null || left=1
  # The KMS key only once the stack (whose disk and bucket use it) is gone; already pending is done.
  if [ -n "$KMS" ] && [ "$left" = 0 ]; then
    if [ "$(aws kms describe-key --key-id "$KMS" --query KeyMetadata.KeyState --output text 2>/dev/null)" = PendingDeletion ]; then
      echo "KMS key already scheduled for deletion"
    else
      aws kms schedule-key-deletion --key-id "$KMS" --pending-window-in-days 7 >/dev/null && echo "KMS key scheduled for deletion" || left=1
    fi
  fi
  if [ "$left" = 1 ]; then
    echo "not everything was removed (see above); run: $0 down" >&2
    exit 1
  fi
  mv "$S" "$S.removed-$(date +%Y%m%d%H%M%S)"
  echo "test stack removed"
}

case "${1:-}" in
  up) shift; cmd_up "$@" ;;
  check) cmd_check ;;
  update) cmd_update ;;
  ssh) shift; cmd_ssh "$@" ;;
  down) cmd_down ;;
  *) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
