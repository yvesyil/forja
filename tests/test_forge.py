"""Offline acceptance tests. No remote accounts, Docker daemon or live data used."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "scripts"))
import backup
import config


def private(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)


class Site(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for name in ("stack/.env.example", "ansible/inventory.ini.example",
                     "examples/rclone.conf.example", "examples/backup.env.example"):
            dest = self.root / name
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(PROJECT / name, dest)
        with patch("builtins.print"):
            config.initialize(self.root)
        env = (self.root / "stack/.env").read_text().replace("example.com", "forja.test")
        env = env.replace("OVH_S3_BUCKET=CHANGE_ME", "OVH_S3_BUCKET=forja-game")
        private(self.root / ".env", env.replace("CHANGE_ME", "app-only"))
        settings = (self.root / "private/backup.env").read_text()
        private(self.root / "backup.env", settings.replace("CHANGE_ME", "forja-backup"))
        remotes = (self.root / "private/rclone.conf").read_text()
        private(self.root / "rclone.conf", remotes.replace("CHANGE_ME", "readonly", 2)
                .replace("CHANGE_ME", "mirror-only"))
        for file in ("compose.yaml", "init-db.sql", "Caddyfile"):
            shutil.copyfile(PROJECT / "stack" / file, self.root / file)
        for folder in ("scripts", "state/forgejo", "state/uptime"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
            (self.root / folder / "testfile").write_bytes(b"fixture")
        self.calls = []
        self.failure = None
        self.listings = {"ovh:forja-game/lfs": {"aa/bb/01": 42},
                         "hetzner:forja-backup/lfs": {"aa/bb/01": 42, "old": 3}}
        self.snapshot = None

    def fake_run(self, argv, **kwargs):
        cmd = " ".join(argv)
        self.calls.append(cmd)
        if self.failure and self.failure in cmd:
            raise subprocess.CalledProcessError(1, argv)
        stdout = b""
        if "ps --services" in cmd:
            stdout = b"db\nforgejo\nuptime\n"
        if "pg_dump" in cmd:
            kwargs["stdout"].write(b"PGDMP")
        if "pg_restore" in cmd:
            self.assertEqual(kwargs["stdin"].read(), b"PGDMP")
        if "lsjson" in argv:
            files = self.listings[argv[argv.index("lsjson") + 1]]
            stdout = json.dumps([{"Path": k, "Size": v} for k, v in files.items()]).encode()
        if cmd.startswith("restic backup"):
            self.assertNotIn("state/postgres", cmd.replace("\\", "/"))
            self.assertNotIn("backup.env", cmd)
            self.assertNotIn("rclone.conf", cmd)
            self.assertIn("RESTIC_PASSWORD", kwargs["env"])
            self.snapshot = json.loads((self.root / "recovery/lfs-inventory.json").read_text())
        return subprocess.CompletedProcess(argv, 0, stdout)

    def simulate(self):
        with patch.object(backup, "run", self.fake_run), patch("builtins.print"):
            backup.backup(self.root)

    def test_setup_wont_overwrite_or_accept_templates(self):
        original = (self.root / "stack/.env").read_bytes()
        with patch("builtins.print"):
            config.initialize(self.root)
        self.assertEqual(original, (self.root / "stack/.env").read_bytes())
        with self.assertRaises(ValueError):
            config.app_config(self.root / "stack/.env")

    def test_bad_endpoint_and_credential_reuse_are_rejected(self):
        app = config.app_config(self.root / ".env")
        app["OVH_S3_ACCESS_KEY"] = "readonly"
        with self.assertRaises(ValueError):
            config.backup_config(self.root, app)
        path = self.root / ".env"
        private(path, path.read_text().replace("s3.sbg", "https://s3.sbg"))
        with self.assertRaises(ValueError):
            config.app_config(path)

    def test_snapshot_and_extra_mirror_objects(self):
        self.simulate()
        self.assertEqual(self.snapshot["objects"], {"aa/bb/01": 42})
        self.assertTrue(any("copy ovh:forja-game/lfs hetzner:forja-backup/lfs --size-only --immutable"
                            in c for c in self.calls))
        self.assertFalse(any(" sync " in c for c in self.calls))
        self.assertIn("docker compose start forgejo uptime", self.calls)
        self.assertFalse((self.root / "recovery/forgejo.dump").exists())

    def test_unreachable_storage_keeps_services_online(self):
        for failure in ("restic cat config", "lsf ovh:", "lsf hetzner:"):
            with self.subTest(failure=failure):
                self.calls.clear()
                self.failure = failure
                with self.assertRaises(subprocess.CalledProcessError):
                    self.simulate()
                self.assertFalse(any("compose stop" in c for c in self.calls))

    def test_partial_stop_dump_copy_and_restic_failures_restart_services(self):
        for failure in ("compose stop", "pg_dump", "pg_restore", "copy ovh:", "restic backup"):
            with self.subTest(failure=failure):
                self.calls.clear()
                self.failure = failure
                with self.assertRaises(subprocess.CalledProcessError):
                    self.simulate()
                self.assertIn("docker compose start forgejo uptime", self.calls)
                self.assertIn("--wait", self.calls[-1])

    def test_bad_mirror_or_empty_source_cannot_produce_a_snapshot(self):
        for src, dst in [({}, {}), ({"k": 3}, {}), ({"k": 3}, {"k": 1})]:
            with self.subTest(src=src, dst=dst):
                self.calls.clear()
                self.listings["ovh:forja-game/lfs"] = src
                self.listings["hetzner:forja-backup/lfs"] = dst
                with self.assertRaises(ValueError):
                    self.simulate()
                self.assertIsNone(self.snapshot)
                self.assertIn("docker compose start forgejo uptime", self.calls)

    def test_drill_rejects_production_and_nonempty_bucket_then_checks_recovery(self):
        self.simulate()
        stage = self.root / "stage"
        (stage / "recovery").mkdir(parents=True)
        (stage / "recovery/lfs-inventory.json").write_text(json.dumps(self.snapshot))
        shutil.copy(self.root / ".env", stage / ".env")
        with self.assertRaises(ValueError):
            backup.restore_lfs(self.root, stage, True)
        private(self.root / ".env", (stage / ".env").read_text().replace("git.forja", "drill.forja")
                .replace("forja-game", "forja-drill").replace("app-only", "drill-app"))
        private(self.root / "drill.conf", (self.root / "rclone.conf").read_text()
                .replace("readonly", "drill-writer"))
        self.calls.clear()
        with patch.object(backup, "run", self.fake_run), patch("builtins.print"):
            self.listings["ovh:forja-drill"] = {"unrelated": 42}
            with self.assertRaises(ValueError):
                backup.restore_lfs(self.root, stage, True)
            self.assertFalse(any(" copy " in c for c in self.calls))
            self.listings["ovh:forja-drill"] = {}
            self.listings["ovh:forja-drill/lfs"] = {"aa/bb/01": 42, "old": 3}
            backup.restore_lfs(self.root, stage, True)
            self.assertTrue(any("copy hetzner:forja-backup/lfs ovh:forja-drill/lfs" in c
                                for c in self.calls))
            self.listings["ovh:forja-drill/lfs"] = {}
            with self.assertRaises(ValueError):
                backup.restore_lfs(self.root, stage, False)

    @unittest.skipUnless(shutil.which("restic"), "Optional restic executable missing")
    def test_local_restic_backup_check_and_restore(self):
        self.simulate()
        recovery = self.root / "recovery"
        (recovery / "lfs-inventory.json").write_text(json.dumps(self.snapshot))
        (recovery / "forgejo.dump").write_bytes(b"PGDMP fixture")
        repo, restore = self.root / "test-repo", self.root / "test-restore"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("RESTIC_", "AWS_"))}
        env.update(RESTIC_PASSWORD="temporary-offline-test", RESTIC_CACHE_DIR=str(self.root / "cache"))

        def restic(*args):
            subprocess.run(["restic", "-r", str(repo), *args], env=env, cwd=self.root,
                           check=True, stdout=subprocess.DEVNULL)

        restic("init")
        restic("backup", "--tag", "forja", *[str(self.root / p) for p in backup.SNAPSHOT])
        restic("check", "--read-data")
        restic("restore", "latest", "--target", str(restore))
        restored_root, = [file.parent for file in restore.rglob("compose.yaml")]
        for item in backup.SNAPSHOT:
            path = Path(item)
            if (self.root / path).is_dir():
                path /= "testfile"
            self.assertEqual((restored_root / path).read_bytes(), (self.root / path).read_bytes())
        self.assertFalse((restored_root / "backup.env").exists())
        self.assertFalse((restored_root / "rclone.conf").exists())


if __name__ == "__main__":
    unittest.main()
