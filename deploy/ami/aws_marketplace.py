#!/usr/bin/env python3
"""AWS Marketplace releases of this repository's product: one command per step, each safe to rerun.

    aws-marketplace check    vX.Y.Z   read-only preflight: tag, text, AMI, artifacts, what is live
    aws-marketplace build    vX.Y.Z   images and AMI (skipped when the version's AMI exists)
    aws-marketplace upload   vX.Y.Z   template and diagram from the tag (skipped when uploaded)
    aws-marketplace diff     vX.Y.Z   this version's text against the live version's, field by field
    aws-marketplace validate vX.Y.Z   AWS validates the change set; no version is added
    aws-marketplace submit   vX.Y.Z   add the version (asks; skipped when added or in progress)
    aws-marketplace release  vX.Y.Z   check, build, (stack tests), upload, diff, submit
    aws-marketplace restrict vX.Y.Z   hide an old version from new buyers (skipped when hidden)
    aws-marketplace status            the product's versions and change sets in progress

Run as `uv run aws-marketplace ...` (DocRouter Delta) or
`make aws-marketplace-<step> VERSION=vX.Y.Z` (DocRouter Community Edition). The same file in both
repositories: the product comes from
deploy/ami/listing.md (its front matter: the product, the artifacts folder, the template, the AMI
name, the build command; its field blocks: the delivery options' text). The only text written per
release is the version's section of deploy/ami/release-notes.md. Everything else is derived: the AMI
(the seller account's AMI named for the version), the template and diagram links (the version's
folder in the listing artifacts bucket), the fixed values below.

Sources of truth: the template and diagram come from the release tag (what the stack tests ran); the
text from listing.md and release-notes.md as on origin/main (text can be corrected without a new
build; submit refuses text that is not committed and pushed, and names the commit in the change set:
"Add version vX.Y.Z text <commit>").

Every step first finds out what is already done (the AMI exists, the upload matches, the version is
on the product, a change set for it is in progress) and does only what is left. Steps that change
something in AWS ask first (--yes skips the question). AWS profile: AMI_AWS_PROFILE (default
analytiq-marketplace-admin), the seller account. Standard library only; calls git and the aws CLI.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

SELLER_ACCOUNT = "532494506947"
# The listing artifacts bucket: analytiq-terraform/applications/marketplace.
BUCKET = f"docrouter-marketplace-artifacts-{SELLER_ACCOUNT}"
BUCKET_URL = f"https://{BUCKET}.s3.amazonaws.com"
ACCESS_ROLE = f"arn:aws:iam::{SELLER_ACCOUNT}:role/DocRouterMarketplaceAmiIngestion"
OS = {
    "OperatingSystemName": "UBUNTU",
    "OperatingSystemVersion": "24.04 LTS",
    "UserName": "ubuntu",
    "ScanningPort": 22,
}
MAIN = "origin/main"

ROOT = Path(__file__).resolve().parent.parent.parent
LISTING = ROOT / "deploy/ami/listing.md"
NOTES = ROOT / "deploy/ami/release-notes.md"
MANIFEST = ROOT / "deploy/ami/dist/packer-manifest.json"

# The Seller Guide's limits. Buyers see the first 188 characters of the short description
# without "show more", the limit kept for it here.
LIMITS = {
    "release-notes": 30000,
    "ami-usage": 4000,
    "cfn-title": 72,
    "cfn-short": 188,
    "cfn-long": 3000,
    "cfn-usage": 4000,
}
LISTING_FIELDS = {
    "cfn-title",
    "cfn-short",
    "cfn-long",
    "cfn-usage",
}  # plus ami-usage: a standalone AMI option
SETTINGS = {
    "product",
    "product-id",
    "artifacts-folder",
    "template",
    "diagram",
    "ami-name",
    "instance-type",
    "build",
}
FIELD = re.compile(r"<!-- field: ([a-z-]+) -->\n```text\n(.*?)\n```\n<!-- end -->", re.S)
VERSION = re.compile(r"v\d+\.\d+\.\d+")
IN_PROGRESS = ("PREPARING", "APPLYING")


class Fail(Exception):
    pass


# --- Listing text --------------------------------------------------------------------------------


def load_listing(path: Path = LISTING) -> tuple[dict[str, str], dict[str, str]]:
    """(settings from the front matter, the field blocks)."""
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    front = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not front:
        raise Fail(f"{path.name}: no front matter")
    settings = {
        k.strip(): v.strip()
        for k, _, v in (line.partition(":") for line in front.group(1).splitlines())
        if k.strip() and not k.lstrip().startswith("#")
    }
    if missing := SETTINGS - settings.keys():
        raise Fail(f"{path.name}: no setting {', '.join(sorted(missing))}")
    fields = dict(FIELD.findall(text))
    if missing := LISTING_FIELDS - fields.keys():
        raise Fail(f"{path.name}: no field {', '.join(sorted(missing))}")
    if extra := fields.keys() - LISTING_FIELDS - {"ami-usage"}:
        raise Fail(f"{path.name}: unknown field {', '.join(sorted(extra))}")
    return settings, fields


def load_notes(path: Path = NOTES) -> dict[str, str]:
    """Each version's release notes, newest first: the text under its `## vX.Y.Z` heading."""
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    parts = re.split(rf"^## ({VERSION.pattern})[ \t]*$", text, flags=re.M)
    notes = {v: body.strip() for v, body in zip(parts[1::2], parts[2::2], strict=True)}
    if len(notes) != len(parts[1::2]):
        raise Fail(f"{path.name}: a version appears twice")
    return notes


def text_problems(fields: dict[str, str], notes: dict[str, str]) -> list[str]:
    problems = [
        f"{name}: {len(t)} characters, more than {LIMITS[name]}"
        for name, t in fields.items()
        if len(t) > LIMITS[name]
    ]
    for v, t in notes.items():
        if not t:
            problems.append(f"release notes {v}: empty")
        elif len(t) > LIMITS["release-notes"]:
            problems.append(
                f"release notes {v}: {len(t)} characters, more than {LIMITS['release-notes']}"
            )
    keys = [tuple(map(int, v[1:].split("."))) for v in notes]
    if keys != sorted(keys, reverse=True):
        problems.append("release notes: not newest first")
    return problems


def change_set(
    settings: dict[str, str],
    fields: dict[str, str],
    version: str,
    notes: str,
    ami: str,
    template_url: str,
    diagram_url: str,
) -> list[dict]:
    """The AddDeliveryOptions change set the portal's "Add new version" form sends."""
    source = {"AmiId": ami, "AccessRoleArn": ACCESS_ROLE, **OS}
    itype = settings["instance-type"]
    options = []
    if "ami-usage" in fields:
        options.append(
            {
                "Details": {
                    "AmiDeliveryOptionDetails": {
                        "AmiSource": source,
                        "UsageInstructions": fields["ami-usage"],
                        "RecommendedInstanceType": itype,
                        "SecurityGroups": [
                            {
                                "IpProtocol": "tcp",
                                "IpRanges": ["0.0.0.0/0"],
                                "FromPort": p,
                                "ToPort": p,
                            }
                            for p in (443, 80, 22)
                        ],
                        "AccessEndpointUrl": {
                            "Protocol": "https",
                            "Port": 443,
                            "RelativePath": "index.html",
                        },
                    }
                }
            }
        )
    options.append(
        {
            "DeliveryOptionTitle": fields["cfn-title"],
            "Details": {
                "DeploymentTemplateDeliveryOptionDetails": {
                    "TemplateSources": [{"ParameterName": "ImageId", "AmiSource": source}],
                    "Template": template_url,
                    "ArchitectureDiagram": diagram_url,
                    "ShortDescription": fields["cfn-short"],
                    "LongDescription": fields["cfn-long"],
                    "UsageInstructions": fields["cfn-usage"],
                    "RecommendedInstanceType": itype,
                }
            },
        }
    )
    return [
        {
            "ChangeType": "AddDeliveryOptions",
            "Entity": {"Type": "AmiProduct@1.0", "Identifier": settings["product-id"]},
            "DetailsDocument": {
                "Version": {"VersionTitle": version, "ReleaseNotes": notes},
                "DeliveryOptions": options,
            },
        }
    ]


def live_fields(version: dict) -> tuple[dict[str, str], str | None]:
    """A live version's text, by the listing's field names, and its AMI."""
    fields = {}
    for opt in version.get("DeliveryOptions") or []:
        usage = (opt.get("Instructions") or {}).get("Usage") or ""
        if opt.get("Type") == "CloudFormationTemplate":
            fields |= {
                "cfn-title": opt.get("Title") or "",
                "cfn-short": opt.get("ShortDescription") or "",
                "cfn-long": opt.get("LongDescription") or "",
                "cfn-usage": usage,
            }
        elif opt.get("Type") == "AmazonMachineImage":
            fields["ami-usage"] = usage
    ami = next(
        (
            s.get("Image")
            for s in version.get("Sources") or []
            if s.get("Type") == "AmazonMachineImage"
        ),
        None,
    )
    return fields, ami


# --- git, aws, http ------------------------------------------------------------------------------


def run(*cmd: str, check: bool = True) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    if check and r.returncode:
        raise Fail(
            f"{' '.join(cmd[:3])}: "
            f"{(r.stderr or r.stdout).strip().splitlines()[-1:] or r.returncode}"
        )
    return r.stdout


def git_bytes(rev: str, path: str) -> bytes:
    r = subprocess.run(["git", "show", f"{rev}:{path}"], capture_output=True, cwd=ROOT)
    if r.returncode:
        raise Fail(f"{path} is not in {rev}")
    return r.stdout


def aws_env() -> dict[str, str]:
    return {
        **os.environ,
        "AWS_PROFILE": os.environ.get("AMI_AWS_PROFILE", "analytiq-marketplace-admin"),
        "AWS_REGION": "us-east-1",
        "AWS_PAGER": "",
    }


def aws(*args: str) -> dict:
    r = subprocess.run(
        ["aws", *args, "--output", "json"], capture_output=True, text=True, env=aws_env()
    )
    if r.returncode:
        err = (r.stderr.strip().splitlines() or [str(r.returncode)])[-1]
        if "token" in r.stderr.lower() or "sso" in r.stderr.lower():
            err += f" (aws sso login --profile {aws_env()['AWS_PROFILE']})"
        raise Fail(f"aws {args[0]} {args[1]}: {err}")
    return json.loads(r.stdout or "{}")


def seller_session() -> None:
    account = aws("sts", "get-caller-identity")["Account"]
    if account != SELLER_ACCOUNT:
        raise Fail(
            f"profile {aws_env()['AWS_PROFILE']} is account {account}, "
            f"not the seller account {SELLER_ACCOUNT}"
        )


def fetch(url: str) -> bytes | None:
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):  # S3 answers 403 for a missing key without list access
            return None
        raise Fail(f"{url}: HTTP {e.code}") from e
    except OSError as e:
        raise Fail(f"{url}: {e}") from e


def ask(question: str, yes: bool) -> None:
    if yes:
        return
    if not sys.stdin.isatty():
        raise Fail(f"{question} Not asked (no terminal): rerun with --yes")
    if input(f"{question} [y/N] ").strip().lower() != "y":
        raise Fail("stopped")


# --- The release ---------------------------------------------------------------------------------


class Release:
    def __init__(self, version: str, ami: str | None = None, yes: bool = False, wait: bool = True):
        if not VERSION.fullmatch(version):
            raise Fail(f"bad version '{version}' (vX.Y.Z)")
        self.version, self.ami_arg, self.yes, self.wait = version, ami, yes, wait
        self.settings, self.fields = load_listing()
        self.notes = load_notes()
        self.folder_url = f"{BUCKET_URL}/{self.settings['artifacts-folder']}/{version}"
        self.artifacts = [  # (path in the repository, published name)
            (self.settings["template"], Path(self.settings["template"]).name),
            (self.settings["diagram"], "architecture.png"),
        ]
        self._product = None

    # facts

    @property
    def product(self) -> dict:
        if self._product is None:
            doc = aws(
                "marketplace-catalog",
                "describe-entity",
                "--catalog",
                "AWSMarketplace",
                "--entity-id",
                self.settings["product-id"],
            )
            self._product = doc.get("DetailsDocument") or json.loads(doc["Details"])
        return self._product

    def versions(self) -> list[dict]:
        return sorted(self.product.get("Versions") or [], key=lambda v: v.get("CreationDate") or "")

    def live(self, title: str | None = None) -> dict | None:
        title = title or self.version
        return next((v for v in self.versions() if v.get("VersionTitle") == title), None)

    def change_sets(self) -> list[dict]:
        """The product's change sets, oldest first."""
        out = aws(
            "marketplace-catalog",
            "list-change-sets",
            "--catalog",
            "AWSMarketplace",
            "--filter-list",
            json.dumps([{"Name": "EntityId", "ValueList": [self.settings["product-id"]]}]),
        )
        return sorted(out.get("ChangeSetSummaryList", []), key=lambda c: c.get("StartTime") or "")

    def change_sets_in_progress(self) -> list[dict]:
        return [c for c in self.change_sets() if c.get("Status") in IN_PROGRESS]

    def in_progress(self, prefix: str) -> dict | None:
        return next(
            (
                c
                for c in self.change_sets_in_progress()
                if re.match(rf"{re.escape(prefix)}( |$)", c.get("ChangeSetName") or "")
            ),
            None,
        )

    def tag(self) -> str:
        """The tag's commit; the tag must be on origin with the same commit."""
        local = run(
            "git",
            "rev-parse",
            "-q",
            "--verify",
            f"refs/tags/{self.version}^{{commit}}",
            check=False,
        ).strip()
        if not local:
            raise Fail(
                f"no tag {self.version} (git tag {self.version} && git push origin {self.version})"
            )
        remote = run(
            "git",
            "ls-remote",
            "origin",
            f"refs/tags/{self.version}",
            f"refs/tags/{self.version}^{{}}",
        )
        commits = dict(reversed(line.split("\t")) for line in remote.splitlines())
        if (
            commits.get(f"refs/tags/{self.version}^{{}}", commits.get(f"refs/tags/{self.version}"))
            != local
        ):
            raise Fail(
                f"tag {self.version} is not on origin, or points elsewhere "
                f"(git push origin {self.version})"
            )
        return local

    def text_commit(self) -> tuple[str, list[str]]:
        """The commit the text is taken from, and why it may not be the one on origin/main."""
        run("git", "fetch", "-q", "origin")
        files = [str(p.relative_to(ROOT)) for p in (LISTING, NOTES)]
        problems = []
        if run("git", "status", "--porcelain", "--", *files).strip():
            problems.append(f"uncommitted changes in {', '.join(files)}")
        if subprocess.run(
            ["git", "diff", "--quiet", "HEAD", MAIN, "--", *files], cwd=ROOT
        ).returncode:
            problems.append(f"{', '.join(files)} at HEAD differ from {MAIN} (push, or pull)")
        return run("git", "rev-parse", "--short", "HEAD").strip(), problems

    def release_notes(self) -> str:
        if self.version not in self.notes:
            raise Fail(f"no '## {self.version}' section in {NOTES.relative_to(ROOT)}")
        return self.notes[self.version]

    def find_ami(self) -> str | None:
        """The version's AMI in the seller account: --ami, or the one named for the version (the
        local build's when there are several)."""
        pattern = self.settings["ami-name"].format(version=self.version)
        regex = re.compile(re.escape(pattern).replace(r"\*", ".*") + "$")
        if self.ami_arg:
            images = aws("ec2", "describe-images", "--image-ids", self.ami_arg)["Images"]
            if (
                not images
                or images[0]["State"] != "available"
                or not regex.match(images[0]["Name"])
            ):
                raise Fail(f"{self.ami_arg} is not an available AMI named {pattern}")
            return self.ami_arg
        images = [
            i
            for i in aws(
                "ec2",
                "describe-images",
                "--owners",
                "self",
                "--filters",
                f"Name=name,Values={pattern}",
            )["Images"]
            if i["State"] == "available"
        ]
        ids = {i["ImageId"] for i in images}
        if len(ids) <= 1:
            return next(iter(ids), None)
        if MANIFEST.exists():
            for b in reversed(json.loads(MANIFEST.read_text())["builds"]):
                if (b.get("custom_data") or {}).get("version") == self.version:
                    ami = b["artifact_id"].split(":")[-1]
                    if ami in ids:
                        return ami
        raise Fail(f"several AMIs named {pattern}: {', '.join(sorted(ids))}; choose one with --ami")

    def artifact_state(self, tag: str) -> list[tuple[str, str, bytes, str]]:
        """Each artifact: (path, url, its bytes at the tag, uploaded | missing | different)."""
        out = []
        for path, name in self.artifacts:
            want, url = git_bytes(tag, path), f"{self.folder_url}/{name}"
            have = fetch(url)
            out.append(
                (
                    path,
                    url,
                    want,
                    "missing" if have is None else "uploaded" if have == want else "different",
                )
            )
        return out

    # steps

    def check(self) -> bool:
        """Read-only. True when the version can be submitted."""
        ok = True

        def report(good: bool, msg: str) -> None:
            nonlocal ok
            ok &= good
            print(f"{'ok ' if good else 'NO '} {msg}")

        print(f"{self.settings['product']} ({self.settings['product-id']}) {self.version}")
        if self.live():
            print(f"     {self.version} is already on the product: nothing to submit")
            return False
        try:
            tag = self.tag()
            report(True, f"tag {self.version} on origin ({tag[:7]})")
        except Fail as e:
            report(False, str(e))
            tag = None
        try:
            notes = self.release_notes()
            problems = text_problems(self.fields | {"release-notes": notes}, self.notes)
            report(not problems, "text within the limits" if not problems else "; ".join(problems))
        except Fail as e:
            report(False, str(e))
        commit, problems = self.text_commit()
        report(
            not problems,
            f"text committed and pushed ({commit})" if not problems else "; ".join(problems),
        )
        ami = self.find_ami()
        report(
            bool(ami),
            f"AMI {ami}"
            if ami
            else f"no AMI named {self.settings['ami-name'].format(version=self.version)} (build)",
        )
        if tag:
            for path, url, _, state in self.artifact_state(tag):
                report(
                    state == "uploaded",
                    f"{Path(path).name} {state}: {url}"
                    + ("" if state == "uploaded" else " (upload)"),
                )
        if cs := self.in_progress(f"Add version {self.version}"):
            print(f"     in progress: {cs['ChangeSetName']} ({cs['ChangeSetId']}, {cs['Status']})")
        return ok

    def build(self) -> str:
        if ami := self.find_ami():
            print(f"AMI {ami} exists: nothing to build")
            return ami
        self.tag()
        seller_session()
        cmd = self.settings["build"].format(version=self.version)
        ask(f"Build {self.version} ({cmd})? About 20 minutes in the seller account.", self.yes)
        if subprocess.run(["bash", "-euo", "pipefail", "-c", cmd], cwd=ROOT).returncode:
            raise Fail(f"build failed: {cmd}")
        if not (ami := self.find_ami()):
            raise Fail(
                "the build finished but there is no AMI named "
                + self.settings["ami-name"].format(version=self.version)
            )
        print(f"AMI {ami}")
        return ami

    def upload(self) -> None:
        tag = self.tag()
        todo = [a for a in self.artifact_state(tag) if a[3] != "uploaded"]
        if not todo:
            print(
                f"the template and diagram of tag {self.version} are uploaded: {self.folder_url}/"
            )
            return
        seller_session()
        with tempfile.TemporaryDirectory() as tmp:
            files = {}
            for path, url, data, state in todo:
                f = Path(tmp) / Path(path).name
                f.write_bytes(data)
                files[path] = (f, url, state)
            if template := files.get(self.settings["template"]):
                lint(template[0])
                aws(
                    "cloudformation",
                    "validate-template",
                    "--template-body",
                    f"file://{template[0]}",
                )
            if diagram := files.get(self.settings["diagram"]):
                w, h = struct.unpack(">II", diagram[0].read_bytes()[16:24])
                if (w, h) != (1560, 878):
                    raise Fail(f"{self.settings['diagram']} is {w}x{h}; Marketplace needs 1560x878")
            if any(state == "different" for _, _, state in files.values()):
                ask(f"Replace what is uploaded for {self.version} with the tag's files?", self.yes)
            for f, url, _ in files.values():
                ctype = "image/png" if f.suffix == ".png" else "application/x-yaml"
                key = url.removeprefix(BUCKET_URL + "/")
                aws(
                    "s3api",
                    "put-object",
                    "--bucket",
                    BUCKET,
                    "--key",
                    key,
                    "--body",
                    str(f),
                    "--content-type",
                    ctype,
                )
                if fetch(url) != f.read_bytes():
                    raise Fail(
                        f"{url} does not serve what was uploaded (is the bucket publicly readable?)"
                    )
                print(f"uploaded {url}")

    def diff(self) -> None:
        previous = [v for v in self.versions() if v.get("VersionTitle") != self.version]
        if not previous:
            print("no version on the product yet: everything is new")
            return
        base = previous[-1]
        have, have_ami = live_fields(base)
        print(f"{self.version} against {base['VersionTitle']} (live)")
        for name in sorted(self.fields.keys() | have.keys()):
            old, new = have.get(name), self.fields.get(name)
            if old == new:
                print(f"  {name}: unchanged")
            elif old is None or new is None:
                print(f"  {name}: {'added' if old is None else 'removed'}")
            else:
                print(f"  {name}: changed")
                for line in difflib.unified_diff(
                    old.splitlines(), new.splitlines(), lineterm="", n=0
                ):
                    if not line.startswith(("---", "+++", "@@")):
                        print(f"      {line}")
        ami = self.find_ami()
        print(f"  AMI: {have_ami} -> {ami or '(not built)'}")
        print("  release notes:")
        for line in (
            self.notes.get(self.version) or "(none: add a section to release-notes.md)"
        ).splitlines():
            print(f"      {line}")

    def submit(self, validate: bool = False) -> None:
        verb = "Validate" if validate else "Add"
        if self.live():
            print(f"{self.version} is already on the product")
            return
        if cs := self.in_progress(f"{verb} version {self.version}"):
            print(f"in progress: {cs['ChangeSetName']}")
            return self.follow(cs["ChangeSetId"])
        commit, problems = self.text_commit()
        # AWS allows letters, digits, spaces and +=.:@- in a change set name.
        name = f"{verb} version {self.version} text {commit}"
        if (
            validate
            and not problems
            and any(
                c.get("ChangeSetName") == name and c.get("Status") == "SUCCEEDED"
                for c in self.change_sets()
            )
        ):
            print(f"{name}: already validated")
            return
        tag = self.tag()
        notes = self.release_notes()
        if problems := text_problems(self.fields | {"release-notes": notes}, self.notes):
            raise Fail("; ".join(problems))
        if problems:
            if not validate:
                raise Fail("; ".join(problems))
            print(f"warning: {'; '.join(problems)}", file=sys.stderr)
        if not (ami := self.find_ami()):
            raise Fail(f"no AMI for {self.version} (build)")
        if missing := [url for _, url, _, state in self.artifact_state(tag) if state != "uploaded"]:
            raise Fail(f"not uploaded from tag {self.version}: {', '.join(missing)} (upload)")
        template_url, diagram_url = (f"{self.folder_url}/{name}" for _, name in self.artifacts)
        changes = change_set(
            self.settings, self.fields, self.version, notes, ami, template_url, diagram_url
        )
        seller_session()
        if not validate:
            ask(
                f"Add {self.version} (AMI {ami}, text {commit}) to {self.settings['product']} "
                "on AWS Marketplace?",
                self.yes,
            )
        args = [
            "marketplace-catalog",
            "start-change-set",
            "--catalog",
            "AWSMarketplace",
            "--change-set-name",
            name,
            "--change-set",
            json.dumps(changes),
        ]
        if validate:
            args += ["--intent", "VALIDATE"]
        cs_id = aws(*args)["ChangeSetId"]
        print(f"{name}: change set {cs_id}")
        self.follow(cs_id)

    def restrict(self) -> None:
        version = self.live()
        if not version:
            raise Fail(f"{self.version} is not on the product")
        ids = [
            o["Id"]
            for o in version.get("DeliveryOptions") or []
            if o.get("Visibility") != "Restricted"
        ]
        if not ids:
            print(f"{self.version} is already restricted")
            return
        if cs := self.in_progress(f"Restrict version {self.version}"):
            print(f"in progress: {cs['ChangeSetName']}")
            return self.follow(cs["ChangeSetId"])
        others = [
            v["VersionTitle"]
            for v in self.versions()
            if v is not version
            and any(o.get("Visibility") == "Public" for o in v.get("DeliveryOptions") or [])
        ]
        if not others:
            raise Fail(
                f"{self.version} is the only public version: restricting it leaves buyers nothing"
            )
        seller_session()
        ask(f"Restrict {self.version} (new buyers keep {', '.join(others)})?", self.yes)
        changes = [
            {
                "ChangeType": "RestrictDeliveryOptions",
                "Entity": {"Type": "AmiProduct@1.0", "Identifier": self.settings["product-id"]},
                "DetailsDocument": {"DeliveryOptionIds": ids},
            }
        ]
        cs_id = aws(
            "marketplace-catalog",
            "start-change-set",
            "--catalog",
            "AWSMarketplace",
            "--change-set-name",
            f"Restrict version {self.version}",
            "--change-set",
            json.dumps(changes),
        )["ChangeSetId"]
        print(f"Restrict version {self.version}: change set {cs_id}")
        self.follow(cs_id)

    def follow(self, cs_id: str) -> None:
        if not self.wait:
            print(
                "not following; later: aws-marketplace status, or "
                "aws marketplace-catalog describe-change-set "
                f"--catalog AWSMarketplace --change-set-id {cs_id}"
            )
            return
        print("following (Ctrl-C stops following; the change set goes on)")
        start, last = time.time(), None
        try:
            while True:
                cs = aws(
                    "marketplace-catalog",
                    "describe-change-set",
                    "--catalog",
                    "AWSMarketplace",
                    "--change-set-id",
                    cs_id,
                )
                if cs["Status"] != last:
                    last = cs["Status"]
                    print(
                        f"  {time.strftime('%H:%M:%S')} {last} "
                        f"({int(time.time() - start) // 60} min)",
                        flush=True,
                    )
                if last not in IN_PROGRESS:
                    break
                time.sleep(60)
        except KeyboardInterrupt:
            print(f"\nstopped following {cs_id}")
            return
        if last != "SUCCEEDED":
            lines = [cs.get("FailureDescription")] + [
                f"{e.get('ErrorCode')}: {e.get('ErrorMessage')}"
                for c in cs.get("ChangeSet", [])
                for e in c.get("ErrorDetailList") or []
            ]
            raise Fail(f"change set {cs_id} {last}\n  " + "\n  ".join(x for x in lines if x))

    def release(self, tested: bool) -> None:
        if self.live():
            print(f"{self.version} is already on the product")
            return
        self.check()
        ami = self.build()
        if not tested:
            ask(f"Did the stack tests pass with {ami} (deploy/ami/README.md)?", self.yes)
        self.upload()
        self.diff()
        self.submit()


def status(settings: dict[str, str]) -> None:
    r = Release.__new__(Release)
    r.settings, r._product = settings, None
    print(f"{settings['product']} ({settings['product-id']})")
    for v in r.versions():
        _, ami = live_fields(v)
        vis = ", ".join(
            sorted({o.get("Visibility") or "?" for o in v.get("DeliveryOptions") or []})
        )
        print(f"  {v['VersionTitle']:<10} {(v.get('CreationDate') or '')[:10]}  {ami}  {vis}")
    print("change sets (latest):")
    for cs in r.change_sets()[-5:]:
        print(
            f"  {(cs.get('StartTime') or '')[:16]}  {cs.get('Status'):<10} "
            f"{cs.get('ChangeSetName')}  ({cs['ChangeSetId']})"
        )


def lint(template: Path) -> None:
    for cmd in (["cfn-lint"], [str(Path(sys.executable).parent / "cfn-lint")], ["uvx", "cfn-lint"]):
        try:
            r = subprocess.run([*cmd, str(template)], capture_output=True, text=True)
        except FileNotFoundError:
            continue
        if r.returncode:
            raise Fail(f"cfn-lint:\n{r.stdout}{r.stderr}")
        return
    print("warning: cfn-lint not found: not linted", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("\n\n", 1)[1],
    )
    sub = ap.add_subparsers(dest="step", required=True)
    for step in ("check", "build", "upload", "diff", "validate", "submit", "release", "restrict"):
        p = sub.add_parser(step)
        p.add_argument("version")
        p.add_argument(
            "--ami", help="the AMI (default: the seller account's AMI named for the version)"
        )
        p.add_argument(
            "--yes", action="store_true", help="do not ask before changing something in AWS"
        )
        p.add_argument("--no-wait", action="store_true", help="do not follow the change set")
        if step == "release":
            p.add_argument(
                "--tested", action="store_true", help="the stack tests passed: do not ask"
            )
    sub.add_parser("status")
    a = ap.parse_args(argv)
    try:
        if a.step == "status":
            status(load_listing()[0])
            return 0
        r = Release(a.version, a.ami, a.yes, not a.no_wait)
        if a.step == "check":
            return 0 if r.check() else 1
        if a.step == "release":
            r.release(a.tested)
        elif a.step in ("validate", "submit"):
            r.submit(validate=a.step == "validate")
        else:
            getattr(r, a.step)()
        return 0
    except Fail as e:
        print(f"aws-marketplace: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
