"""AWS Marketplace listing text (deploy/ami/listing.md and release-notes.md, read by
deploy/ami/aws_marketplace.py, the same file as in doc-router-delta): the settings and fields it needs,
each within the Seller Guide's limit, and the change set it builds from them. Community Edition has two
delivery options: the standalone AMI and the AMI with CloudFormation."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("aws_marketplace", ROOT / "deploy" / "ami" / "aws_marketplace.py")
am = importlib.util.module_from_spec(spec)
spec.loader.exec_module(am)

pytestmark = pytest.mark.ci


def test_listing_and_release_notes_within_limits():
    settings, fields = am.load_listing()
    notes = am.load_notes()
    assert notes, "no release notes"
    assert set(fields) == am.LISTING_FIELDS | {"ami-usage"}  # the standalone AMI too
    assert am.text_problems(fields, notes) == []
    assert settings["product-id"] == "prod-y5v5joehhccfs"
    for key in ("template", "diagram"):
        assert (ROOT / settings[key]).exists(), settings[key]


def test_change_set_is_what_the_portal_sends():
    settings, fields = am.load_listing()
    [change] = am.change_set(settings, fields, "v9.9.9", "notes", "ami-0123456789abcdef0", "https://t", "https://d")
    assert change["ChangeType"] == "AddDeliveryOptions"
    assert change["Entity"] == {"Type": "AmiProduct@1.0", "Identifier": settings["product-id"]}
    assert change["DetailsDocument"]["Version"] == {"VersionTitle": "v9.9.9", "ReleaseNotes": "notes"}
    ami_option, option = change["DetailsDocument"]["DeliveryOptions"]
    ami = ami_option["Details"]["AmiDeliveryOptionDetails"]
    assert ami["UsageInstructions"] == fields["ami-usage"]
    assert ami["AmiSource"]["AmiId"] == "ami-0123456789abcdef0"
    assert {g["FromPort"] for g in ami["SecurityGroups"]} == {443, 80, 22}
    details = option["Details"]["DeploymentTemplateDeliveryOptionDetails"]
    assert option["DeliveryOptionTitle"] == fields["cfn-title"]
    assert details["TemplateSources"][0]["ParameterName"] == "ImageId"
    assert details["TemplateSources"][0]["AmiSource"]["AmiId"] == "ami-0123456789abcdef0"
    assert (details["Template"], details["ArchitectureDiagram"]) == ("https://t", "https://d")


def test_release_notes_sections(tmp_path):
    notes = tmp_path / "notes.md"
    notes.write_text("# intro\n\n## v1.2.0\n\n- b\n\n## v1.1.0\n\n- a\n")
    assert am.load_notes(notes) == {"v1.2.0": "- b", "v1.1.0": "- a"}
    notes.write_text("## v1.1.0\n\n- a\n\n## v1.2.0\n\n- b\n")
    assert am.text_problems({}, am.load_notes(notes)) == ["release notes: not newest first"]


def test_live_fields_map_a_live_version_to_the_listing_fields():
    version = {"Sources": [{"Type": "AmazonMachineImage", "Image": "ami-1"}],
               "DeliveryOptions": [{"Type": "CloudFormationTemplate", "Title": "T", "ShortDescription": "S",
                                    "LongDescription": "L", "Instructions": {"Usage": "U"}}]}
    assert am.live_fields(version) == ({"cfn-title": "T", "cfn-short": "S", "cfn-long": "L", "cfn-usage": "U"}, "ami-1")
