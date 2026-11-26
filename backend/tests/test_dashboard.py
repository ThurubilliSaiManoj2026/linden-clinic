"""Check dashboard integration with the existing voice server and private files."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend.dashboard import mount_dashboard
from backend.voice.config import Config
from backend.voice.server import create_app
from fastapi.testclient import TestClient


class DashboardTests(unittest.TestCase):
    def test_frontend_and_voice_share_one_origin(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = root / "dist"
            assets = dist / "assets"
            assets.mkdir(parents=True)
            (dist / "index.html").write_text("<title>Reception</title>", encoding="utf-8")
            (assets / "bundle.js").write_text("export const version = 1;", encoding="utf-8")
            cfg = Config("test-key", "test-key", "testVoice", bytes(range(32)))
            app = create_app(cfg, root / "data.sqlite3")
            with patch("backend.dashboard.DIST", dist), TestClient(mount_dashboard(app)) as client:
                index = client.get("/")
                self.assertEqual(index.status_code, 200)
                self.assertIn("frame-ancestors 'none'", index.headers["content-security-policy"])
                bundle = client.get("/assets/bundle.js")
                self.assertEqual(bundle.status_code, 200)
                self.assertEqual(bundle.headers["content-type"], "text/javascript")
                self.assertEqual(client.get("/api/health").json(), {"status": "ready"})
                self.assertIn("cursor", client.get("/api/schedule").json())
                self.assertEqual(client.get("/voice-check").status_code, 200)
                self.assertEqual(client.get("/session.js").status_code, 200)
                for path in ("/.env.voice", "/frontend/src/main.tsx", "/var/clinic.sqlite3", "/api/unknown"):
                    with self.subTest(path=path):
                        self.assertEqual(client.get(path).status_code, 404)
