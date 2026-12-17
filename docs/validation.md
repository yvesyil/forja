# Validation record

Local build checks on 15 December 2026 used temporary data and example hostnames. No provider plan, apply, paid order, DNS update or live deployment was run.

| Area | Result |
| --- | --- |
| Test suite | All 10 tests passed with no skips. Tests cover private configuration, credential separation, service recovery, mirror integrity, drill safeguards, restic restore, Compose exposure and Unreal file rules. |
| Docker Compose 5.8.1 | Validated the rendered four-service model, allowed port bindings, database isolation, proxy trust, private settings and credential boundaries. No containers were run. |
| Caddy 2.11.9 | Validated the Caddyfile with example environment values. No public certificate was requested. |
| OpenTofu 1.13.11 | Format, provider initialization and validation passed with signed OVH provider 2.27.0. |
| PostgreSQL 17.12 | In a temporary loopback cluster, executed the bootstrap SQL with a supplied password literal, authenticated as the application role, checked role privileges and wrote a test table. The image entrypoint, psql substitution and real production dump were outside this test. |
| Ansible and shell | Both playbooks passed YAML lint and Ansible playbook schema checks. Parsed Jinja expressions and checked module names against ansible-core. ShellCheck passed for the backup launcher. Parsed the shell command blocks in the runbooks. |
| Git LFS 3.8.1 | Local 16 MiB clean and smudge round trip matched the SHA-256 pointer. Git attribute and ignore rules passed against a temporary project. |
| restic 0.20.0 | Encrypted local fixture snapshot, full data check, restore and byte comparison passed. The database dump fixture was synthetic. |

## Remaining integration checks

The build machine was Windows. Docker Engine and a supported Linux Ansible controller were unavailable, and the rclone binary could not start here. Docker service transitions and S3 operations were simulated in tests. Run the syntax checks on a supported controller, then deploy to a prepared test VPS and confirm real DNS, TLS, SSH, Git operations, object storage access and the systemd schedule.

Before migration, run the [remote LFS test](../README.md#4-prove-lfs-before-migration), [back up](backups.md) to Hetzner, and [restore](recovery.md) on an isolated VPS. Record the snapshot ID, elapsed time and verified SHA-256 values. A successful local test cannot establish cloud recovery.
