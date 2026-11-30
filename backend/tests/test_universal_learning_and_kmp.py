"""Pengujian terpadu untuk 4 Upgrade Universal Knowledge & Auto-Learning:
1. Developer Acronym Expansion (`query_expansion.py` + `HybridRetriever` + `OnlineDocsFetcher`).
2. Kotlin Multiplatform (KMP) & Compose Multiplatform offline verified retrieval + harvester config.
3. Mode Auto AI zero-dead-end escalation + `can_save_to_kb` + isolasi `classic` tetap utuh.
4. Learn from URL (`POST /learn/url`, chat `pelajari link ...`, SSRF/CAPTCHA guard) & Active Learning export.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from accuracy.query_expansion import expand_query_acronyms, expand_search_query_for_web
from learning.url_learner import detect_learn_url_request, is_safe_public_http_url
from online_docs import extract_readable_html
from server import create_app


class UniversalLearningAndKMPTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_obj = tempfile.TemporaryDirectory()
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
        self._tmp_obj.cleanup()

    def test_01_acronym_expansion_and_indonesian_di_guard(self) -> None:
        """KMP diekspansi ke kotlin multiplatform; kata preposisi 'di' tidak salah jadi dependency injection."""
        exp_kmp, pairs = expand_query_acronyms("apakah tau tentang KMP di kotlin ?")
        self.assertIn("kotlin multiplatform", exp_kmp.lower())
        acr_keys = [a for a, _ in pairs]
        self.assertIn("kmp", acr_keys)
        self.assertNotIn("di", acr_keys)

        # Kapital DI atau konteks dependency injection BOLEH diekspansi
        exp_di, pairs_di = expand_query_acronyms("cara pakai DI di flutter dengan get_it")
        self.assertIn("dependency injection", exp_di.lower())
        self.assertIn("di", [a for a, _ in pairs_di])

        web_q = expand_search_query_for_web("KMP compose android ios")
        self.assertIn("kotlin multiplatform", web_q.lower())

    def test_02_kmp_verified_offline_in_classic_mode(self) -> None:
        """Pertanyaan persis user ('apakah tau tentang KMP di kotlin ?') dijawab terverifikasi 100% offline."""
        res = self.client.post(
            "/chat",
            json={
                "message": "apakah tau tentang KMP di kotlin ?",
                "engine_mode": "classic",
                "online_docs_enabled": False,
            },
        )
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertFalse(body["abstained"])
        self.assertEqual(body["verified_status"], "verified")
        self.assertEqual(body["analysis"]["language"], "kotlin")
        self.assertIn("kmp.jetbrains.com", body["answer"])
        self.assertIn("commonMain", body["answer"])
        self.assertIn("expect", body["code"])

    def test_03_auto_ai_escalates_on_abstain_while_classic_stays_isolated(self) -> None:
        """Mode 'auto' otomatis eskalasi ke Ollama saat KB abstain & menandai can_save_to_kb=True."""
        unknown_q = "jelaskan arsitektur AstroNebulaFluxV9 di rust"

        # 1. Mode 'classic' tetap abstain murni (0% LLM) dan mengekspor active_learning_topics.json
        res_classic = self.client.post(
            "/chat",
            json={"message": unknown_q, "engine_mode": "classic", "online_docs_enabled": False},
        ).get_json()
        self.assertTrue(res_classic["abstained"])
        self.assertFalse(res_classic.get("can_save_to_kb", False))
        export_file = self.tmp / "data" / "active_learning_topics.json"
        self.assertTrue(export_file.exists())
        exported_topics = json.loads(export_file.read_text(encoding="utf-8"))
        self.assertTrue(any("astronebulafluxv9" in t["query"].lower() for t in exported_topics))

        # 2. Mode 'auto' dengan Ollama aktif otomatis menjawab dan memberi flag can_save_to_kb=True
        fake_ollama_resp = {
            "ok": True,
            "available": True,
            "model": "qwen2.5-coder:3b",
            "latency_ms": 420,
            "answer": "AstroNebulaFluxV9 adalah pola eksperimental contoh untuk pengujian eskalasi Auto AI.",
            "code": "",
            "code_language": "plaintext",
        }
        ula = self.app.extensions["ula"]
        with (
            patch.object(ula["ollama_client"], "resolve_model_for_request", return_value=("qwen2.5-coder:3b", False)),
            patch.object(ula["ollama_client"], "generate", return_value=fake_ollama_resp),
        ):
            res_auto = self.client.post(
                "/chat",
                json={
                    "message": unknown_q,
                    "engine_mode": "auto",
                    "online_docs_enabled": False,
                    "ollama_model": "qwen2.5-coder:3b",
                },
            ).get_json()

        self.assertEqual(res_auto["status"], "ok")
        self.assertFalse(res_auto["abstained"])
        self.assertEqual(res_auto["flags"]["engine_used"], "auto_ollama")
        self.assertTrue(res_auto["can_save_to_kb"])
        self.assertIn("AstroNebulaFluxV9", res_auto["answer"])

    def test_04_url_learner_ssrf_captcha_spa_meta_and_offline_recall(self) -> None:
        """URL Learner menolak SSRF & CAPTCHA, mengekstrak meta SPA, lalu bisa dijawab offline di Classic."""
        # SSRF guard
        self.assertFalse(is_safe_public_http_url("http://127.0.0.1:5000/health")[0])
        self.assertFalse(is_safe_public_http_url("http://169.254.169.254/latest/meta-data")[0])
        self.assertTrue(is_safe_public_http_url("https://kmp.jetbrains.com/?android=true&ios=true")[0])

        # SPA meta description extraction
        spa_html = (
            '<html><head><title>Kotlin Multiplatform Wizard</title>'
            '<meta name="description" content="Generate Kotlin Multiplatform projects for Android, iOS, Desktop, and Web with Compose Multiplatform.">'
            '</head><body><div id="root"></div></body></html>'
        )
        parsed = extract_readable_html(spa_html)
        self.assertTrue(parsed["ok"])
        self.assertIn("Compose Multiplatform", parsed["excerpt"])

        # Deteksi natural chat
        det = detect_learn_url_request("pelajari link https://example.dev/docs/zephyr-orm tentang ORM cepat")
        self.assertIsNotNone(det)
        self.assertEqual(det["url"], "https://example.dev/docs/zephyr-orm")

        # CAPTCHA block dihormati (403)
        ula = self.app.extensions["ula"]
        with patch.object(
            ula["online_docs"],
            "scrape_page",
            return_value={"ok": False, "blocked": True, "title": "", "excerpt": ""},
        ):
            r_cap = self.client.post("/learn/url", json={"url": "https://example.dev/protected"})
            self.assertEqual(r_cap.status_code, 403)

        # Belajar via chat alami -> simpan permanen -> tanya lagi di Classic Offline langsung ketemu!
        with patch.object(
            ula["online_docs"],
            "scrape_page",
            return_value={
                "ok": True,
                "blocked": False,
                "title": "ZephyrORM Python Guide",
                "excerpt": "ZephyrORM adalah ORM asinkron ringan untuk Python dan PostgreSQL dengan migrasi skema otomatis.",
            },
        ):
            r_learn = self.client.post(
                "/chat",
                json={
                    "message": "pelajari link https://example.dev/docs/zephyr-orm tentang ZephyrORM python",
                    "engine_mode": "classic",
                    "online_docs_enabled": False,
                },
            )
            self.assertEqual(r_learn.status_code, 200)
            body_learn = r_learn.get_json()
            self.assertEqual(body_learn["analysis"]["intent"], "learn_url")
            self.assertIn("Knowledge Base Offline", body_learn["answer"])

        # Verifikasi recall offline di mode Classic
        r_recall = self.client.post(
            "/chat",
            json={
                "message": "apa itu ZephyrORM di python?",
                "engine_mode": "classic",
                "online_docs_enabled": False,
            },
        ).get_json()
        self.assertFalse(r_recall["abstained"])
        self.assertIn("ZephyrORM", r_recall["answer"])

    def test_05_harvester_includes_kmp_and_active_export_endpoint(self) -> None:
        """Harvester sources mencakup KMP/Compose Multiplatform & endpoint /active-learning/export bekerja."""
        cfg = json.loads((BACKEND_DIR / "learning" / "harvester_sources.json").read_text(encoding="utf-8"))
        queries = [t.get("query", "") for t in cfg.get("github_discovery_topics") or []]
        releases = [r.get("repo", "") for r in cfg.get("official_github_releases") or []]
        self.assertTrue(any("kotlin-multiplatform" in q for q in queries))
        self.assertTrue(any("compose-multiplatform" in q for q in queries))
        self.assertIn("JetBrains/compose-multiplatform", releases)

        res_exp = self.client.post("/active-learning/export", json={"limit": 10})
        self.assertEqual(res_exp.status_code, 200)
        self.assertEqual(res_exp.get_json()["status"], "ok")

    def test_06_local_user_and_computer_identity_query(self) -> None:
        """Pertanyaan 'saya siapa ?' / 'nama komputer saya apa ?' dijawab info user & hostname lokal (bukan 'kamu siapa')."""
        import getpass
        import socket

        expected_user = getpass.getuser()
        expected_host = socket.gethostname()

        for prompt in ("saya siapa ?", "siapa nama saya?", "nama komputer saya apa?", "whoami"):
            res = self.client.post(
                "/chat",
                json={"message": prompt, "engine_mode": "classic", "online_docs_enabled": False},
            )
            self.assertEqual(res.status_code, 200)
            body = res.get_json()
            self.assertFalse(body["abstained"], f"Tidak boleh abstain untuk: {prompt}")
            self.assertEqual(body["analysis"]["intent"], "local_utility")
            self.assertIn(expected_user, body["answer"])
            self.assertIn(expected_host, body["answer"])
            self.assertNotIn("Halo! Ya, saya bisa berbahasa Indonesia", body["answer"])

        # Pastikan 'kamu siapa ?' tetap dijawab sebagai identitas asisten (casual_chat)
        bot_res = self.client.post(
            "/chat",
            json={"message": "kamu siapa ?", "engine_mode": "classic", "online_docs_enabled": False},
        ).get_json()
        self.assertEqual(bot_res["analysis"]["intent"], "casual_chat")
        self.assertIn("Universal Local Assistant", bot_res["answer"])

    def test_07_broad_language_overview_works_for_go_and_all_learned_languages(self) -> None:
        """Pertanyaan 'jelasin tentang go' (meski tab aktif .dart) dijawab ringkasan Go + entri KB; bahasa fiktif tetap abstain."""
        dart_ctx = {"languageId": "dart", "fileName": "generated_dart.dart"}

        for prompt, expected_lang, expected_text in (
            ("jelasin tentang go", "go", "Go (Golang)"),
            ("apa itu rust", "rust", "Rust"),
            ("jelaskan bahasa python", "python", "Python"),
        ):
            res = self.client.post(
                "/chat",
                json={
                    "message": prompt,
                    "engine_mode": "classic",
                    "online_docs_enabled": False,
                    "context": dart_ctx,
                },
            )
            self.assertEqual(res.status_code, 200)
            body = res.get_json()
            self.assertFalse(body["abstained"], f"Tidak boleh abstain untuk: {prompt}")
            self.assertEqual(body["verified_status"], "verified")
            self.assertEqual(body["analysis"]["language"], expected_lang)
            self.assertEqual(body["analysis"]["intent"], "language_overview")
            self.assertIn(expected_text, body["answer"])

        # Bahasa fiktif tetap WAJIB abstain (anti-halusinasi)
        fict = self.client.post(
            "/chat",
            json={"message": "jelasin tentang AstroLangX99", "engine_mode": "classic", "online_docs_enabled": False},
        ).get_json()
        self.assertTrue(fict["abstained"])

    def test_08_buatkan_file_dart_creates_new_file_instead_of_appending_active_file(self) -> None:
        """Perintah 'buatkan file dart' membuat file BARU terpisah (action_hint='create'), bukan menyisipkan ke file aktif."""
        ws_dir = self.tmp / "ws_demo"
        ws_dir.mkdir(parents=True, exist_ok=True)
        active_dart = ws_dir / "generated_dart.dart"
        active_dart.write_text("// file lama\n", encoding="utf-8")
        # Simulasikan main.dart sudah ada agar diuji auto-increment -> main_2.dart!
        (ws_dir / "main.dart").write_text("void main() {}\n", encoding="utf-8")

        res = self.client.post(
            "/chat",
            json={
                "message": "buatkan file dart",
                "engine_mode": "classic",
                "online_docs_enabled": False,
                "context": {
                    "workspacePath": str(ws_dir),
                    "fileName": "generated_dart.dart",
                    "filePath": str(active_dart),
                    "languageId": "dart",
                },
            },
        )
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body["analysis"]["intent"], "create_files")
        proposals = body.get("proposed_changes") or []
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0]["action_hint"], "create")
        self.assertEqual(proposals[0]["file_name"], "main_2.dart")
        self.assertNotIn("generated_dart.dart", proposals[0]["target_path"])
        self.assertIn("void main()", proposals[0]["code"])
        self.assertNotIn("package:flutter", proposals[0]["code"])

        # Dengan nama eksplisit tanpa .dart: "buatkan file dart bernama profil" -> profil.dart
        res_named = self.client.post(
            "/chat",
            json={
                "message": "buatkan file dart bernama profil",
                "engine_mode": "classic",
                "context": {"workspacePath": str(ws_dir)},
            },
        ).get_json()
        self.assertEqual(res_named["analysis"]["intent"], "create_files")
        self.assertEqual(res_named["proposed_changes"][0]["file_name"], "profil.dart")

    def test_09_workspace_snapshot_smart_web_and_conversational_snippet_handling(self) -> None:
        """Workspace snapshot, Smart Auto-Web (skip web bila KB yakin), & keluhan 'masa buat disini' tetap nyambung."""
        from services.workspace_snapshot import build_workspace_snapshot

        ws_dir = self.tmp / "flutter_app"
        ws_dir.mkdir(parents=True, exist_ok=True)
        (ws_dir / "pubspec.yaml").write_text("name: demo\ndependencies:\n  flutter:\n    sdk: flutter\n  flutter_bloc: ^9.0.0\n", encoding="utf-8")
        (ws_dir / "main.dart").write_text("void main() {}\n", encoding="utf-8")

        snap = build_workspace_snapshot({"workspacePath": str(ws_dir), "fileName": "main.dart", "languageId": "dart"})
        self.assertIn("Flutter/Dart", snap)
        self.assertIn("flutter_bloc", snap)
        self.assertIn("main.dart", snap)

        # 1. Smart Auto-Web: bila KB sudah sangat yakin (KMP terverifikasi >= 78%) & tidak minta info terbaru,
        # web search TIDAK dipanggil meski online_docs_enabled=True (tetap instan!)
        ula = self.app.extensions["ula"]
        with patch.object(ula["online_docs"], "search") as mock_web:
            r_fast = self.client.post(
                "/chat",
                json={"message": "apakah tau tentang KMP di kotlin ?", "engine_mode": "classic", "online_docs_enabled": True},
            ).get_json()
            self.assertFalse(r_fast["abstained"])
            mock_web.assert_not_called()

        # 2. Keluhan alami 'masa buat disini' pada snippet terpilih TIDAK lagi mencetak 'Analisis Potongan Kode' kaku!
        sn_payload = [
            {
                "id": "generated_dart.dart:202-219",
                "fileName": "generated_dart.dart",
                "startLine": 202,
                "endLine": 219,
                "languageId": "dart",
                "content": "Future<void> readJsonFile() async {}",
            }
        ]
        r_comp = self.client.post(
            "/chat",
            json={
                "message": "masa buat disini",
                "engine_mode": "classic",
                "context": {"workspacePath": str(ws_dir), "selectedSnippets": sn_payload},
            },
        ).get_json()
        self.assertNotIn("Analisis Potongan Kode", r_comp["answer"])
        self.assertIn("Reject", r_comp["answer"])

        # 3. Di mode Auto AI, 'masa buat disini' pada snippet langsung dieskalasi ke Ollama dengan Workspace Snapshot!
        captured_ctx: dict[str, str] = {}

        def fake_ollama(**kwargs):
            captured_ctx["rag"] = str(kwargs.get("rag_context") or "")
            return {
                "ok": True,
                "available": True,
                "model": "qwen2.5-coder:3b",
                "latency_ms": 210,
                "answer": "Maaf, kode tadi tidak seharusnya masuk ke generated_dart.dart. Saya bisa buatkan file terpisah.",
                "code": "",
                "code_language": "plaintext",
            }

        with (
            patch.object(ula["ollama_client"], "resolve_model_for_request", return_value=("qwen2.5-coder:3b", False)),
            patch.object(ula["ollama_client"], "generate", side_effect=fake_ollama),
        ):
            r_auto = self.client.post(
                "/chat",
                json={
                    "message": "masa buat disini",
                    "engine_mode": "auto",
                    "context": {"workspacePath": str(ws_dir), "fileName": "main.dart", "selectedSnippets": sn_payload},
                },
            ).get_json()
        self.assertEqual(r_auto["flags"]["engine_used"], "auto_ollama")
        self.assertIn("Workspace Aktif", captured_ctx["rag"])
        self.assertIn("Flutter/Dart", captured_ctx["rag"])

    def test_10_active_file_soft_lang_explain_guard_and_truncation_cleanup(self) -> None:
        """1) Tab .dart aktif tidak boleh memblokir KB GitHub bahasa lain di Classic;
        2) Permintaan penjelasan murni tidak membuat proposed_change;
        3) Potongan markdown putus ('• **P' / fence tak tertutup) dibersihkan rapi."""
        from local_llm_client import _clean_truncated_markdown
        from services.proposal_builder import build_proposed_change

        dart_ctx = {"languageId": "dart", "fileName": "generated_dart.dart"}

        # 1. Classic Local tetap bisa menjawab entri hasil belajar GitHub lintas bahasa walau tab .dart terbuka
        for prompt, must_contain in (
            ("apa itu Fetch API", "Fetch API"),
            ("cara menggunakan perintah nginx", "nginx"),
        ):
            r = self.client.post(
                "/chat",
                json={
                    "message": prompt,
                    "engine_mode": "classic",
                    "online_docs_enabled": False,
                    "context": dart_ctx,
                },
            )
            self.assertEqual(r.status_code, 200)
            body = r.get_json()
            self.assertFalse(body["abstained"], f"Classic Local tidak boleh abstain untuk '{prompt}' walau tab .dart aktif")
            self.assertIn(must_contain.lower(), body["answer"].lower())

        # 2. Explain-only guard: penjelasan kode tidak boleh menghasilkan proposed_change mutasi file
        kb = self.app.extensions["ula"]["kb"]
        proposal_explain = build_proposed_change(
            kb=kb,
            message="jelaskan fungsi readJsonFile pada baris 202-219",
            code="Future<void> readJsonFile() async {}",
            code_language="dart",
            extracted_vars={},
            context=dart_ctx,
        )
        self.assertIsNone(proposal_explain)

        # Sebaliknya bila memang minta ubah/refactor, proposed_change tetap dibuat
        proposal_edit = build_proposed_change(
            kb=kb,
            message="ubah fungsi readJsonFile agar pakai try catch",
            code="Future<void> readJsonFile() async { try {} catch (_) {} }",
            code_language="dart",
            extracted_vars={},
            context=dart_ctx,
        )
        self.assertIsNotNone(proposal_edit)

        # 3. Pembersihan markdown terpotong akibat batas token CPU Ollama
        cleaned_bullet = _clean_truncated_markdown(
            "Penjelasan:\n- Baris pertama selesai.\n- Baris kedua selesai.\n• **P"
        )
        self.assertNotIn("• **P", cleaned_bullet)
        self.assertIn("Baris kedua selesai.", cleaned_bullet)

        cleaned_fence = _clean_truncated_markdown("Contoh:\n```dart\nvoid main() {\n  print('hi');")
        self.assertTrue(cleaned_fence.endswith("```"))

    def test_11_classic_local_code_diagnostics_and_offline_autofix(self) -> None:
        """Kasus persis screenshot user: 'kenapa di @generated_dart.dart banyak duplikat' & 'kenapa begini'
        dijawab diagnosis bernomor baris pasti + 'hapus duplikat' langsung auto-fix 100% offline di Classic."""
        ws_dir = self.tmp / "ws_diag"
        ws_dir.mkdir(parents=True, exist_ok=True)
        dart_path = ws_dir / "generated_dart.dart"
        broken_dart = "\n".join(
            [
                "import 'package:flutter/material.dart';",
                "",
                "class LoginView extends StatelessWidget {",
                "  const LoginView({super.key});",
                "  @override",
                "  Widget build(BuildContext context) => const SizedBox();",
                "}",
                "",
                "import 'dart:convert';",
                "import 'dart:io';",
                "",
                "Future<Map<String, dynamic>> readJsonFile({",
                "  String filePath = 'config.json',",
                "}) async {",
                "  final file = File(filePath);",
                "  return {};",
                "}",
                "",
                "import 'dart:convert';",
                "import 'dart:io';",
                "",
                "Future<Map<String, dynamic>> readJsonFile({",
                "  String filePath = 'config.json',",
                "}) async {",
                "  final file = File(filePath);",
                "  return {};",
                "}",
                "",
            ]
        )
        dart_path.write_text(broken_dart, encoding="utf-8")

        snippet_lines = broken_dart.splitlines()[8:]
        sn_payload = [
            {
                "id": "generated_dart.dart:9-27",
                "fileName": "generated_dart.dart",
                "filePath": str(dart_path),
                "startLine": 9,
                "endLine": 27,
                "languageId": "dart",
                "content": "\n".join(snippet_lines),
            }
        ]
        ide_diags = [
            {
                "fileName": "generated_dart.dart",
                "filePath": str(dart_path),
                "line": 9,
                "severity": "error",
                "message": "Directives must appear before any declarations.",
                "source": "dart",
            }
        ]

        # 1. 'kenapa di @generated_dart.dart banyak duplikat' -> diagnosis nyata, BUKAN 'Menjalankan operasi asynchronous'
        for prompt in ("kenapa di @generated_dart.dart banyak duplikat", "kenapa begini"):
            r = self.client.post(
                "/chat",
                json={
                    "message": prompt,
                    "engine_mode": "classic",
                    "online_docs_enabled": False,
                    "context": {
                        "workspacePath": str(ws_dir),
                        "fileName": "generated_dart.dart",
                        "filePath": str(dart_path),
                        "languageId": "dart",
                        "selectedSnippets": sn_payload,
                        "diagnostics": ide_diags,
                    },
                },
            )
            self.assertEqual(r.status_code, 200)
            body = r.get_json()
            self.assertFalse(body["abstained"])
            self.assertEqual(body["analysis"]["intent"], "diagnose_code")
            self.assertIn("readJsonFile", body["answer"])
            self.assertIn("2 kali", body["answer"])
            self.assertIn("posisi salah", body["answer"])
            self.assertIn("Directives must appear before any declarations", body["answer"])
            self.assertNotIn("Menjalankan operasi **asynchronous**", body["answer"])
            self.assertIsNone(body.get("proposed_change"))

        # 2. 'hapus duplikat' di Classic Local -> auto-fix 100% offline dengan Diff + hoist import ke atas file!
        r_fix = self.client.post(
            "/chat",
            json={
                "message": "hapus duplikat",
                "engine_mode": "classic",
                "online_docs_enabled": False,
                "context": {
                    "workspacePath": str(ws_dir),
                    "fileName": "generated_dart.dart",
                    "filePath": str(dart_path),
                    "languageId": "dart",
                    "selectedSnippets": sn_payload,
                },
            },
        )
        self.assertEqual(r_fix.status_code, 200)
        fix_body = r_fix.get_json()
        self.assertEqual(fix_body["analysis"]["intent"], "autofix_code")
        self.assertIsNotNone(fix_body.get("proposed_change"))
        fixed_code = fix_body["code"]
        self.assertEqual(fixed_code.count("readJsonFile"), 1)
        self.assertEqual(fixed_code.count("import 'dart:convert';"), 1)
        self.assertEqual(fixed_code.count("import 'dart:io';"), 1)
        # Semua import harus berada di atas `class LoginView`
        self.assertLess(fixed_code.index("import 'dart:convert';"), fixed_code.index("class LoginView"))
        self.assertLess(fixed_code.index("import 'dart:io';"), fixed_code.index("class LoginView"))


if __name__ == "__main__":
    unittest.main()

