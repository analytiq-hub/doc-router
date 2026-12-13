#!/usr/bin/env bash
# Upload the CloudFormation template and the architecture diagram of a product version to the listing
# artifacts bucket (seller account; analytiq-terraform/applications/docrouter-marketplace), and print the
# links for the AWS Marketplace version form ("AMI with CloudFormation" delivery option).
#
#   deploy/ami/upload-listing-artifacts.sh vX.Y.Z [product]
#
# The bucket is shared by the DocRouter products, one folder per product: product docrouter-ce (DocRouter
# Community Edition, the default) or docrouter-delta. Files: deploy/ami/cloudformation/docrouter.yaml and
# deploy/ami/cloudformation/diagram/architecture.png, uploaded to s3://<bucket>/<product>/vX.Y.Z/: the template
# tested with that version's AMI (make tests-aws-cfn), which may be newer than the release tag (the template
# does not change with the AMI's code; a warning says when it differs from the tag).
# AWS profile: AMI_AWS_PROFILE (default analytiq-marketplace-admin).
set -euo pipefail

VERSION=${1:?usage: $0 vX.Y.Z [product]}
PRODUCT=${2:-docrouter-ce}
[[ "$VERSION" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "bad version '$VERSION'" >&2; exit 2; }
[[ "$PRODUCT" =~ ^docrouter-(ce|delta)$ ]] || { echo "unknown product '$PRODUCT' (docrouter-ce or docrouter-delta)" >&2; exit 2; }
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
TEMPLATE="$ROOT/deploy/ami/cloudformation/docrouter.yaml"
DIAGRAM="$ROOT/deploy/ami/cloudformation/diagram/architecture.png"
export AWS_PROFILE=${AMI_AWS_PROFILE:-analytiq-marketplace-admin}
export AWS_REGION=us-east-1 AWS_PAGER=""

ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="docrouter-marketplace-artifacts-$ACCOUNT"

if command -v cfn-lint >/dev/null; then
  cfn-lint "$TEMPLATE"
else
  echo "cfn-lint not installed: skipping the lint (pip install cfn-lint)" >&2
fi
aws cloudformation validate-template --template-body "file://$TEMPLATE" >/dev/null

if git -C "$ROOT" rev-parse -q --verify "refs/tags/$VERSION" >/dev/null \
    && ! git -C "$ROOT" diff --quiet "$VERSION" -- "$TEMPLATE" "$DIAGRAM"; then
  echo "warning: the template or diagram differs from tag $VERSION" >&2
fi

aws s3 cp "$TEMPLATE" "s3://$BUCKET/$PRODUCT/$VERSION/docrouter.yaml" --content-type application/x-yaml --only-show-errors
aws s3 cp "$DIAGRAM" "s3://$BUCKET/$PRODUCT/$VERSION/architecture.png" --content-type image/png --only-show-errors

BASE="https://$BUCKET.s3.amazonaws.com/$PRODUCT/$VERSION"
for f in docrouter.yaml architecture.png; do
  code=$(curl -s -o /dev/null -w '%{http_code}' "$BASE/$f")
  [ "$code" = 200 ] || { echo "$BASE/$f is not publicly readable (HTTP $code)" >&2; exit 1; }
done
echo "CloudFormation template link:  $BASE/docrouter.yaml"
echo "Architecture diagram link:     $BASE/architecture.png"
echo "AMI parameter name:            ImageId"
