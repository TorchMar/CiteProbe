import gzip
import hashlib
import json
import sqlite3
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from citeprobe import __version__
from citeprobe.infra.cache import CacheMissInReplayError, SQLiteCache
from citeprobe.reproduction import ROOT, check, install, validate
from citeprobe.reproduction.worker import deny_network


class ReplayTests(unittest.TestCase):
    def test_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "含空格 #.sqlite3"
            replay = SQLiteCache(path, replay_only=True)
            with self.assertRaises(CacheMissInReplayError):
                replay.get("n", "k")
            self.assertFalse(path.exists())
            SQLiteCache(path).set("n", "k", "v")
            self.assertEqual(replay.get("n", "k"), "v")
            connection = replay._connect()
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    connection.execute("DELETE FROM kv_cache")
            finally:
                connection.close()

    def test_atomic_install(self):
        raw = b"mock data"
        archive = gzip.compress(raw)
        meta = {
            "compressed_size": len(archive),
            "compressed_sha256": hashlib.sha256(archive).hexdigest(),
            "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.sqlite3"

            def download(cmd, check):
                (Path(cmd[-1]) / "a.sqlite3.gz").write_bytes(archive)

            with patch("citeprobe.reproduction.subprocess.run", side_effect=download):
                install(path, meta, "test")
                check(path, meta)
                meta["sha256"] = "bad"
                with self.assertRaises(ValueError):
                    install(path, meta, "test")
                self.assertEqual(path.read_bytes(), raw)

    def test_project_version_matches_code_and_lock(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"]
        lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf8"))
        versions = [package["version"] for package in lock["package"] if package["name"] == project["name"]]
        self.assertEqual(versions, [project["version"]])
        self.assertEqual(__version__, project["version"])

    def test_manifest_inputs(self):
        manifest = json.loads((ROOT / "experiments/manifest.json").read_text())
        self.assertEqual(len(manifest["cases"]), 6)
        for case in manifest["cases"].values():
            self.assertIn(case["asset"], manifest["assets"])
            for k in ("config", "selection"):
                if k in case:
                    self.assertTrue((ROOT / case[k]).is_file())

    def test_regression_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "result.json").write_text("{}")
            with self.assertRaises(ValueError):
                validate(Path(tmp), {"outputs": {"result.json": "wrong"}})

    def test_network_guard(self):
        for event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
            with self.assertRaises(SystemExit):
                deny_network(event, ())
