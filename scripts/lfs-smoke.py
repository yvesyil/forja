#!/usr/bin/env python3
"""Check an LFS filter locally or push a random file to an empty smoke-test repo."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from config import hostname, require


def git(cwd, *args, data=None):
    return subprocess.run(["git", *args], cwd=cwd, input=data, stdout=subprocess.PIPE,
                          check=True).stdout


def smoke(remote):
    with tempfile.TemporaryDirectory(prefix="forja-lfs-") as workdir:
        work = Path(workdir)
        repo = work / "upload"
        git(work, "init", "--quiet", "-b", "main", str(repo))
        git(repo, "lfs", "version")
        git(repo, "lfs", "install", "--local", "--skip-repo")
        git(repo, "lfs", "track", "*.bin")
        data = os.urandom(16 * 1024 * 1024)
        sha = hashlib.sha256(data).hexdigest()
        oid = ("oid sha256:" + sha).encode()
        pointer = git(repo, "lfs", "clean", "sample.bin", data=data)
        require(oid in pointer.splitlines(), "Local LFS pointer does not match the sample")
        require(git(repo, "lfs", "smudge", "sample.bin", data=pointer) == data,
                "Local LFS object differs from the original sample")
        if not remote:
            print("Local 16 MiB LFS clean/smudge passed. SHA-256", sha)
            return
        require(not git(repo, "ls-remote", remote).strip(), "The smoke-test repo must be empty")
        git(repo, "config", "--local", "core.hooksPath", str(repo / ".git/hooks"))
        git(repo, "lfs", "install", "--local")
        (repo / "sample.bin").write_bytes(data)
        git(repo, "add", ".gitattributes", "sample.bin")
        require(oid in git(repo, "show", ":sample.bin").splitlines(), "Git staged a non-LFS file")
        git(repo, "-c", "user.name=Forja LFS test", "-c", "user.email=lfs-test@localhost",
            "-c", "commit.gpgsign=false", "commit", "-m", "Test LFS upload")
        git(repo, "remote", "add", "origin", remote)
        git(repo, "push", "-u", "origin", "main")
        clone = work / "verify"
        git(work, "clone", "--branch", "main", remote, str(clone))
        git(clone, "lfs", "install", "--local", "--skip-repo")
        git(clone, "lfs", "pull")
        git(clone, "lfs", "fsck")
        require(hashlib.sha256((clone / "sample.bin").read_bytes()).hexdigest() == sha,
                "Downloaded file differs from the original")
        print("Fresh clone and 16 MiB LFS check passed. SHA-256", sha)
        print("Confirm the object in OVH under lfs/. Keep it for the first backup drill.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remote", nargs=2, metavar=("HOSTNAME", "OWNER"),
                        help="Push to OWNER/lfs-smoke-test over SSH port 2222")
    args = parser.parse_args()
    remote = None
    if args.remote:
        domain, owner = args.remote
        require(hostname(domain) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", owner),
                "Provide a hostname and an account or organization name")
        remote = f"ssh://git@{domain}:2222/{owner}/lfs-smoke-test.git"
    smoke(remote)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"LFS test failed. {error}")
