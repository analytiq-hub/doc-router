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
| `test/check-nginx-sync.sh` | Fails when `files/nginx.ami.conf` drifts from `deploy/compose/nginx.conf` |

On the instance:

| File | Role |
|---|---|
| `docrouter.service` | systemd unit: `firstboot.sh`, then `docker compose ... up -d --pull never`, then `post-start.sh` |
| `firstboot.sh` | Every boot. Once per instance: `/etc/docrouter/secrets.env` (ENV, APP_SECRET, admin bootstrap password = instance ID, MongoDB passwords) and a self-signed certificate. Every boot: rebuilds `.env` (NEXTAUTH_URL from the public address unless the buyer set it in `override.env`) |
| `post-start.sh` | Once the admin user exists, drops ADMIN_PASSWORD from `.env` and the containers |
| `docker-compose.ami.yml` | Overlay: nginx on 80/443 with TLS, no published backend port, no fallback to development defaults, admin must change the password at first sign-in, no build sections |
| `nginx.ami.conf` | 80 → 443; the location blocks of `deploy/compose/nginx.conf` with `X-Forwarded-Proto https` |
| `docrouter-backup` | Database dump (host `mongodump`) + `secrets.env`, `override.env`, `tls/`, `IMAGE_TAG` → `/var/backups/docrouter/docrouter-<UTC>.tar` |
| `docrouter-backup.{service,timer}` | Daily backup, keeps 7 |
| `docrouter-restore <tar>` | Restores onto this or a fresh instance: app identity (ENV, APP_SECRET) from the backup, this instance's MongoDB passwords, then `mongorestore --drop` |
| `docrouter-upgrade <version>` | Downloads and verifies the release bundle, backs up, pulls the images, then stops, installs and starts |

The buyer's settings go in `/etc/docrouter/override.env` (for example `NEXTAUTH_URL=https://docs.example.com`
or LLM keys); it can never change ENV, APP_SECRET, the admin bootstrap values or the MongoDB passwords.
A real certificate replaces `/etc/docrouter/tls/{cert,key}.pem`.

## Local test

```bash
make tests-ami                            # all three checks below
deploy/ami/test/local-test.sh --build     # build images from this checkout, then test
deploy/ami/test/local-test.sh             # reuse the ami-local images
deploy/ami/test/local-test.sh --keep      # leave the stack running on https://localhost:8443
deploy/ami/test/install-test.sh [vX.Y.Z]  # Packer provisioners against published images (default v47.0.2)
```

It needs Docker and about 5 GB of free memory in the Docker VM. Backup / restore / upgrade need the
instance (host `mongodump`, systemd) and are covered by the Phase 4 checklist.

## Release bundle

`deploy/ami/build-bundle.sh <version>` → `dist/docrouter-ami-bundle-<version>.tar.gz`. The release
workflow attaches it to the GitHub release; the Packer build installs it and `docrouter-upgrade`
downloads it, so the AMI and in-place upgrades install identical files.

## Building the AMI

Prerequisites (once):

- `brew tap hashicorp/tap && brew install hashicorp/tap/packer`
- The AMI ingestion role from `analytiq-terraform/applications/docrouter-marketplace/marketplace/`
  (`terraform apply`); its `ami.pkrvars.hcl` holds the region, subnet and the accounts the AMI is
  shared with. `make ami` expects that repository next to this one (override with `AMI_VARS=`) and
  uses the AWS profile `analytiq-marketplace-admin` (override with `AMI_AWS_PROFILE=`).
- The release `vX.Y.Z` has finished: images on GHCR (public) and the bundle on the GitHub release.

```bash
aws sso login --profile analytiq-marketplace-admin
make ami VERSION=v54.0.0                    # ~15 min, prints the AMI ID (profile analytiq-marketplace-admin)
make ami VERSION=v54.0.0 AMI_BUNDLE=local   # files from this checkout (testing)
```

The build writes `dist/packer-manifest.json` (AMI ID) and `dist/IMAGES-<version>.lock` (images by
digest, Docker / Compose / tools versions). Then test the AMI (plan Phase 4) and submit it as a new
version of the listing, titled with the release tag.

Pinned third-party images (bump deliberately, one release at a time): `nginx:1.30.8-alpine`
(`files/docker-compose.ami.yml`); `mongodb/mongodb-community-server:8.3.17-ubi9-slim`,
`mongodb/mongodb-community-search:1.79.1` and `alpine:3.20` (`deploy/compose/docker-compose.embedded.yml`).
