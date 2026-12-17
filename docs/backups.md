# Independent backups

Start with the [LFS smoke test](../README.md#4-prove-lfs-before-migration). Keep test objects until the recovery drill is complete.

| Destination | Contents | Verification |
| --- | --- | --- |
| Hetzner `BUCKET/restic` | Encrypted snapshots of Forgejo data including SSH keys, Uptime Kuma data, a PostgreSQL custom dump, deployed stack files and scripts, `.env` and the LFS inventory | Dump table of contents, restic integrity check and restore drill |
| Hetzner `BUCKET/lfs` | Copy of raw OVH `lfs/` objects, including historical objects retained from previous runs | Path and size checks during backup, SHA-256 checks during recovery |

Both prefixes can share one private Hetzner bucket. Keep the mirror private and enable provider-side encryption where available. **The raw mirror has no restic encryption.** No job prunes snapshots or propagates object deletions. The mirror can contain objects newer than a restored snapshot. Restrict key access and monitor growth. A compromised VPS can use its backup credentials. For higher assurance, add a separately controlled immutable or pull-based backup.

The snapshot excludes the live PostgreSQL data directory, Caddy certificates, backup keys and restic password. Save `private/backup.env`, `private/rclone.conf`, provider recovery information and this source kit offline. Caddy will request replacement certificates during a restore.

## Configure the first backup

1. Edit `private/rclone.conf` on your controller. Use a dedicated OVH key with list/read access to the primary bucket. Match the application's endpoint and signing region, adding `https://` here. Use a separate Hetzner key for listing, reading and writing the mirror. Both buckets must already exist.
2. In `private/backup.env` set the Hetzner region, access key, secret, restic repository URL and mirror bucket. The URL must end in `/BUCKET/restic`. Use the actual bucket name in `MIRROR_BUCKET` without a prefix. Keep the literal single-quoted export format. Use a dedicated restic key where possible. Restic needs repository access including managing locks. Check [Hetzner's restic setup](https://docs.hetzner.com/storage/object-storage/howto-backups/restic/).
3. Confirm that the generated password is in your offline recovery store. Transfer the settings from the project root.

```sh
python3 scripts/config.py check-backup
ansible-playbook -i ansible/inventory.ini ansible/backups.yml
```

The play installs missing files with mode `0600` and preserves existing ones. For subsequent changes, update the active root-owned files in `/opt/forgejo` explicitly. Verify them with `python3 scripts/config.py check-backup` on the server.

## Run and inspect

In a root Bash shell on the VPS, inspect the trusted settings locally before sourcing them. Use `restic init` **once on a new repository only**. If an existing repository cannot be opened, investigate the endpoint, credentials and password.

```sh
sudo -i
cd /opt/forgejo
python3 scripts/config.py check-backup
source ./backup.env
restic init
```

Schedule a maintenance window, particularly for the initial transfer. Leave the SSH session open or start the job through systemd.

```sh
systemctl start forgejo-backup.service
journalctl -u forgejo-backup.service -n 100 --no-pager
docker compose ps
restic snapshots --tag forja
restic check
```

For a foreground run, `./scripts/backup.sh` invokes the same backup. A shared lock blocks overlapping maintenance commands. The job checks restic and container state, stops Forgejo and Kuma, dumps PostgreSQL, validates the dump listing, copies LFS, compares paths and sizes and takes the encrypted snapshot. A mismatched or empty listing fails the job. The restart runs on ordinary errors, including partial shutdown. After a power loss, forced kill or restart failure, check `docker compose ps` and recover with `docker compose up -d --wait`. Failed jobs can leave a private dump in `recovery/`.

Once the first backup and check succeed, enable the 03:15 UTC timer. The persistent timer may catch up immediately after downtime. Edit `systemd/forgejo-backup.timer` and redeploy to change the schedule. Restart an already active timer after changing it.

```sh
systemctl enable --now forgejo-backup.timer
systemctl list-timers forgejo-backup.timer
systemctl status forgejo-backup.timer
```

Monitor job exit status, last good snapshot age, disk space and storage consumption. Run `restic check --read-data` periodically when transfer cost permits. Decide retention only after the [restore drill](recovery.md). Record the measured backup duration and recovery time.
