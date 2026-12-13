"""Plain-language explanations of AWS errors (docs/aws_region_support_plan.md, section 3).

``classify_aws_error(exc)`` returns an ``AwsProblem`` (what is wrong, and how to fix it) for the errors a
DocRouter installation typically hits, or None when the error is not recognized. Used by the setup check
("Check AWS setup") and for OCR failures.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
    NoCredentialsError,
    PartialCredentialsError,
)

__all__ = ["AwsProblem", "classify_aws_error", "IAM_POLICY_FILE"]

IAM_POLICY_FILE = "deploy/ami/iam/docrouter-instance-policy.json"


@dataclass(frozen=True)
class AwsProblem:
    #: Short machine-readable kind, e.g. "no_credentials", "kms_denied".
    kind: str
    #: What is wrong, in one sentence.
    problem: str
    #: What to do about it.
    fix: str

    def as_dict(self) -> dict:
        return asdict(self)

    def __str__(self) -> str:
        return f"{self.problem} {self.fix}"


def _code_and_message(exc: BaseException) -> tuple[str, str, str]:
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {}) or {}
        return str(error.get("Code", "")), str(error.get("Message", "")), exc.operation_name or ""
    return "", str(exc), ""


# S3 and IAM operation names -> IAM actions, for "not allowed to call ...".
_ACTIONS = {
    "PutObject": "s3:PutObject",
    "GetObject": "s3:GetObject",
    "DeleteObject": "s3:DeleteObject",
    "HeadBucket": "s3:ListBucket",
    "ListObjectsV2": "s3:ListBucket",
    "GetBucketEncryption": "s3:GetEncryptionConfiguration",
    "GetCallerIdentity": "sts:GetCallerIdentity",
    "StartDocumentTextDetection": "textract:StartDocumentTextDetection",
    "GetDocumentTextDetection": "textract:GetDocumentTextDetection",
    "StartDocumentAnalysis": "textract:StartDocumentAnalysis",
    "GetDocumentAnalysis": "textract:GetDocumentAnalysis",
    "SendEmail": "ses:SendEmail",
    "GetIdentityVerificationAttributes": "ses:GetIdentityVerificationAttributes",
}

_ACCESS_DENIED = {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "Forbidden", "403"}


def classify_aws_error(exc: BaseException) -> AwsProblem | None:
    """What an AWS error means for a DocRouter installation, or None if not recognized."""
    code, message, operation = _code_and_message(exc)
    text = f"{code} {message}"
    lower = text.lower()

    if isinstance(exc, (NoCredentialsError, PartialCredentialsError)) or "credentials not configured" in lower \
            or "unable to locate credentials" in lower:
        return AwsProblem(
            "no_credentials",
            "DocRouter found no AWS credentials.",
            "Give DocRouter an IAM role from its environment (EC2: the instance's IAM role, Actions > Security > "
            "Modify IAM role; Kubernetes: EKS Pod Identity or IRSA on its service account), or enter an IAM "
            "user's access keys in System > AWS.",
        )
    if code in ("InvalidClientTokenId", "SignatureDoesNotMatch", "UnrecognizedClientException", "InvalidAccessKeyId") \
            or "security token included in the request is invalid" in lower:
        return AwsProblem(
            "bad_credentials",
            "AWS rejected the access keys.",
            "Check the Access Key ID and Secret Access Key in System > AWS, or choose the IAM role from the "
            "environment.",
        )
    if code in ("ExpiredToken", "ExpiredTokenException", "RequestExpired"):
        return AwsProblem(
            "expired_credentials",
            "The AWS credentials have expired.",
            "Enter new access keys in System > AWS; if the clock of this machine is wrong, correct it.",
        )
    if code == "NoSuchBucket" or "specified bucket does not exist" in lower:
        return AwsProblem(
            "no_such_bucket",
            "The S3 bucket does not exist.",
            "Create the bucket, or correct the bucket name in System > AWS.",
        )
    if code in ("PermanentRedirect", "AuthorizationHeaderMalformed", "IllegalLocationConstraintException"):
        return AwsProblem(
            "bucket_region",
            "The S3 bucket is in another region than the one DocRouter called.",
            "Run Check AWS setup again: DocRouter looks up the bucket's region and uses it.",
        )
    if "kms" in lower and (code in _ACCESS_DENIED or code in ("KMS.AccessDeniedException", "KMSAccessDenied")
                           or "not authorized" in lower or "access denied" in lower or "accessdenied" in lower):
        return AwsProblem(
            "kms_denied",
            "The bucket is encrypted with a KMS key that DocRouter's role or user may not use.",
            "Allow kms:GenerateDataKey and kms:Decrypt on the bucket's key, in the IAM policy and in the key's "
            "key policy; the key must be in the bucket's region.",
        )
    if code in _ACCESS_DENIED and ("explicit deny" in lower or "serversideencryption" in lower
                                   or "server-side-encryption" in lower):
        return AwsProblem(
            "bucket_policy_requires_encryption",
            "A bucket policy refused the upload (it may require an encryption header).",
            "If the bucket policy requires server-side encryption, set AWS_S3_SSE=aws:kms (and "
            "AWS_S3_SSE_KMS_KEY_ID if a specific key is required) in the deployment settings, e.g. "
            "/etc/docrouter/override.env on the AMI, then restart DocRouter.",
        )
    if code in _ACCESS_DENIED or "not authorized to perform" in lower:
        action = _ACTIONS.get(operation)
        match = re.search(r"not authorized to perform:? ([a-z0-9-]+:[A-Za-z0-9]+)", message)
        if match:
            action = match.group(1)
        what = f"call {action}" if action else "make this AWS call"
        return AwsProblem(
            "missing_permission",
            f"DocRouter's role or user is not allowed to {what}.",
            f"Add the permission to its IAM policy (see {IAM_POLICY_FILE}).",
        )
    if code == "SubscriptionRequiredException":
        return AwsProblem(
            "not_subscribed",
            "This AWS account is not signed up for the service.",
            "Open the service once in the AWS console with this account, then try again.",
        )
    if code == "InvalidS3ObjectException":
        return AwsProblem(
            "textract_cannot_read",
            "Textract could not read the file staged in the S3 bucket.",
            "The bucket must be in the region Textract runs in (Check AWS setup shows both), and if the bucket "
            "uses a KMS key, the role or user needs kms:Decrypt on it.",
        )
    if isinstance(exc, EndpointConnectionError) or "could not connect to the endpoint url" in lower:
        service = ""
        match = re.search(r"https://([a-z0-9-]+)\.([a-z0-9-]+)\.amazonaws", message)
        if match:
            service, region = match.group(1), match.group(2)
            return AwsProblem(
                "service_not_in_region",
                f"Could not reach {service} in {region}: the service may not be offered in that region, or "
                f"this machine has no route to AWS.",
                "Use a bucket (for Textract) or a region (for SES, Bedrock) where the service is offered, and "
                "check outbound HTTPS access.",
            )
        return AwsProblem(
            "no_connection",
            "Could not reach AWS.",
            "Check outbound HTTPS access from this machine (security group, NAT, proxy).",
        )
    if code in ("ThrottlingException", "ProvisionedThroughputExceededException", "LimitExceededException",
                "TooManyRequestsException", "SlowDown", "Throttling"):
        return AwsProblem(
            "throttled",
            "AWS is throttling DocRouter's requests.",
            "Lower Textract concurrency in System > Workers, or ask AWS for a higher quota.",
        )
    if code == "MessageRejected" and "not verified" in lower:
        return AwsProblem(
            "ses_unverified",
            "Amazon SES has not verified the sender address.",
            "Verify the SES_FROM_EMAIL address or its domain in Amazon SES, in the region DocRouter sends from "
            "(and request production access to leave the SES sandbox).",
        )
    return None
