"""Architecture diagram of the CloudFormation delivery option (AWS Marketplace listing), 1560x878 px.

Uses the AWS Architecture Icons (the npm package aws-icons, a copy of the official SVG set):

    mkdir /tmp/awsicons && cd /tmp/awsicons && npm pack aws-icons@3.3.0 && tar -xzf aws-icons-3.3.0.tgz
    python deploy/ami/cloudformation/diagram/make_diagram.py /tmp/awsicons/package/icons

writes architecture.svg here (self-contained: the icons are inlined); render it to architecture.png at
1560x878 (e.g. a browser screenshot of the SVG at that size).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

W, H = 1560, 878
FONT = "Helvetica, Arial, sans-serif"
INK = "#232F3E"
GREY = "#545B64"


class Diagram:
    def __init__(self, icons: Path):
        self.icons = icons
        self.parts: list[str] = []

    def icon(self, path: str, x: float, y: float, size: float) -> None:
        svg = (self.icons / path).read_text()
        svg = re.sub(r"<\?xml[^>]*>", "", svg).strip()
        svg = svg.replace("<svg ", f'<svg x="{x}" y="{y}" width="{size}" height="{size}" ', 1)
        self.parts.append(svg)

    def text(self, x, y, lines, size=15, weight="normal", anchor="start", fill=INK) -> None:
        if isinstance(lines, str):
            lines = [lines]
        for i, line in enumerate(lines):
            w = weight if i == 0 else "normal"
            self.parts.append(
                f'<text x="{x}" y="{y + i * (size + 5)}" font-family="{FONT}" font-size="{size}" '
                f'font-weight="{w}" text-anchor="{anchor}" fill="{fill}">{escape(line)}</text>'
            )

    def group(self, x, y, w, h, color, label, icon=None, dashed=False, fill="none") -> None:
        dash = ' stroke-dasharray="6 4"' if dashed else ""
        self.parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{color}" stroke-width="2"{dash}/>'
        )
        if icon:
            self.icon(icon, x, y, 32)
            self.text(x + 40, y + 21, label, size=15, fill=INK)
        else:
            self.text(x + 12, y + 22, label, size=14, fill=color)

    def label(self, x, y, text, size=13, anchor="middle", fill=GREY) -> None:
        """A short label on a white background (over lines and borders)."""
        w = len(text) * size * 0.56 + 8
        left = x - w / 2 if anchor == "middle" else (x - w if anchor == "end" else x - 4)
        self.parts.append(f'<rect x="{left:.0f}" y="{y - size}" width="{w:.0f}" height="{size + 6}" fill="#ffffff"/>')
        self.text(x, y, text, size=size, anchor=anchor, fill=fill)

    def arrow(self, x1, y1, x2, y2, label=None, lx=None, ly=None, dashed=False) -> None:
        dash = ' stroke-dasharray="6 4"' if dashed else ""
        self.parts.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{GREY}" stroke-width="2"{dash} marker-end="url(#arrow)"/>'
        )
        if label:
            self.label(lx if lx is not None else (x1 + x2) / 2, ly if ly is not None else (y1 + y2) / 2 - 8, label)

    def svg(self) -> str:
        defs = (
            '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" '
            f'orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="{GREY}"/></marker></defs>'
        )
        body = "\n".join(self.parts)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">\n'
            f'{defs}\n<rect width="{W}" height="{H}" fill="#ffffff"/>\n{body}\n</svg>\n'
        )


def build(icons: Path) -> str:
    d = Diagram(icons)
    d.text(40, 46, "DocRouter Community Edition on AWS (AMI with CloudFormation)", size=24, weight="bold")

    # Outside AWS: users and administrators.
    d.icon("resource/Users.svg", 100, 300, 64)
    d.text(132, 390, ["Users", "web browser"], size=15, weight="bold", anchor="middle")
    d.icon("resource/User.svg", 100, 560, 64)
    d.text(132, 650, ["Administrators", "SSH (backups, upgrades)"], size=15, weight="bold", anchor="middle")

    # AWS Cloud > Region.
    d.group(290, 76, 1240, 778, INK, "AWS Cloud", icon="architecture-group/AWSCloud.svg")
    d.group(316, 124, 1190, 708, "#00A4A6", "Region (the stack's Region)", icon="architecture-group/Region.svg",
            dashed=True)

    # The stack.
    d.icon("architecture-service/AWSCloudFormation.svg", 352, 172, 44)
    d.text(408, 190, ["AWS CloudFormation stack",
                      "creates the VPC, security group, IAM role, S3 bucket and instance"], size=14, weight="bold")

    # VPC > public subnet > security group > instance.
    d.group(352, 240, 740, 566, "#8C4FFF", "VPC (new, 10.42.0.0/16; or an existing VPC)",
            icon="architecture-group/VirtualprivatecloudVPC.svg")
    d.icon("resource/AmazonVPCInternetGateway.svg", 328, 466, 48)
    d.label(352, 534, "Internet gateway", fill=INK)
    d.group(424, 296, 640, 482, "#7AA116", "Public subnet", icon="architecture-group/Publicsubnet.svg",
            fill="#F2F6E8")
    d.group(456, 352, 580, 400, "#DD344C",
            "Security group: 443 and 80 from AllowedCidr, 22 from SshCidr", dashed=True, fill="#ffffff")

    d.icon("architecture-service/AmazonEC2.svg", 490, 400, 64)
    d.text(570, 418, ["Amazon EC2 instance (DocRouter AMI)",
                      "nginx (HTTPS), app, workers and MongoDB in Docker",
                      "IMDSv2, termination protection"], size=14, weight="bold")
    d.icon("resource/AmazonElasticBlockStoreVolumegp3.svg", 498, 520, 48)
    d.text(570, 538, ["Encrypted gp3 root disk",
                      "database and documents (DiskSizeGiB, default 100)"], size=14, weight="bold")
    d.icon("resource/AWSIdentityAccessManagementRole.svg", 498, 626, 48)
    d.text(570, 644, ["IAM role and instance profile",
                      "least privilege: Textract, the bucket, Bedrock (SES, KMS)"], size=14, weight="bold")

    # AWS services the instance calls with its role.
    sx, lx = 1176, 1244
    rows = {"s3": 362, "textract": 476, "bedrock": 572, "ses": 676, "kms": 760}
    d.icon("architecture-service/AmazonSimpleStorageService.svg", sx, rows["s3"], 56)
    d.text(lx, rows["s3"] + 18, ["Amazon S3 bucket", "Textract staging (textract/tmp/)",
                                 "SSE-S3 or KMS; no public access"], size=14, weight="bold")
    d.icon("architecture-service/AmazonTextract.svg", sx, rows["textract"], 56)
    d.text(lx, rows["textract"] + 18, ["Amazon Textract", "OCR in the bucket's Region"], size=14, weight="bold")
    d.icon("architecture-service/AmazonBedrock.svg", sx, rows["bedrock"], 56)
    d.text(lx, rows["bedrock"] + 18, ["Amazon Bedrock", "LLM extraction", "global or geo inference profiles"],
           size=14, weight="bold")
    d.icon("architecture-service/AmazonSimpleEmailService.svg", sx, rows["ses"], 56)
    d.text(lx, rows["ses"] + 18, ["Amazon SES (optional)", "email"], size=14, weight="bold")
    d.icon("architecture-service/AWSKeyManagementService.svg", sx, rows["kms"], 56)
    d.text(lx, rows["kms"] + 18, ["AWS KMS key (optional)", "bucket and disk encryption"], size=14, weight="bold")

    # Flows.
    d.arrow(170, 334, 326, 478)
    d.label(214, 360, "HTTPS 443")
    d.arrow(170, 592, 326, 504)
    d.label(222, 572, "SSH 22")
    d.arrow(378, 490, 486, 436)
    for key in ("s3", "textract", "bedrock", "ses"):
        y = rows[key] + 28
        d.arrow(1036, y, 1170, y)
    d.label(1132, rows["s3"] + 18, "IAM role")
    d.arrow(1204, rows["textract"] - 2, 1204, rows["s3"] + 60, dashed=True)
    d.label(1216, rows["s3"] + 90, "reads the staged file", anchor="start")
    return d.svg()


if __name__ == "__main__":
    icons_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/awsicons/package/icons")
    out = Path(__file__).with_name("architecture.svg")
    out.write_text(build(icons_dir))
    print(f"wrote {out}")
