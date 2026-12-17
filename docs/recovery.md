# Isolated recovery drill

Use a **new disposable Debian VPS, separate DNS name and empty OVH bucket**. Restrict user access and block unintended outgoing notifications, webhooks, mirrors and build jobs. Allow required storage, image and certificate traffic. Keep access to production endpoints and credentials tightly controlled. Restored data contains live secrets and private code.

## 1. Stage the snapshot

Copy the inventory template to `ansible/drill.ini` and set only the test VPS. Verify its SSH fingerprint. On the controller confirm the host list before preparing the machine. The `host` tag installs packages and the inactive timer without starting a forge.

```sh
ansible-playbook -i ansible/drill.ini ansible/deploy.yml --tags host --list-hosts
ansible-playbook -i ansible/drill.ini ansible/deploy.yml --tags host
```

Transfer trusted restic settings from offline storage to `/root/backup.env` on the drill host with mode `0600`. Use a root Bash shell there. Choose the snapshot by its ID, timestamp and original host. Use a new empty staging path. Stop at any failed command.

```sh
sudo -i
set -e
umask 077
source /root/backup.env
restic snapshots --tag forja
read -r -p "Snapshot ID to drill: " snapshot
test -n "$snapshot"
mkdir -m 700 /root/restore
restic restore "$snapshot" --target /root/restore
stage=/root/restore/opt/forgejo
cd /opt/forgejo
test -f "$stage/recovery/forgejo.dump"
test -f "$stage/recovery/lfs-inventory.json"
test ! -e .env
test ! -e state/postgres
test ! -e state/forgejo
test ! -e state/uptime
cp -a "$stage/compose.yaml" "$stage/Caddyfile" "$stage/init-db.sql" .
cp -a "$stage/scripts/." scripts/
cp -a "$stage/state/forgejo" "$stage/state/uptime" state/
install -m 600 "$stage/.env" .env
```

Leave the staged copy untouched. Edit `/opt/forgejo/.env` before starting services. Change `DOMAIN`, contact email as needed and all OVH settings to the drill account and bucket. Use a new application key scoped to that bucket. Preserve all generated application secrets and passwords. The container applies the managed settings over the restored `app.ini` at startup. Inspect any custom settings for production integrations. Keep restored SSH keys private. Keep the live backup timer disabled on the drill host.

## 2. Restore the database and LFS

Keep the same PostgreSQL major version. Start just the database on the new host. The bootstrap creates an empty database owned by the application role. Verify that the database has no application tables before loading it.

```sh
cd /opt/forgejo
python3 scripts/config.py check
docker compose config --quiet
docker compose up -d --wait --wait-timeout 180 db
test "$(docker compose exec -T db psql -U forgejo -d forgejo -Atc \
  "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")" = 0
docker compose exec -T db pg_restore -U forgejo -d forgejo \
  --exit-on-error --no-owner --single-transaction < "$stage/recovery/forgejo.dump"
```

On the drill server prepare `/opt/forgejo/drill.conf` from [the rclone example](../examples/rclone.conf.example). Set mode `0600` and owner root. In `[ovh]` use a dedicated **drill-only writer** distinct from both Forgejo keys, matching the new endpoint and region. In `[hetzner]` use read-only mirror credentials. Never give this config a key capable of writing to the production bucket.

```sh
python3 scripts/backup.py restore-lfs "$stage"
python3 scripts/backup.py verify-lfs "$stage"
```

The helper refuses the original domain, application key or bucket and checks that the destination bucket is empty before copying. It compares all required object paths and sizes with the selected snapshot. Extra historical objects are allowed. The verification command is read-only. After an interrupted copy, inspect progress and use a new empty drill bucket for a fresh attempt. Size checks cannot detect equal-length corruption.

## 3. Prove the recovery

Once network isolation, credentials and the staged data are verified, start the remaining services. Caddy needs working DNS and a reachable certificate challenge. Avoid repeated issuance.

```sh
docker compose up -d --wait --wait-timeout 300
docker compose ps
docker compose logs --tail 60 forgejo caddy
```

- Sign in with a restored account and its second factor. Verify user roles, repository permissions, private browsing restrictions, issues, refs, tags, hooks and Kuma state. Check for unexpected outbound jobs.
- From the test workstation verify the restored Git SSH fingerprint and clone via both SSH and HTTPS. Use a disposable repository to test a push. For representative game clones run `git lfs fetch --all` and `git lfs fsck`. Compare actual file hashes to pointer OIDs at current and older revisions.
- In a disposable clone on Linux, replace the revision and path in the commands below. The SHA-256 value must equal the pointer's OID. Repeat for the original smoke test file and several large assets.

```sh
git checkout --detach YOUR_REVISION
git lfs pull
git lfs fsck
git show HEAD:Content/Example.uasset | grep '^oid sha256:'
sha256sum Content/Example.uasset
```

If a restored SSH key or hook does not work, follow [Forgejo's backup and restoration guide](https://forgejo.org/docs/latest/admin/setup/backup/) for regenerating authorized keys, principals and hooks. Record the snapshot ID, elapsed time, verified revisions and any corrections. Securely retire the drill resources and credentials after verification. Retain the original copies until the entire drill passes.
