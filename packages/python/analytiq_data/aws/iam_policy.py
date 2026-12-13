"""The IAM permissions DocRouter needs (docs/aws_region_support_plan.md, section 5).

``deploy/ami/iam/docrouter-instance-policy.json`` is generated from ``docrouter_policy()``
(``python -c "import analytiq_data as ad; ad.aws.write_policy_file()"``; a test checks it is up to date).
The setup guide in System > AWS shows the same policy (a frontend test checks it matches the file).

The policy goes on the IAM role DocRouter runs as: the role from the environment (EC2 instance profile,
EKS Pod Identity, IRSA), or the role an IAM user's access keys assume (``<name>-user`` assumes
``<name>-role``); that user needs only ``sts:AssumeRole`` on the role, and the role must trust the user.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

__all__ = [
    "docrouter_policy", "expected_role_arn", "policy_file_text", "role_arn_from_session", "write_policy_file",
    "POLICY_FILE",
]

POLICY_FILE = Path(__file__).resolve().parents[4] / "deploy" / "ami" / "iam" / "docrouter-instance-policy.json"

_VERSION = "2012-10-17"


def docrouter_policy(
    bucket: str = "BUCKET", *, bedrock: bool = True, ses: bool = False, kms_key_arn: str | None = None
) -> dict:
    """The role's policy: Textract, the bucket, and the optional Bedrock, SES and KMS parts."""
    statements: list[dict] = [
        {
            "Sid": "Textract",
            "Effect": "Allow",
            "Action": [
                "textract:StartDocumentTextDetection",
                "textract:GetDocumentTextDetection",
                "textract:StartDocumentAnalysis",
                "textract:GetDocumentAnalysis",
            ],
            "Resource": "*",
        },
        {
            "Sid": "BucketObjects",
            "Effect": "Allow",
            "Action": [
                "s3:GetObject",
                "s3:PutObject",
                "s3:DeleteObject",
                "s3:AbortMultipartUpload",
                "s3:ListMultipartUploadParts",
            ],
            "Resource": f"arn:aws:s3:::{bucket}/*",
        },
        {
            "Sid": "Bucket",
            "Effect": "Allow",
            "Action": ["s3:ListBucket", "s3:GetEncryptionConfiguration", "s3:ListBucketMultipartUploads"],
            "Resource": f"arn:aws:s3:::{bucket}",
        },
    ]
    if bedrock:
        statements += [
            {
                "Sid": "Bedrock",
                "Effect": "Allow",
                "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                "Resource": [
                    "arn:aws:bedrock:*::foundation-model/*",
                    "arn:aws:bedrock:*:*:inference-profile/*",
                    "arn:aws:bedrock:*:*:application-inference-profile/*",
                ],
            },
            {
                "Sid": "BedrockDiscovery",
                "Effect": "Allow",
                "Action": ["bedrock:ListInferenceProfiles", "bedrock:GetFoundationModelAvailability"],
                "Resource": "*",
            },
            {
                "Sid": "BedrockModelSubscriptions",
                "Effect": "Allow",
                "Action": [
                    "aws-marketplace:ViewSubscriptions",
                    "aws-marketplace:Subscribe",
                    "aws-marketplace:Unsubscribe",
                ],
                "Resource": "*",
            },
        ]
    if ses:
        statements.append({
            "Sid": "SES",
            "Effect": "Allow",
            "Action": ["ses:SendEmail", "ses:GetIdentityVerificationAttributes"],
            "Resource": "*",
        })
    if kms_key_arn:
        statements.append({
            "Sid": "BucketKmsKey",
            "Effect": "Allow",
            "Action": ["kms:GenerateDataKey", "kms:Decrypt"],
            "Resource": kms_key_arn,
        })
    return {"Version": _VERSION, "Statement": statements}


def policy_file_text() -> str:
    """The content of deploy/ami/iam/docrouter-instance-policy.json (every optional part but SES and KMS)."""
    return json.dumps(docrouter_policy(), indent=2) + "\n"


def write_policy_file() -> Path:
    POLICY_FILE.write_text(policy_file_text())
    return POLICY_FILE


# --- The permissions per IAM identity, for System > AWS --------------------------------------------------

_USER_ARN = re.compile(r"^arn:(aws[\w-]*):iam::(\d{12}):user/(?:.*/)?([^/]+)$")
_SESSION_ARN = re.compile(r"^arn:(aws[\w-]*):sts::(\d{12}):assumed-role/([^/]+)/")


def role_arn_from_session(arn: str) -> str | None:
    """arn:aws:sts::123:assumed-role/NAME/session -> arn:aws:iam::123:role/NAME."""
    m = _SESSION_ARN.match(arn or "")
    return f"arn:{m.group(1)}:iam::{m.group(2)}:role/{m.group(3)}" if m else None


def expected_role_arn(user_arn: str) -> str | None:
    """The role an access-key user assumes, by DocRouter's naming rule (``a-b-user`` -> ``a-b-role``)."""
    m = _USER_ARN.match(user_arn or "")
    if not m:
        return None
    parts = m.group(3).split("-")
    if len(parts) < 2:
        return None
    return f"arn:{m.group(1)}:iam::{m.group(2)}:role/{parts[0]}-{parts[1]}-role"
