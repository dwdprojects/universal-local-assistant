"""Unit tests khusus Paket B: Keamanan X-ULA-Token, Waitress WSGI availability, & /brain/maintenance."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from server import create_app


class SecurityAndWsgiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ula_pkg_b_"))
        self.kb_copy = self.tmp / "knowledge_base.json"
        shutil.copy2(BACKEND_DIR / "knowledge_base.json", self.kb_copy)
        src_shards = BACKEND_DIR / "knowledge"
        if src_shards.exists():
            shutil.copytree(src_shards, self.tmp / "knowledge")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_x_ula_token_enforced_when_configured(self) -> None:
        """Ketika api_token aktif, endpoint sensitif menolak tanpa X-ULA-Token sementara /health tetap terbuka."""
        secret = "test_local_secret_token_987654"
        app = create_app(
            kb_path=self.kb_copy,
            db_path=self.tmp / "index.db",
            api_token=secret,
        )
        client = app.test_client()

        # /health tetap bisa diakses untuk liveness probe & melaporkan auth_enabled=True
        h_res = client.get("/health")
        self.assertEqual(h_res.status_code, 200)
        self.assertTrue(h_res.get_json()["auth_enabled"])

        # Tanpa token -> 401
        unauth = client.post("/execute", json={"command": "python3 --version"})
        self.assertEqual(unauth.status_code, 401)

        # Token salah -> 401
        wrong = client.get("/pc-index/status", headers={"X-ULA-Token": "wrong_token"})
        self.assertEqual(wrong.status_code, 401)

        # Token benar -> 200
        ok = client.get("/pc-index/status", headers={"X-ULA-Token": secret})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.get_json()["status"], "ok")

        # Maintenance endpoint berjalan aman dengan token benar
        maint = client.post("/brain/maintenance", json={"vacuum": False}, headers={"X-ULA-Token": secret})
        self.assertEqual(maint.status_code, 200)
        self.assertEqual(maint.get_json()["status"], "ok")

    def test_02_backward_compatible_without_token(self) -> None:
        """Saat dijalankan manual tanpa ULA_API_TOKEN, server tetap backward-compatible."""
        app = create_app(
            kb_path=self.kb_copy,
            db_path=self.tmp / "index.db",
            api_token="",
        )
        client = app.test_client()
        h_res = client.get("/health")
        self.assertEqual(h_res.status_code, 200)
        self.assertFalse(h_res.get_json()["auth_enabled"])
        res = client.get("/languages")
        self.assertEqual(res.status_code, 200)

    def test_03_waitress_wsgi_importable(self) -> None:
        """Dependensi production WSGI `waitress` tersedia di environment."""
        import waitress

        self.assertTrue(callable(waitress.serve))


if __name__ == "__main__":
    unittest.main(verbosity=2)
