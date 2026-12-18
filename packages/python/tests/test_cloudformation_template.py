"""The CloudFormation template (deploy/ami/cloudformation/docrouter.yaml): IAM policy, bucket, user data, lint."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import analytiq_data as ad

pytestmark = pytest.mark.ci

TEMPLATE = Path(__file__).resolve().parents[3] / "deploy" / "ami" / "cloudformation" / "docrouter.yaml"


class _CfnLoader(yaml.SafeLoader):
    pass


def _tag(loader, suffix, node):
    """!Ref x -> {"Ref": x}, !Sub s -> {"Fn::Sub": s}, ... (as CloudFormation reads them)."""
    name = suffix if suffix == "Ref" else f"Fn::{suffix}"
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    return {name: value}


_CfnLoader.add_multi_constructor("!", _tag)


@pytest.fixture(scope="module")
def template() -> dict:
    return yaml.load(TEMPLATE.read_text(), Loader=_CfnLoader)


def _resolve_bucket(value):
    """{"Fn::Sub": "arn:aws:s3:::${Bucket}/*"} -> "arn:aws:s3:::BUCKET/*"; other values unchanged."""
    if isinstance(value, dict) and set(value) == {"Fn::Sub"} and isinstance(value["Fn::Sub"], str):
        return value["Fn::Sub"].replace("${Bucket}", "BUCKET")
    return value


def _role_statements(template) -> tuple[list[dict], dict[str, dict]]:
    """The always-present statements (bucket resolved), and the conditional ones by condition name."""
    role = template["Resources"]["InstanceRole"]["Properties"]
    (policy,) = role["Policies"]
    plain, conditional = [], {}
    for statement in policy["PolicyDocument"]["Statement"]:
        if "Fn::If" in statement:
            condition, when_true, _ = statement["Fn::If"]
            conditional[condition] = when_true
        else:
            plain.append({k: _resolve_bucket(v) for k, v in statement.items()})
    return plain, conditional


def test_role_policy_is_the_policy_file(template):
    plain, _ = _role_statements(template)
    assert plain == json.loads(ad.aws.POLICY_FILE.read_text())["Statement"]


def test_conditional_statements_match_the_module(template):
    _, conditional = _role_statements(template)
    full = {s["Sid"]: s for s in ad.aws.docrouter_policy(ses=True, kms_key_arn="KMS_KEY")["Statement"]}
    assert conditional["UseSes"] == full["SES"]
    kms = dict(conditional["UseKms"])
    assert kms.pop("Resource") == {"Ref": "KmsKeyArn"}
    assert kms == {k: v for k, v in full["BucketKmsKey"].items() if k != "Resource"}


def test_instance_role_trusts_ec2_only(template):
    trust = template["Resources"]["InstanceRole"]["Properties"]["AssumeRolePolicyDocument"]["Statement"]
    assert trust == [{"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}]


def test_bucket_lifecycle_only_expires_the_staging_area(template):
    rules = template["Resources"]["Bucket"]["Properties"]["LifecycleConfiguration"]["Rules"]
    expiring = [r for r in rules if "ExpirationInDays" in r]
    assert expiring == [{"Id": "textract-staging", "Status": "Enabled", "Prefix": "textract/tmp/", "ExpirationInDays": 1}]
    block = template["Resources"]["Bucket"]["Properties"]["PublicAccessBlockConfiguration"]
    assert all(block.values())


def test_instance_settings(template):
    props = template["Resources"]["Instance"]["Properties"]
    assert template["Resources"]["Instance"]["UpdateReplacePolicy"] == "Retain"
    assert props["DisableApiTermination"] is True
    assert props["ImageId"] == {"Ref": "ImageId"}  # AWS Marketplace replaces this parameter
    ebs = props["BlockDeviceMappings"][0]["Ebs"]
    assert ebs["Encrypted"] is True and ebs["VolumeSize"] == {"Ref": "DiskSizeGiB"}
    user_data = props["UserData"]["Fn::Base64"]["Fn::Sub"]
    assert user_data.startswith("#cloud-config")
    for line in ("AWS_S3_BUCKET_NAME=${Bucket}", "AWS_BEDROCK_SCOPE=${BedrockScope}", "SES_FROM_EMAIL=${SesFromEmail}"):
        assert line in user_data
    assert "/etc/docrouter/override.env" in user_data


def test_parameters_for_aws_marketplace(template):
    params = template["Parameters"]
    assert params["ImageId"]["Type"] == "AWS::EC2::Image::Id"
    for name in ("AllowedCidr", "SshCidr"):  # Marketplace review: no default CIDR, the buyer chooses
        assert "Default" not in params[name]
    assert params["InstanceType"]["Default"] == "m6i.xlarge"
    assert params["DiskSizeGiB"]["Default"] == 100
    grouped = {p for g in template["Metadata"]["AWS::CloudFormation::Interface"]["ParameterGroups"] for p in g["Parameters"]}
    assert grouped == set(params)
    for name in ("AllowedCidr", "SshCidr"):
        assert re.match(params[name]["AllowedPattern"], "203.0.113.0/24")
    assert not re.match(params["AllowedCidr"]["AllowedPattern"], "")
    assert re.match(params["SshCidr"]["AllowedPattern"], "")  # empty: no SSH rule


CFN_LINT = shutil.which("cfn-lint") or str(Path(sys.executable).parent / "cfn-lint")


@pytest.mark.skipif(not Path(CFN_LINT).exists(), reason="cfn-lint not installed (pip install cfn-lint)")
def test_cfn_lint():
    result = subprocess.run([CFN_LINT, str(TEMPLATE)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
