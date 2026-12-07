"""Unit tests untuk Native Rust Core (`ula_rust_core`) & Automatic Python Fallback (`native_bridge.py`).

Memverifikasi:
1. Paritas numerik 100% antara Okapi BM25 Rust (`RustBM25Index`) dan fallback Python (`_BM25Index`).
2. Ekstraksi simbol lintas-file & pencarian kode paralel (baik jalur Rust Rayon maupun fallback Python).
3. Pemblokiran file sensitif (`.env`, `.key`, `.pem`) tidak pernah bocor dari pemindai workspace.
4. Observabilitas `GET /health` (`native_engine`) dan endpoint `POST /workspace/search`.
5. Isolasi `from_scratch` tetap 100% utuh saat akselerasi Rust aktif.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from accuracy.retriever import _BM25Index
from native_bridge import (
    get_native_engine_info,
    is_rust_enabled,
    scan_workspace_symbols,
    search_workspace_code,
)
from server import create_app


class RustNativeBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_obj = tempfile.TemporaryDirectory(prefix="ula_rust_bridge_")
        self.tmp = Path(self._tmp_obj.name)
        shutil.copy2(BACKEND_DIR / "knowledge_base.json", self.tmp / "knowledge_base.json")
        shutil.copytree(BACKEND_DIR / "knowledge", self.tmp / "knowledge")
        self.app = create_app(
            kb_path=self.tmp / "knowledge_base.json",
            db_path=self.tmp / "data" / "index.db",
            templates_dir=BACKEND_DIR / "templates",
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.app.extensions["ula"]["doc_indexer"].stop_watching()
        self._tmp_obj.cleanup()

    def test_01_bm25_rust_and_python_numerical_parity(self) -> None:
        """Skor BM25 Rust (`ula_rust_core`) dan fallback Python harus identik hingga < 1e-6."""
        corpus = [f"dokumen catatan biasa nomor {i} untuk tes korpus" for i in range(150)]
        corpus[42] = "flutter bloc cubit emit state management async await stream"
        corpus[99] = "rust pyo3 maturin rayon parallel workspace indexer"
        corpus[120] = "python fastapi pydantic async router dependency injection"

        py_idx = _BM25Index(force_python=True)
        auto_idx = _BM25Index(force_python=False)
        py_idx.fit(corpus)
        auto_idx.fit(corpus)

        self.assertEqual(py_idx.n_docs, auto_idx.n_docs)
        self.assertAlmostEqual(py_idx.avg_dl, auto_idx.avg_dl, places=6)

        for q in (
            "flutter bloc cubit emit",
            "rust pyo3 rayon workspace",
            "fastapi pydantic dependency injection",
        ):
            py_sparse = py_idx.score_sparse(q)
            auto_sparse = auto_idx.score_sparse(q)
            self.assertEqual(set(py_sparse.keys()), set(auto_sparse.keys()))
            for doc_i, val in py_sparse.items():
                self.assertAlmostEqual(val, auto_sparse[doc_i], places=6)

            py_dense = py_idx.score_all(q)
            auto_dense = auto_idx.score_all(q)
            self.assertEqual(len(py_dense), len(auto_dense))
            for a, b in zip(py_dense, auto_dense):
                self.assertAlmostEqual(a, b, places=6)

        if is_rust_enabled():
            self.assertTrue(auto_idx.using_rust)
            self.assertIn("cubit", auto_idx.postings)

    def test_02_workspace_symbols_code_search_and_secret_guard(self) -> None:
        """Pemindai simbol & pencarian kode bekerja identik pada Rust maupun fallback Python, serta memblokir .env/.key."""
        ws = self.tmp / "sample_ws"
        (ws / "lib").mkdir(parents=True)
        (ws / "lib" / "auth_cubit.dart").write_text(
            "class AuthCubit extends Cubit<AuthState> {\n"
            "  Future<void> verifySessionToken() async {}\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "api.py").write_text(
            "async def fetch_user_profile(user_id: int) -> dict:\n"
            "    return {'id': user_id}\n",
            encoding="utf-8",
        )
        (ws / ".env").write_text("SECRET_TOKEN=top_secret_never_leak_999\n", encoding="utf-8")
        (ws / "private.key").write_text("BEGIN PRIVATE KEY secret_key_999\n", encoding="utf-8")

        for force_py in (False, True):
            syms = scan_workspace_symbols(ws, force_python=force_py)
            names = {s["name"] for s in syms}
            self.assertIn("AuthCubit", names)
            self.assertIn("fetch_user_profile", names)

            hits = search_workspace_code(ws, "AuthCubit verifySessionToken", force_python=force_py)
            self.assertTrue(hits)
            self.assertEqual(hits[0]["file"], "lib/auth_cubit.dart")

            # File rahasia WAJIB diblokir
            self.assertEqual(search_workspace_code(ws, "top_secret_never_leak_999", force_python=force_py), [])
            self.assertEqual(search_workspace_code(ws, "secret_key_999", force_python=force_py), [])

    def test_03_health_native_engine_workspace_search_endpoint_and_isolation(self) -> None:
        """GET /health melaporkan native_engine & from_scratch_isolated=True; POST /workspace/search bekerja."""
        health = self.client.get("/health").get_json()
        self.assertEqual(health["status"], "OK")
        self.assertTrue(health["accuracy_engine"]["from_scratch_isolated"])
        self.assertIn("native_engine", health)
        info = get_native_engine_info()
        self.assertEqual(health["native_engine"]["backend"], info["backend"])
        if is_rust_enabled():
            self.assertTrue(health["native_engine"]["rust_enabled"])
            self.assertEqual(health["native_engine"]["backend"], "rust_pyo3")

        ws = self.tmp / "api_ws"
        ws.mkdir()
        (ws / "service.go").write_text("package main\nfunc LoadOrderConfig() error { return nil }\n", encoding="utf-8")

        res_q = self.client.post(
            "/workspace/search",
            json={"workspace_path": str(ws), "query": "LoadOrderConfig"},
        )
        self.assertEqual(res_q.status_code, 200)
        body_q = res_q.get_json()
        self.assertEqual(body_q["status"], "ok")
        self.assertEqual(body_q["mode"], "code_search")
        self.assertTrue(any(h["file"] == "service.go" for h in body_q["hits"]))

        res_s = self.client.post("/workspace/search", json={"workspace_path": str(ws)})
        self.assertEqual(res_s.status_code, 200)
        body_s = res_s.get_json()
        self.assertEqual(body_s["mode"], "symbols")
        self.assertTrue(any(s["name"] == "LoadOrderConfig" for s in body_s["symbols"]))


if __name__ == "__main__":
    unittest.main()
