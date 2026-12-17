#!/usr/bin/env python3
"""Create private config on the controller, or check a local/deployed stack."""
import argparse
import configparser
import os
from pathlib import Path
import re
import secrets
import sys

ROOT = Path(__file__).resolve().parents[1]
APP_KEYS = set("""DOMAIN ACME_EMAIL POSTGRES_PASSWORD FORGEJO_DB_PASSWORD
FORGEJO_SECRET_KEY LFS_JWT_SECRET OVH_S3_ENDPOINT OVH_S3_REGION OVH_S3_BUCKET
OVH_S3_ACCESS_KEY OVH_S3_SECRET_KEY""".split())
BACKUP_KEYS = set("""AWS_DEFAULT_REGION AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
RESTIC_REPOSITORY RESTIC_PASSWORD MIRROR_BUCKET""".split())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def initialize(root):
    pairs = {
        "stack/.env.example": "stack/.env",
        "ansible/inventory.ini.example": "ansible/inventory.ini",
        "examples/rclone.conf.example": "private/rclone.conf",
        "examples/backup.env.example": "private/backup.env",
    }
    for template, name in pairs.items():
        dest = root / name
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        body = (root / template).read_text(encoding="utf-8")
        for key in ("POSTGRES_PASSWORD", "FORGEJO_DB_PASSWORD", "FORGEJO_SECRET_KEY"):
            body = body.replace(key + "=GENERATE", key + "=" + secrets.token_hex(32))
        body = body.replace("LFS_JWT_SECRET=GENERATE", "LFS_JWT_SECRET=" + secrets.token_urlsafe(32))
        body = body.replace("'GENERATE'", "'" + secrets.token_hex(32) + "'")
        try:
            with dest.open("x", encoding="utf-8", newline="\n") as f:
                f.write(body)
            print("Created", name)
        except FileExistsError:
            print("Kept", name)


def private_text(path):
    if os.name == "posix":
        info = path.lstat()
        require(not path.is_symlink() and info.st_uid == os.geteuid()
                and info.st_mode & 0o077 == 0, f"Check owner and chmod 600 {path.name}")
    return path.read_text(encoding="utf-8")


def read_env(path, backup=False):
    """Parse the narrow documented formats without executing shell code."""
    pattern = (r"export ([A-Z][A-Z0-9_]*)='([^']+)'" if backup else
               r"([A-Z][A-Z0-9_]*)=([a-zA-Z0-9._~+@/=-]+)")
    keys = BACKUP_KEYS if backup else APP_KEYS
    result = {}
    for number, line in enumerate(private_text(path).splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = re.fullmatch(pattern, line)
        require(match, f"Invalid {path.name} assignment on line {number}")
        key, value = match.groups()
        require(key in keys and key not in result, f"Unexpected or repeated {key}")
        require("CHANGE_ME" not in value and value != "GENERATE", f"Set {key}")
        result[key] = value
    require(result.keys() == keys, "Missing " + ", ".join(sorted(keys - result.keys())))
    return result


def hostname(name):
    parts = name.split(".")
    return (len(parts) > 1 and len(name) <= 253 and not parts[-1].isdigit()
            and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", p) for p in parts)
            and not name.endswith((".example.com", ".example.net", ".example.org"))
            and name not in ("example.com", "example.net", "example.org"))


def bucket(name):
    return re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", name)


def app_config(path):
    app = read_env(path)
    require(hostname(app["DOMAIN"]), "Set DOMAIN to your lowercase DNS hostname")
    user, _, host = app["ACME_EMAIL"].partition("@")
    require(re.fullmatch(r"[a-zA-Z0-9._+-]+", user) and hostname(host), "Set ACME_EMAIL")
    require(hostname(app["OVH_S3_ENDPOINT"]), "OVH_S3_ENDPOINT must be a hostname only")
    require(bucket(app["OVH_S3_BUCKET"]), "Check OVH_S3_BUCKET")
    require(re.fullmatch(r"[a-z0-9-]+", app["OVH_S3_REGION"]), "Check the S3 signing region")
    for key in ("POSTGRES_PASSWORD", "FORGEJO_DB_PASSWORD", "FORGEJO_SECRET_KEY"):
        require(len(app[key]) >= 32, f"Use a long random value for {key}")
    require(re.fullmatch(r"[a-zA-Z0-9_-]{43}", app["LFS_JWT_SECRET"]),
            "Use an unpadded URL-safe base64 secret from 32 random bytes for LFS")
    require(len({app[k] for k in ("POSTGRES_PASSWORD", "FORGEJO_DB_PASSWORD",
                                  "FORGEJO_SECRET_KEY", "LFS_JWT_SECRET")}) == 4,
            "Generate independent database and Forgejo secrets")
    return app


def remote_config(path, app):
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(private_text(path))
    except configparser.Error:
        raise ValueError("Invalid rclone.conf syntax") from None
    require(set(parser.sections()) == {"ovh", "hetzner"}, "Expected [ovh] and [hetzner]")
    for name in parser.sections():
        item = parser[name]
        require(item.get("type") == "s3" and item.get("env_auth") == "false",
                f"Check S3 type and env_auth for {name}")
        for key in ("access_key_id", "secret_access_key", "region", "endpoint"):
            require(item.get(key) and "CHANGE_ME" not in item[key], f"Set {name}.{key}")
    ovh, hetzner = parser["ovh"], parser["hetzner"]
    require(ovh["endpoint"] == "https://" + app["OVH_S3_ENDPOINT"]
            and ovh["region"] == app["OVH_S3_REGION"], "OVH endpoint or region mismatch")
    require(hetzner["endpoint"] == f"https://{hetzner['region']}.your-objectstorage.com"
            and re.fullmatch("[a-z0-9-]+", hetzner["region"]), "Check Hetzner endpoint")
    require(len({app["OVH_S3_ACCESS_KEY"], ovh["access_key_id"], hetzner["access_key_id"]}) == 3,
            "Use distinct Forgejo, read-only OVH and Hetzner keys")
    return parser


def backup_config(directory, app):
    cfg = read_env(directory / "backup.env", backup=True)
    remote_config(directory / "rclone.conf", app)
    require(bucket(cfg["MIRROR_BUCKET"]) and cfg["MIRROR_BUCKET"] != app["OVH_S3_BUCKET"],
            "Choose a separate Hetzner mirror bucket")
    require(re.fullmatch(r"[a-z0-9-]+", cfg["AWS_DEFAULT_REGION"]), "Check AWS_DEFAULT_REGION")
    prefix = "s3:https://" + cfg["AWS_DEFAULT_REGION"] + ".your-objectstorage.com/"
    require(cfg["RESTIC_REPOSITORY"].startswith(prefix)
            and re.fullmatch(r"[a-z0-9-]+/restic", cfg["RESTIC_REPOSITORY"][len(prefix):]),
            "Use the Hetzner endpoint and a dedicated /restic prefix")
    require(len(cfg["RESTIC_PASSWORD"]) >= 32, "Generate a strong offline restic password")
    return cfg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "check", "check-backup"])
    args = parser.parse_args()
    os.umask(0o077)
    local = (ROOT / "stack").is_dir()
    if args.command == "init":
        require(local, "Run init from the source checkout")
        initialize(ROOT)
        return
    app = app_config((ROOT / "stack" if local else ROOT) / ".env")
    if local:
        inventory = (ROOT / "ansible/inventory.ini").read_text(encoding="utf-8")
        require("192.0.2.10" not in inventory and "[forgejo]" in inventory,
                "Update ansible/inventory.ini with your actual host")
    if args.command == "check-backup":
        backup_config(ROOT / "private" if local else ROOT, app)
    print("Configuration checks passed. No connection was made.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(str(error))
