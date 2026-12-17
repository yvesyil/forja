"""Verify the resolved Compose model and the sample Unreal Git attributes."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]


class Stack(unittest.TestCase):
    def test_compose_model(self):
        if shutil.which("docker-compose"):
            cli = ["docker-compose"]
        elif shutil.which("docker"):
            cli = ["docker", "compose"]
        else:
            self.skipTest("Compose CLI is unavailable")
        env = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")}
        for line in (PROJECT / "stack/.env.example").read_text().splitlines():
            if line and not line.startswith("#"):
                key, value = line.split("=", 1)
                env[key] = value
        raw = subprocess.check_output(cli + ["--env-file", ".env.example", "-f", "compose.yaml",
                                             "config", "--format", "json"],
                                      cwd=PROJECT / "stack", env=env)
        model = json.loads(raw)
        self.assertEqual(model["name"], "forja")
        services = model["services"]
        self.assertEqual(set(services), {"db", "forgejo", "caddy", "uptime"})
        self.assertTrue(model["networks"]["database"]["internal"])
        expected = {"db": set(), "forgejo": {("", "2222", 22)},
                    "caddy": {("", "80", 80), ("", "443", 443)},
                    "uptime": {("127.0.0.1", "3001", 3001)}}
        for name, service in services.items():
            ports = {(p.get("host_ip", ""), str(p["published"]), p["target"])
                     for p in service.get("ports", [])}
            self.assertEqual(expected[name], ports)
            self.assertFalse(service.get("privileged", False))
            for path in ("backup.env", "rclone.conf", "docker.sock"):
                self.assertNotIn(path, str(service.get("volumes", [])))
            for key in service.get("environment", {}):
                self.assertFalse(key.startswith(("RESTIC_", "AWS_", "MIRROR_")))
        app = services["forgejo"]["environment"]
        self.assertEqual(app["FORGEJO____APP_NAME"], "Forja")
        self.assertNotIn("POSTGRES_PASSWORD", app)
        self.assertEqual(app["FORGEJO__server__ROOT_URL"], "https://git.example.com/")
        self.assertEqual(app["FORGEJO__lfs__STORAGE_TYPE"], "minio")
        self.assertEqual(app["FORGEJO__lfs__MINIO_BASE_PATH"], "lfs/")
        self.assertEqual(app["FORGEJO__lfs__SERVE_DIRECT"], "false")
        self.assertEqual(app["FORGEJO__server__SSH_PORT"], "2222")
        caddy = services["caddy"]["networks"]["edge"]["ipv4_address"]
        self.assertEqual(app["FORGEJO__security__REVERSE_PROXY_TRUSTED_PROXIES"], caddy + "/32")
        for key in ("security__INSTALL_LOCK", "service__DISABLE_REGISTRATION",
                    "service__REQUIRE_SIGNIN_VIEW", "repository__FORCE_PRIVATE",
                    "server__LFS_START_SERVER", "lfs__MINIO_USE_SSL", "actions__ENABLED"):
            self.assertEqual(app["FORGEJO__" + key], "true", key)

    @unittest.skipUnless(shutil.which("git"), "Git is unavailable")
    def test_unreal_rules(self):
        with tempfile.TemporaryDirectory() as work:
            for name in (".gitattributes", ".gitignore"):
                shutil.copyfile(PROJECT / "examples" / ("Unreal" + name), Path(work) / name)
            subprocess.run(["git", "init", "-q"], cwd=work, check=True)
            attrs = subprocess.check_output(["git", "check-attr", "filter", "--",
                                             "Content/Level.umap", "Content/Hero.uasset",
                                             "Source/Hero.cpp"], cwd=work, text=True)
            self.assertIn("Content/Level.umap: filter: lfs", attrs)
            self.assertIn("Content/Hero.uasset: filter: lfs", attrs)
            self.assertNotIn("Source/Hero.cpp: filter: lfs", attrs)
            ignored = subprocess.check_output(["git", "check-ignore", "--", "Saved/Cache.tmp",
                                                "Intermediate/test", "Config/DefaultEngine.ini",
                                                "Plugins/Binary/Binaries/Win64/vendor.dll"],
                                               cwd=work, text=True)
            self.assertEqual(ignored.splitlines(), ["Saved/Cache.tmp", "Intermediate/test"])


if __name__ == "__main__":
    unittest.main()
