# DocRouter Community Edition AMI

Files for the AWS Marketplace AMI (plan: `docs/aws_marketplace_ami_plan.md`, Phases 2–4). The AMI runs
the unchanged `deploy/compose/docker-compose.embedded.yml` with an overlay, on one EC2 instance.

## Layout

| Path | Purpose |
|---|---|
| `files/` | Installed into `/opt/docrouter/` on the instance (through the release bundle) |
| `build-bundle.sh` | Builds `docrouter-ami-bundle-<version>.tar.gz` (+ `.sha256`): the exact contents of `/opt/docrouter` |
| `docrouter.pkr.hcl` | Packer template: Ubuntu 24.04 build instance in `us-east-1` → `install.sh` → `cleanup.sh` → AMI `docrouter-ce-<version>-<timestamp>` |
| `install.sh` | OS updates, Docker + Compose (Docker's apt repo), MongoDB Database Tools, the bundle into `/opt/docrouter`, images pre-pulled (`IMAGES.lock`), units enabled but not started |
| `cleanup.sh` | Removes `/etc/docrouter`, containers, volumes, SSH keys, machine-id, cloud-init state and logs; fails if any remain |
| `test/local-test.sh` | Runs first boot, the stack and post-start locally on Docker and checks the result |
| `test/install-test.sh` | Runs `install.sh` + `cleanup.sh` in a systemd Ubuntu 24.04 container and checks the result |
| `cloudformation/docrouter.yaml` | "AMI with CloudFormation" delivery: new VPC (or an existing one), S3 bucket (SSE-S3 or KMS, 1-day lifecycle on `textract/tmp/`), IAM role with `iam/docrouter-instance-policy.json`, security group (443/80 from `AllowedCidr`, 22 from `SshCidr`), the instance (encrypted disk, termination protection); writes the bucket, Bedrock scope and SES sender to `override.env`. `cfn-lint` clean; `tests/test_cloudformation_template.py` |
| `test/cfn-test.sh` | Launches the CloudFormation template in the test account (any region, optionally with a KMS key): checks the stack, the instance role through Check AWS setup, an update that keeps the instance, and that a disk size change would replace it; then deletes it. `make tests-aws-cfn AMI=ami-... [REGION=...] [KMS=1]` |
| `test/disk-grow-test.sh` | Runs `docrouter-disk-grow` on enlarged loop-device disks (ext4, XFS) in a privileged container |
| `test/check-nginx-sync.sh` | Fails when `files/nginx.ami.conf` drifts from `deploy/compose/nginx.conf` |

On the instance:

| File | Role |
|---|---|
| `docrouter.service` | systemd unit: `firstboot.sh`, then `docker compose ... up -d --pull never`, then `post-start.sh` |
| `firstboot.sh` | Every boot. Once per instance: `/etc/docrouter/secrets.env` (ENV, APP_SECRET, admin bootstrap password = instance ID, MongoDB passwords) and a self-signed certificate. Every boot: rebuilds `.env` (PUBLIC_URL from the public address unless the buyer set it in `override.env`); the public DNS name and IP are also allowed browser origins (`CORS_ORIGINS_EXTRA`, added to the buyer's) and are both in the self-signed certificate |
| `post-start.sh` | Once the admin user exists, drops ADMIN_PASSWORD from `.env` and the containers |
| `docker-compose.ami.yml` | Overlay: nginx on 80/443 with TLS, no published backend port, no fallback to development defaults, admin must change the password at first sign-in, no build sections |
| `nginx.ami.conf` | 80 → 443; the location blocks of `deploy/compose/nginx.conf` with `X-Forwarded-Proto https` |
| `docrouter-backup` | Database dump (host `mongodump`) + `secrets.env`, `override.env`, `tls/`, `IMAGE_TAG` → `/var/backups/docrouter/docrouter-<UTC>.tar` |
| `docrouter-backup.{service,timer}` | Daily backup, keeps 7 |
| `docrouter-restore <tar>` | Restores onto this or a fresh instance: app identity (ENV, APP_SECRET) from the backup, this instance's MongoDB passwords, then `mongorestore --drop` |
| `docrouter-upgrade <version>` | Downloads and verifies the release bundle, backs up, pulls the images, then stops, installs and starts |
| `docrouter-disk-grow` | After the root volume was enlarged (EC2 console, Volumes, Modify volume): grows the partition (`growpart`) and filesystem (`resize2fs` / `xfs_growfs`) online; does nothing if there is no free space. No AWS calls |

The overlay sets `DEPLOYMENT_MODE=aws-marketplace` (a fixed value, not from `.env`): every
organization is Enterprise, SPU usage is not limited by credits (it is still recorded), there are
no plans or credit purchases, and the Billing page says usage is billed through AWS Marketplace.
Startup converts any other organization type to Enterprise (for example after restoring a backup
from another install).

**AWS services (Textract OCR, Bedrock, Amazon SES):** attach an IAM role to the instance and, in
System → AWS, enter only the S3 bucket (Textract stages its input there under `textract/tmp/`).
DocRouter uses the instance role through IMDSv2 (the AMI's hop limit of 2 lets containers reach
it); no keys are stored. The role's permissions: [`iam/docrouter-instance-policy.json`](iam/) (Textract,
the bucket's `textract/tmp/`, Bedrock; KMS and SES additions in [`iam/README.md`](iam/README.md)). IAM user
access keys still work as an alternative. System → AWS → **Check AWS setup** checks credentials, bucket,
Textract and SES, and says what is missing. S3 and Textract run in the bucket's region; SES and Bedrock in
the instance's region unless set otherwise in System → AWS.

**Bucket policies that require encryption headers:** `AWS_S3_SSE=aws:kms` (or `AES256`) and optionally
`AWS_S3_SSE_KMS_KEY_ID=<key ID or ARN>` in `override.env`. A bucket with default encryption (including
SSE-KMS with your key) needs neither.

The buyer's settings go in `/etc/docrouter/override.env` (for example `PUBLIC_URL=https://docs.example.com`
or LLM keys); it can never change ENV, APP_SECRET, the admin bootstrap values or the MongoDB passwords.
A real certificate replaces `/etc/docrouter/tls/{cert,key}.pem`.

## Local test

```bash
make tests-ami                            # all three checks below
deploy/ami/test/local-test.sh --build     # build images from this checkout, then test
deploy/ami/test/local-test.sh             # reuse the ami-local images
deploy/ami/test/local-test.sh --keep      # leave the stack running on https://localhost:8443
deploy/ami/test/install-test.sh [vX.Y.Z]  # Packer provisioners against published images (default v47.0.2)
deploy/ami/test/disk-grow-test.sh         # docrouter-disk-grow on loop devices (~1 min)
```

On AWS, `test/instance-test.sh` launches an AMI in the test account and runs the scriptable Phase 4
checks over HTTPS and SSH (`up <ami-id>`, `check`, `ssh`, `down`; profile `analytiq-test-admin`):

```bash
deploy/ami/test/instance-test.sh up ami-0123456789abcdef0   # m6i.xlarge; SSH/HTTP(S) only from your IP
deploy/ami/test/instance-test.sh check                      # ~10 min, includes backup/restore, disk grow (+2 GiB) and stop/start
ADMIN_PW='new password' deploy/ami/test/instance-test.sh check   # after changing the admin password
deploy/ami/test/instance-test.sh down                       # terminate, delete key pair and security group
```

It needs Docker and about 5 GB of free memory in the Docker VM. Backup / restore / upgrade need the
instance (host `mongodump`, systemd) and are covered by the Phase 4 checklist.

## Release bundle

`deploy/ami/build-bundle.sh <version>` → `dist/docrouter-ami-bundle-<version>.tar.gz` (+ `.sha256`).
For every release tag, the release workflow's `ami-bundle` job (after the images are pushed) builds it
from the tagged commit, creates the GitHub release if needed and attaches both files. The Packer build
installs it and `docrouter-upgrade` downloads it, so an AMI and an in-place upgrade to the same
version install identical files.

Releases tagged before that job reached `main` (v53.0.6 and earlier) have no bundle; their tagged
commits do not contain `deploy/ami/` either.

## Releasing an AMI (runbook)

Not every release becomes a Marketplace version: pick the releases worth it and build them by hand.

### Prerequisites (once)

- Packer: `brew tap hashicorp/tap && brew install hashicorp/tap/packer`, or the zip from
  <https://releases.hashicorp.com/packer/> (check it against `SHA256SUMS`) into `~/.local/bin`.
- `analytiq-terraform` checked out next to this repository. Its
  `applications/docrouter-marketplace/marketplace/` holds the AMI ingestion role (already applied;
  `terraform output ami_ingestion_role_arn`) and `ami.pkrvars.hcl` (region, subnet, the test account
  the AMI is shared with). Override the path with `AMI_VARS=`.
- AWS SSO access to the seller account (532494506947) through the profile `analytiq-marketplace-admin`
  (override with `AMI_AWS_PROFILE=`), and to the test account (930338548263).

### 1. Release

Tag `vX.Y.Z` on `main` and wait for the Release workflow: `tests` → `build-push` (images on GHCR,
which must stay public) → `ami-bundle` (bundle on the GitHub release).

### 2. Build (seller account, ~15 min)

```bash
aws sso login --profile analytiq-marketplace-admin
make ami VERSION=vX.Y.Z
```

`make ami` downloads the bundle from the GitHub release and checks its SHA-256, runs
`packer validate`, then `packer build`: a temporary `t3.large` in `us-east-1` runs `install.sh` and
`cleanup.sh`, and the result is registered as `docrouter-ce-vX.Y.Z-<timestamp>`, shared with the
test account. Outputs in `deploy/ami/dist/`: `packer-manifest.json` (AMI ID) and
`IMAGES-vX.Y.Z.lock` (images by digest; Docker, Compose and tools versions).

`AMI_BUNDLE=local` builds the bundle from this checkout instead. Use it only to try out changes to
`deploy/ami/` or for practice builds: the AMI then holds files that no release published, under that
release's version. Never submit such an AMI as a public version.

### 3. Test (test account)

Launch the AMI from EC2 → AMIs → Private images in the test account: `t3.xlarge` or `m6i.xlarge`,
a security group with 443 and 80 (and 22 from your IP), a key pair. Open `https://<public DNS>/`,
accept the self-signed certificate, sign in as `admin` with the instance ID as the password and set
a new one. `test/instance-test.sh up <ami-id>` and `check` do the launch and the scriptable checks.
Then work through the **Phase 4 checklist** in `docs/aws_marketplace_ami_plan.md` (image
hygiene, first boot, ports, stop/start, security checks, backup/restore, upgrade from the previous
version, load). Terminate the instances afterwards.

### 4. Submit (AWS Marketplace Management Portal, seller account)

Product **DocRouter Community Edition** → Versions → **Add new version** (for the first version, the
AMI step of the product creation):

| Field | Value |
|---|---|
| Version title | `vX.Y.Z` (permanent) |
| AMI ID | from `dist/packer-manifest.json` |
| IAM access role ARN | `arn:aws:iam::532494506947:role/DocRouterMarketplaceAmiIngestion` |
| OS user name / scanning port | `ubuntu` / `22` |
| Usage instructions | open `https://<public DNS>/`, sign in as `admin` with the instance ID, change the password |
| Security group | 443, 80, 22 |

Marketplace copies the AMI with the role, scans it (vulnerabilities, keys, password and root login,
no encryption) and copies it to every listed region; the product code is attached there. A failed
scan comes back with a report: fix, rebuild, resubmit. The first version goes **Limited** (seller
and allow-listed accounts): subscribe from the test account and launch through the Marketplace page
to check the buyer flow and billing, then request **Public** (AWS review, days to two weeks).

### 5. After a version is live

- New buyers get the new version; running instances do not change until their owner runs
  `sudo docrouter-upgrade vX.Y.Z` (backup, pull, install, start; rollback with the previous version
  and `docrouter-restore`). Upgrades work to any later release, with or without its own AMI, because
  every release carries a bundle.
- Restrict old versions in the portal so new buyers cannot pick them; running instances keep working.
- Seller account, `us-east-1`: deregister AMIs that are no longer needed and delete their snapshots
  (~$1.50 / month each). AMIs from practice builds can go right away.

Pinned third-party images (bump deliberately, one release at a time): `nginx:1.30.8-alpine`
(`files/docker-compose.ami.yml`); `mongodb/mongodb-community-server:8.3.17-ubi9-slim`,
`mongodb/mongodb-community-search:1.79.1` and `alpine:3.20` (`deploy/compose/docker-compose.embedded.yml`).
