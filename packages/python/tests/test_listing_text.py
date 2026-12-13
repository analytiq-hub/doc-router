"""AWS Marketplace listing text (deploy/ami/listing/*.md): each field within the Seller Guide's limit."""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.ci

LISTING_DIR = Path(__file__).resolve().parents[3] / "deploy" / "ami" / "listing"
LIMITS = {
    "release-notes": 30000,
    "ami-usage": 4000,
    "cfn-title": 72,
    "cfn-short": 1000,
    "cfn-long": 3000,
    "cfn-usage": 4000,
}
FIELD = re.compile(r"<!-- field: ([a-z-]+) -->\n```text\n(.*?)\n```\n<!-- end -->", re.DOTALL)


def fields(path: Path) -> dict[str, str]:
    """The text to paste for each field (the content of its ```text block)."""
    return dict(FIELD.findall(path.read_text()))


@pytest.mark.parametrize("path", sorted(LISTING_DIR.glob("*.md")), ids=lambda p: p.name)
def test_listing_fields_within_limits(path):
    found = fields(path)
    assert set(found) == set(LIMITS), f"fields in {path.name}: {sorted(found)}"
    for name, text in found.items():
        assert len(text) <= LIMITS[name], f"{name}: {len(text)} > {LIMITS[name]} characters"
    # Buyers see the first 188 characters of the short description without "show more".
    assert len(found["cfn-short"]) <= 188, f"cfn-short: {len(found['cfn-short'])} > 188 characters"
