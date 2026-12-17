#!/usr/bin/env python3
"""Back up the live stack or copy a saved LFS mirror to an isolated drill bucket."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

from config import ROOT, app_config, backup_config, bucket, remote_config, require

COMPOSE = ["docker", "compose"]
APPS = ["forgejo", "uptime"]
SNAPSHOT = ["compose.yaml", "Caddyfile", "init-db.sql", ".env", "scripts",
            "state/forgejo", "state/uptime", "recovery/forgejo.dump",
            "recovery/lfs-inventory.json"]


def run(argv, **kwargs):
    return subprocess.run(argv, check=True, **kwargs)


def output(argv):
    return run(argv, stdout=subprocess.PIPE).stdout.decode("utf-8")


def inventory(remote, config):
    raw = output(["rclone", "--config", str(config), "lsjson", remote, "--recursive",
                  "--files-only", "--no-modtime", "--no-mimetype"])
    result = {}
    for entry in json.loads(raw):
        path, size = entry["Path"], entry["Size"]
        require(path and path not in result and isinstance(size, int) and size >= 0,
                "Invalid or duplicate LFS object in listing")
        result[path] = size
    return result


def compare(expected, actual):
    require(expected, "Empty LFS inventory. Run the LFS smoke test before backing up.")
    missing = sum(path not in actual for path in expected)
    wrong = sum(path in actual and actual[path] != size for path, size in expected.items())
    require(not missing and not wrong, f"LFS check failed. Missing {missing}, wrong size {wrong}")
    print(f"Checked {len(expected)} LFS object paths and sizes.", flush=True)


def copy_objects(source, destination, config):
    # LFS object names are content-addressed. Never propagate deletions or
    # silently replace an existing object that has a different size.
    run(["rclone", "--config", str(config), "copy", source, destination,
         "--size-only", "--immutable"])


def snapshot(root, cfg, source, mirror, restic_env):
    recovery = root / "recovery"
    recovery.mkdir(mode=0o700, exist_ok=True)
    require(not recovery.is_symlink(), "Unexpected recovery symlink")
    dump = recovery / "forgejo.dump"
    manifest = recovery / "lfs-inventory.json"
    with dump.open("wb") as stream:
        run(COMPOSE + ["exec", "-T", "db", "pg_dump", "-U", "forgejo", "-d", "forgejo",
                       "--format=custom", "--no-owner", "--no-privileges"], stdout=stream)
    require(dump.stat().st_size > 0, "Empty database dump")
    with dump.open("rb") as stream:
        run(COMPOSE + ["exec", "-T", "db", "pg_restore", "--list"],
            stdin=stream, stdout=subprocess.DEVNULL)

    config = root / "rclone.conf"
    objects = inventory(source, config)
    require(objects, "Primary lfs/ prefix is empty. Check the bucket and run the smoke test.")
    copy_objects(source, mirror, config)
    compare(objects, inventory(mirror, config))
    manifest.write_text(json.dumps({"format": 1, "mirror_bucket": cfg["MIRROR_BUCKET"],
                                    "objects": objects}, sort_keys=True) + "\n", encoding="utf-8")
    run(["restic", "backup", "--tag", "forja", *[str(root / p) for p in SNAPSHOT]],
        env=restic_env)
    # Keep only a failed run's staging files for diagnosis. The next run replaces them.
    dump.unlink()
    manifest.unlink()


def backup(root):
    app = app_config(root / ".env")
    cfg = backup_config(root, app)
    source = "ovh:" + app["OVH_S3_BUCKET"] + "/lfs"
    mirror = "hetzner:" + cfg["MIRROR_BUCKET"] + "/lfs"
    for path in SNAPSHOT:
        if not path.startswith("recovery/"):
            require((root / path).exists(), "Missing required path " + path)
    env = os.environ.copy()
    env.update(cfg)
    # Check restic credentials and server state before taking either service offline.
    run(["restic", "cat", "config"], env=env, stdout=subprocess.DEVNULL)
    # A new mirror has no lfs/ prefix until its first copy.
    for location in (source, mirror.split("/", 1)[0]):
        run(["rclone", "--config", str(root / "rclone.conf"), "lsf", location,
             "--max-depth", "1"], stdout=subprocess.DEVNULL)
    services = set(output(COMPOSE + ["ps", "--services", "--status", "running"]).split())
    require({"db", *APPS} <= services, "Expected db, forgejo and uptime to be running")
    run(COMPOSE + ["exec", "-T", "db", "pg_isready", "-U", "forgejo", "-d", "forgejo"])
    try:
        # Even a partially successful stop must be followed by a restart.
        run(COMPOSE + ["stop", *APPS])
        snapshot(root, cfg, source, mirror, env)
    finally:
        print("Starting Forgejo and Uptime Kuma.", flush=True)
        run(COMPOSE + ["start", *APPS])
        run(COMPOSE + ["up", "-d", "--wait", "--wait-timeout", "300", "--no-recreate", *APPS])
    print("Backup complete. Services are running.")


def restore_lfs(root, staged, copy):
    """Use a separate rclone config. Only the drill OVH key can write."""
    old = app_config(staged / ".env")
    new = app_config(root / ".env")
    for key in ("DOMAIN", "OVH_S3_BUCKET", "OVH_S3_ACCESS_KEY"):
        require(new[key] != old[key], f"Drill must use a separate {key}")
    require(old["FORGEJO_SECRET_KEY"] == new["FORGEJO_SECRET_KEY"],
            "Keep the original Forgejo encryption key for the drill")
    config = root / "drill.conf"
    remotes = remote_config(config, new)
    require(remotes["ovh"]["access_key_id"] != old["OVH_S3_ACCESS_KEY"],
            "Never use the live Forgejo key for a drill")
    data = json.loads((staged / "recovery/lfs-inventory.json").read_text(encoding="utf-8"))
    require(data["format"] == 1 and bucket(data["mirror_bucket"]) and data["objects"],
            "Invalid or empty snapshot inventory")
    target = "ovh:" + new["OVH_S3_BUCKET"]
    if copy:
        require(not inventory(target, config), "Drill bucket must be empty")
        copy_objects("hetzner:" + data["mirror_bucket"] + "/lfs", target + "/lfs", config)
    compare(data["objects"], inventory(target + "/lfs", config))


def terminate(_signum, _frame):
    raise SystemExit("Backup interrupted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    subs.add_parser("backup")
    for action in ("restore-lfs", "verify-lfs"):
        subs.add_parser(action).add_argument("staged", type=Path, help="Restored opt/forgejo directory")
    args = parser.parse_args()
    require(sys.platform.startswith("linux") and os.geteuid() == 0, "Run as root on the Debian VPS")
    import fcntl
    os.umask(0o077)
    os.chdir(ROOT)
    signal.signal(signal.SIGTERM, terminate)
    signal.signal(signal.SIGHUP, terminate)
    with (ROOT / ".maintenance.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another maintenance job is running") from None
        if args.action == "backup":
            backup(ROOT)
        else:
            restore_lfs(ROOT, args.staged.resolve(), args.action == "restore-lfs")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"Maintenance failed. Check service status. {error}")
