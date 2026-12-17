# Forja

Forja is a self-hosted Git service for game projects. Ansible deploys [Forgejo and its supporting services](stack/compose.yaml) with Docker Compose on a single Debian VPS. Git history stays on the VPS. Forgejo transfers large files over HTTPS using Git LFS and stores them in a private OVHcloud S3 bucket.

This repository contains the deployment code, configuration templates and [Unreal Engine examples](examples/). The copy on GitHub covers this repository only. Game repositories, uploaded assets, accounts and production settings stay outside it.

## Current deployment

| Component | Purpose | Access |
| --- | --- | --- |
| Caddy 2 | HTTPS certificates and reverse proxy | Public TCP 80 and 443 |
| Forgejo 15 LTS | Git repositories, issues and LFS transfers | HTTPS through Caddy, Git SSH on TCP 2222 |
| PostgreSQL 17 | Accounts and repository metadata | Internal Docker network only |
| OVHcloud S3 | Git LFS objects under `lfs/` | Private bucket, accessed by Forgejo |
| Uptime Kuma 2 | Checks `/api/healthz` every minute | SSH tunnel to `127.0.0.1:3001` |

The stack runs in `/opt/forgejo` on Debian 13. Administrative SSH uses TCP 22. Registration is closed, browsing requires sign-in and repositories are private. Forgejo Actions is enabled without a runner.

### Backup coverage

**There is no independent backup configured.** Both the VPS and the LFS bucket rely on OVHcloud.

| Data | Current protection |
| --- | --- |
| Git repositories, PostgreSQL and service configuration on the VPS | OVHcloud [automated VPS backup](https://docs.ovhcloud.com/en/guides/bare-metal-cloud/virtual-private-servers/using-automated-backups-on-a-vps) is enabled. |
| Git LFS files in object storage | [S3 versioning](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-versioning) keeps earlier versions in the same bucket. Server-side AES-256 encryption is enabled. |

A VPS restore leaves the S3 bucket unchanged. Recovering a game project requires both Git history and the LFS objects its commits reference. Keep a separate copy of important assets. A full restore of the live deployment remains untested.

The [optional Hetzner backup workflow](#optional-independent-backups) is included in the repository. Its systemd timer is disabled.

## 1. Prepare the controller

For a fresh installation, supply your own VPS, domain and S3 bucket.

Use a Linux, macOS or WSL controller with Python 3, OpenSSH and a compatible `ansible-core`. Run the commands from the repository root. With WSL, keep the checkout under the Linux home directory so private file modes work. The scripts use only Python's standard library.

```sh
python3 scripts/config.py init
```

The command creates four Git-ignored files with private permissions on POSIX. It preserves existing files on subsequent runs. Fill in the first two for a standard deployment.

| File | What to set |
| --- | --- |
| `stack/.env` | Domain, certificate email, OVH S3 endpoint, signing region, bucket and application keys |
| `ansible/inventory.ini` | VPS IP or hostname and the image's actual administrative SSH user |
| `private/rclone.conf` | Optional backup only. Separate OVH read-only and Hetzner mirror keys and endpoints. |
| `private/backup.env` | Optional backup only. Hetzner region, restic credentials, repository URL and mirror bucket. |

Save the generated passwords, Forgejo encryption key and LFS signing secret in a secure place outside the VPS. Leave the backup templates untouched unless you enable independent backups. Keep real credentials out of example files and use `chmod 600` on private files copied manually.

## 2. Prepare cloud resources

1. Choose a fresh Debian 13 or 12 OVHcloud VPS with sudo and Python 3. Start around 2 vCPU, 4 GB RAM and 40–80 GB storage, then size for Git history, temporary asset uploads, database dumps and logs. Verify prices and capacity before ordering. Install an SSH key, verify the host fingerprint in the provider console and test a second SSH session before changing login policy.
2. Point a DNS A record at the VPS. Add AAAA only for working IPv6. Allow public TCP 80, 443 and 2222. Restrict administrative TCP 22 to your IP or VPN when feasible. Keep TCP 3000, 3001 and 5432 closed. Use a provider firewall or Docker-aware filtering and verify externally. [Docker's Debian installation notes](https://docs.docker.com/engine/install/debian/) cover package conflicts and firewall behavior.
3. Create a private Standard S3 bucket in an OVH Public Cloud project, for example in SBG. Enable versioning and server-side encryption, avoid expiration of active objects and check that anonymous access is denied. Use a dedicated S3 key capable of inspecting this bucket and operating on its LFS objects. Record the exact regional endpoint and signing region from OVH. Use lowercase letters, digits and hyphens for the bucket name.

The compose file reserves `172.30.77.0/29`. If this overlaps an existing network, update the subnet, Caddy address and trusted proxy `/32` together before deployment. Avoid running a second stack on the same host.

### Optional OVH bucket provisioning

Skip this section for an existing bucket. [OpenTofu configuration](infra/main.tf) uses OVH's [object bucket resource](https://github.com/ovh/terraform-provider-ovh/blob/v2.27.0/docs/resources/cloud_storage_object_bucket.md) with versioning, AES256 encryption and `prevent_destroy`. The provider version and checksums are locked. The only managed resource is the primary bucket.

```sh
cd infra
cp terraform.tfvars.example terraform.tfvars
# Edit project_id, uppercase API region and globally unique bucket_name.
# Supply OVH_APPLICATION_KEY, OVH_APPLICATION_SECRET and OVH_CONSUMER_KEY
# through your shell's secret manager. These are OVH API credentials.
tofu init
tofu validate
tofu plan -out=storage.tfplan
```

Review project, region and charges. To create that bucket, run `tofu apply storage.tfplan`, then `cd ..`. Protect the plan and state, keep an encrypted state backup and verify actual bucket privacy and encryption in OVH. Removing the resource configuration also removes its lifecycle guard. Provision S3 credentials, the VPS and DNS separately.

## 3. Deploy

In `stack/.env` write one literal value per line, without quotes or inline comments. `DOMAIN` is the public hostname. `OVH_S3_ENDPOINT` is the regional hostname without `https://`, bucket or path. The signing region is typically lowercase. The generated secrets can stay as written.

```sh
python3 scripts/config.py check
ansible -i ansible/inventory.ini forgejo -m ping
ansible-playbook -i ansible/inventory.ini ansible/deploy.yml --syntax-check
ansible-playbook -i ansible/inventory.ini ansible/deploy.yml
```

Add `-K` if sudo prompts for a password. Ansible installs Docker, Compose, rclone, restic and unattended-upgrades. It installs `forgejo-backup.timer` and leaves it disabled on a fresh install. Review the upgrade policy and pending reboots. You manage SSH policy and the firewall separately.

On the VPS, open a root shell and create the first administrator after the services become healthy. Replace the username and email.

```sh
sudo -i
cd /opt/forgejo
docker compose ps
docker compose exec --user git forgejo forgejo admin user create \
  --username forja-admin --email you@yourdomain.com --admin \
  --random-password --random-password-length 32
```

Store the printed password privately. Sign in over HTTPS, change the password, enable 2FA and save recovery codes offline. Create separate developer accounts and add their SSH public keys. Verify the Git SSH host key against the server before accepting it. Check the login requirement and repository visibility from a signed-out browser.

For troubleshooting use `docker compose logs --tail 80 db forgejo caddy`. Redact logs before sharing. Use `docker compose config --quiet` for validation because regular `config` prints interpolated secrets. If database initialization fails, inspect the logs and cluster before retrying. The SQL bootstrap runs only against a fresh data directory.

### Monitoring and build workers

From a workstation, substitute the administrative SSH destination.

```sh
ssh -N -L 3001:127.0.0.1:3001 debian@YOUR_VPS_IP
```

At [localhost:3001](http://localhost:3001), create a monitoring administrator and add an HTTPS check for `/api/healthz`. Uptime Kuma runs on the VPS, so detecting a complete host outage requires a separate external monitor. Run Unreal builds on a separate machine. Keep the forge host's Docker socket away from untrusted jobs.

## 4. Prove LFS before migration

Install Git and Git LFS on a development workstation. Create a private, completely empty repository called `lfs-smoke-test` under your account. Replace both arguments below, verify the SSH fingerprint, and run the test from this project.

```sh
ssh -T -p 2222 git@YOUR_DOMAIN
python3 scripts/lfs-smoke.py --remote YOUR_DOMAIN YOUR_USER
```

The test refuses an existing ref, pushes a random 16 MiB LFS object to `main`, makes a fresh SSH clone, pulls LFS, runs `git lfs fsck` and checks SHA-256. It removes its temporary local files. The remote repository stays in place for recovery testing. Confirm a new object under `lfs/` in OVH, then try a representative large asset. An SSH Git remote still uses HTTPS for LFS transfers. Check available disk, bandwidth, timeouts and provider limits if uploads fail.

Merge [Unreal attributes](examples/Unreal.gitattributes) and [ignore rules](examples/Unreal.gitignore) into the game's existing files before importing assets. Review plugin binaries and generated folders with `git status --ignored`. For existing repos inspect `git lfs ls-files`. Coordinate and back up any history rewrite before using `git lfs migrate import`. Transfer branches, tags and existing LFS objects with `git lfs push --all origin` as appropriate. Verify a fresh clone and old revisions before retiring the previous remote.

## Optional independent backups

Skip this section to use the current deployment model. Enabling this workflow requires a separate, billable Hetzner Object Storage bucket.

1. Complete the [LFS smoke test](#4-prove-lfs-before-migration) and keep the test object. The backup script rejects an empty LFS inventory.
2. Follow the [backup guide](docs/backups.md) to configure separate credentials and run the first backup during a maintenance window. The job pauses Forgejo and Uptime Kuma.
3. Verify the snapshot and complete an [isolated restore drill](docs/recovery.md) before relying on the backup.

Restic encrypts the database dump, application data, configuration and LFS inventory. The LFS files are copied separately with rclone and remain outside restic encryption. Keep the mirror private and store the restic password separately from the VPS.

## Updates and local checks

Re-running Ansible keeps the remote `.env`. Change active settings explicitly on the VPS and keep offline copies current. Database password rotation also requires changing the matching PostgreSQL role. Preserve `FORGEJO_SECRET_KEY` to keep encrypted data readable. Keep upgrades and configuration changes outside backup windows.

Review [Forgejo releases](https://forgejo.org/releases/) and [the v15 Docker security notes](https://forgejo.org/docs/v15.0/admin/installation/docker/) before upgrades. Back up first. PostgreSQL, Caddy and Kuma track major image families. Pin tested digests for reproducibility. Use a planned database migration for PostgreSQL major upgrades. Check [Forgejo storage settings](https://forgejo.org/docs/v15.0/admin/setup/storage/) before changing S3 options.

Offline checks run with synthetic settings. Compose and restic checks skip when their executables are unavailable. The default LFS test stays local.

```sh
python3 -m unittest discover -s tests -v
python3 scripts/lfs-smoke.py
ansible-playbook -i ansible/inventory.ini.example ansible/deploy.yml --syntax-check
ansible-playbook -i ansible/inventory.ini.example ansible/backups.yml --syntax-check
```

The [original validation record](docs/validation.md) covers pre-deployment tests. On the live service, a fresh SSH clone retrieved a 16 MiB LFS test file with the same SHA-256 hash as the original. HTTPS, Git SSH and the health check also passed after a VPS reboot.
