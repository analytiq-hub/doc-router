# DocRouter Community Edition AMI

Files for the AWS Marketplace AMI (plan: `docs/aws_marketplace_ami_plan.md`, Phases 2–4). The AMI runs
the unchanged `deploy/compose/docker-compose.embedded.yml` with an overlay, on one EC2 instance.

## Layout

| Path | Purpose |
|---|---|
| `files/` | Installed into `/opt/docrouter/` on the instance (through the release bundle) |
| `build-bundle.sh` | Builds `docrouter-ami-bundle-<version>.tar.gz` (+ `.sha256`): the exact contents of `/opt/docrouter` |
| `test/local-test.sh` | Runs first boot, the stack and post-start locally on Docker and checks the result |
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
deploy/ami/test/local-test.sh --build     # build images from this checkout, then test
deploy/ami/test/local-test.sh             # reuse the ami-local images
deploy/ami/test/local-test.sh --keep      # leave the stack running on https://localhost:8443
```

It needs Docker and about 5 GB of free memory in the Docker VM. Backup / restore / upgrade need the
instance (host `mongodump`, systemd) and are covered by the Phase 4 checklist.

## Release bundle

`deploy/ami/build-bundle.sh <version>` → `dist/docrouter-ami-bundle-<version>.tar.gz`. The release
workflow attaches it to the GitHub release; the Packer build installs it and `docrouter-upgrade`
downloads it, so the AMI and in-place upgrades install identical files.
