"""The IAM permissions DocRouter needs: the policy, the generated file, the identity helpers."""

import pytest

import analytiq_data as ad

pytestmark = pytest.mark.ci



def sids(policy: dict) -> list[str]:
    return [s["Sid"] for s in policy["Statement"]]


def test_policy_file_is_generated_from_the_module():
    assert ad.aws.POLICY_FILE.read_text() == ad.aws.policy_file_text(), (
        "deploy/ami/iam/docrouter-instance-policy.json is out of date: run "
        'python -c "import analytiq_data as ad; ad.aws.write_policy_file()"'
    )


def test_policy_parts():
    base = ad.aws.docrouter_policy("my-bucket", bedrock=False)
    assert sids(base) == ["Textract", "BucketObjects", "Bucket"]
    objects = base["Statement"][1]
    assert objects["Resource"] == "arn:aws:s3:::my-bucket/*"
    assert "s3:AbortMultipartUpload" in objects["Action"]
    assert base["Statement"][2]["Resource"] == "arn:aws:s3:::my-bucket"

    full = ad.aws.docrouter_policy("my-bucket", bedrock=True, ses=True, kms_key_arn="arn:aws:kms:eu-west-1:1:key/k")
    assert sids(full) == ["Textract", "BucketObjects", "Bucket", "Bedrock", "BedrockDiscovery",
                          "BedrockModelSubscriptions", "SES", "BucketKmsKey"]
    assert full["Statement"][-1]["Resource"] == "arn:aws:kms:eu-west-1:1:key/k"


ACCT = "123456789012"
ROLE = f"arn:aws:iam::{ACCT}:role/docrouter-app-role"
USER = f"arn:aws:iam::{ACCT}:user/docrouter-app-user"
SESSION = f"arn:aws:sts::{ACCT}:assumed-role/docrouter-app-role/botocore-session-1"


def test_identity_helpers():
    assert ad.aws.expected_role_arn(USER) == ROLE
    assert ad.aws.expected_role_arn(f"arn:aws:iam::{ACCT}:user/path/acme-docs-user") == \
        f"arn:aws:iam::{ACCT}:role/acme-docs-role"
    assert ad.aws.expected_role_arn(f"arn:aws:iam::{ACCT}:user/admin") is None
    assert ad.aws.expected_role_arn(SESSION) is None
    assert ad.aws.role_arn_from_session(SESSION) == ROLE
