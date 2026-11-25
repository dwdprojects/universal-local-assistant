"""Pengujian terintegrasi seluruh fitur Backend Universal Local Coding Assistant.

Memverifikasi seluruh Acceptance Criteria Bagian 8 & Skenario Bagian 7:
1. GET /health mengembalikan status OK dan external_ai_calls == False.
2. Deteksi bahasa akurat untuk minimal 5 bahasa (Dart, Python, JS, Go, Rust).
3. Skenario 7b: File aktif .go + pertanyaan "buat fungsi baca file json" -> deteksi Go -> render template Go.
4. Skenario 7a: Update Flutter SDK lokal -> Sync Knowledge -> deteksi perubahan versi -> tanya API baru & deprecated -> temukan jawaban beserta sumber SDK.
5. Skenario 7c: Self-Learning (/learn) -> entry baru tersimpan permanen -> pertanyaan terjawab di sesi berikutnya.
6. Keamanan Task Executor (/execute): perintah whitelist berjalan, shell injection & perintah non-whitelist ditolak (403).
7. Extensibility: menambah bahasa baru (Elixir) + template baru tanpa ubah kode inti.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from server import create_app


class UniversalAssistantBackendTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ula_test_"))
        self.kb_copy = self.tmp / "knowledge_base.json"
        shutil.copy(BACKEND_DIR / "knowledge_base.json", self.kb_copy)
        self.templates_copy = self.tmp / "templates"
        shutil.copytree(BACKEND_DIR / "templates", self.templates_copy)
        self.db_path = self.tmp / "index.db"

        self.app = create_app(
            kb_path=self.kb_copy,
            db_path=self.db_path,
            templates_dir=self.templates_copy,
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        doc_indexer = self.app.extensions["ula"]["doc_indexer"]
        doc_indexer.stop_watching()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_health_and_languages_and_templates(self) -> None:
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "OK")
        self.assertTrue(data["offline_mode"])
        self.assertFalse(data["external_ai_calls"])
        self.assertTrue(data["nlp"]["model_trained"])
        self.assertGreaterEqual(data["knowledge_base"]["entries_count"], 15)
        self.assertGreaterEqual(data["knowledge_base"]["templates_count"], 5)

        langs = self.client.get("/languages").get_json()
        lang_ids = {item["id"] for item in langs["languages"]}
        for expected in ("dart", "python", "javascript", "go", "rust"):
            self.assertIn(expected, lang_ids)

    def test_02_multilanguage_detection_five_languages(self) -> None:
        cases = [
            ("buat stateful widget dengan setState", "dart"),
            ("cara buat unit test pytest dengan fixture", "python"),
            ("cara pakai Promise.all dan async await di nodejs", "javascript"),
            ("contoh goroutine dan channel dengan waitgroup", "go"),
            ("buat struct impl dan trait dengan borrow checker", "rust"),
        ]
        for prompt, expected_lang in cases:
            resp = self.client.post("/chat", json={"message": prompt})
            self.assertEqual(resp.status_code, 200)
            body = resp.get_json()
            self.assertEqual(
                body["analysis"]["language"],
                expected_lang,
                f"Gagal deteksi {expected_lang} untuk prompt: {prompt}",
            )
            self.assertTrue(body["code"], f"Kode kosong untuk prompt: {prompt}")

    def test_03_scenario_7b_active_go_file_read_json(self) -> None:
        """Skenario 7b: File aktif .go + 'buat fungsi baca file json' -> Go + render template."""
        resp = self.client.post(
            "/chat",
            json={
                "message": "buat fungsi baca file json bernama LoadSettings dari settings.json",
                "context": {
                    "languageId": "go",
                    "fileName": "main.go",
                    "filePath": "/tmp/demo/main.go",
                },
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["analysis"]["language"], "go")
        self.assertEqual(body["code_language"], "go")
        self.assertIn("os.ReadFile", body["code"])
        self.assertIn("LoadSettings", body["code"])
        self.assertIn("settings.json", body["code"])
        self.assertTrue(any("Sumber:" in s["label"] for s in body["sources"]))

    def test_04_scenario_7a_flutter_sdk_update_sync_and_query(self) -> None:
        """Skenario 7a: Update SDK Flutter lokal -> Sync -> versi berubah -> tanya API baru & deprecated."""
        fake_flutter = self.tmp / "flutter_sdk"
        widgets_dir = fake_flutter / "packages" / "flutter" / "lib" / "src" / "widgets"
        widgets_dir.mkdir(parents=True)

        # Versi awal Flutter 3.19.0
        (fake_flutter / "version").write_text("3.19.0\n", encoding="utf-8")
        (widgets_dir / "legacy_button.dart").write_text(
            "/// Tombol versi lama.\n"
            "@Deprecated('Gunakan FilledButton atau ElevatedButton sebagai pengganti.')\n"
            "class LegacyFlatButton extends StatelessWidget {\n"
            "  const LegacyFlatButton({super.key});\n"
            "}\n",
            encoding="utf-8",
        )

        sync1 = self.client.post(
            "/sync",
            json={
                "custom_sdk_paths": {"dart": str(fake_flutter)},
                "version_overrides": {"dart": "3.19.0"},
                "languages": ["dart"],
                "include_packages": False,
            },
        ).get_json()
        self.assertEqual(sync1["status"], "ok")
        self.assertEqual(len(sync1["synced_languages"]), 1)

        # Simulasi update Flutter ke 3.24.0 dengan API widget baru + CHANGELOG
        (fake_flutter / "version").write_text("3.24.0\n", encoding="utf-8")
        (widgets_dir / "carousel_view.dart").write_text(
            "/// Widget Material 3 untuk menampilkan daftar item bergulir dinamis secara horizontal.\n"
            "/// Mendukung itemExtent dan efek transisi ukuran halus di Flutter 3.24.\n"
            "class CarouselView extends StatefulWidget {\n"
            "  const CarouselView({super.key});\n"
            "}\n",
            encoding="utf-8",
        )
        (fake_flutter / "CHANGELOG.md").write_text(
            "# Flutter Changelog\n\n"
            "## 3.24.0\n"
            "### Added\n"
            "- Menambahkan widget `CarouselView` Material 3 baru untuk layout carousel responsif.\n"
            "### Deprecated\n"
            "- `LegacyFlatButton` resmi deprecated, gunakan `FilledButton`.\n",
            encoding="utf-8",
        )

        # Sync tanpa force=True -> harus otomatis re-index karena versi berubah 3.19.0 -> 3.24.0!
        sync2 = self.client.post(
            "/sync",
            json={
                "force": False,
                "custom_sdk_paths": {"dart": str(fake_flutter)},
                "version_overrides": {"dart": "3.24.0"},
                "languages": ["dart"],
                "include_packages": False,
            },
        ).get_json()
        self.assertTrue(any("3.24.0" in n for n in sync2["notifications"]))
        self.assertTrue(sync2["synced_languages"][0]["version_changed"])

        # Tanya API baru CarouselView
        chat_new = self.client.post(
            "/chat",
            json={"message": "jelaskan widget CarouselView di flutter"},
        ).get_json()
        self.assertIn("CarouselView", chat_new["answer"])
        self.assertTrue(any("Flutter SDK 3.24.0" in s["label"] for s in chat_new["sources"]))

        # Tanya API deprecated LegacyFlatButton
        chat_dep = self.client.post(
            "/chat",
            json={"message": "apa itu LegacyFlatButton di flutter"},
        ).get_json()
        self.assertTrue(len(chat_dep["deprecated_warnings"]) >= 1)
        self.assertIn("FilledButton", chat_dep["deprecated_warnings"][0]["replacement"])

        # Cek /whatsnew & /versions
        whatsnew = self.client.get("/whatsnew?language=dart").get_json()
        self.assertGreaterEqual(len(whatsnew["changelog_entries"]), 2)
        self.assertGreaterEqual(len(whatsnew["deprecated_apis"]), 1)

    def test_05_scenario_7c_self_learning_persistence(self) -> None:
        """Skenario 7c: Teach Me Something (/learn) -> tersimpan -> terjawab di sesi berikutnya."""
        q = "cara konfigurasi koneksi quantumdb lokal di python"
        # Sebelum belajar -> minta klarifikasi
        before = self.client.post("/chat", json={"message": q}).get_json()
        self.assertTrue(before["needs_clarification"])

        # Ajari bot lewat /learn
        learn_resp = self.client.post(
            "/learn",
            json={
                "question": q,
                "language": "python",
                "intent": "database",
                "answer": "Gunakan QuantumDBClient(host='127.0.0.1', port=9444) untuk koneksi lokal.",
                "code_snippet": "from quantumdb import QuantumDBClient\nclient = QuantumDBClient('127.0.0.1', 9444)",
                "keywords": ["quantumdb", "koneksi", "lokal", "python"],
            },
        )
        self.assertEqual(learn_resp.status_code, 201)

        # Simulasi sesi baru (instance aplikasi baru membaca knowledge_base.json yang sama)
        app_next = create_app(
            kb_path=self.kb_copy,
            db_path=self.db_path,
            templates_dir=self.templates_copy,
        )
        try:
            client_next = app_next.test_client()
            after = client_next.post("/chat", json={"message": q}).get_json()
            self.assertFalse(after["needs_clarification"])
            self.assertIn("QuantumDBClient", after["answer"])
            self.assertIn("9444", after["code"])
        finally:
            app_next.extensions["ula"]["doc_indexer"].stop_watching()

    def test_06_task_executor_whitelist_security(self) -> None:
        # 1. Perintah whitelist aman -> berhasil
        ok = self.client.post("/execute", json={"command": "python3 --version"})
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.get_json()["success"])
        self.assertIn("Python", ok.get_json()["stdout"])

        # 2. Perintah destruktif non-whitelist -> ditolak 403
        blocked1 = self.client.post("/execute", json={"command": "rm -rf /tmp/something"})
        self.assertEqual(blocked1.status_code, 403)
        self.assertFalse(blocked1.get_json()["allowed"])

        # 3. Shell injection -> ditolak 403
        blocked2 = self.client.post(
            "/execute", json={"command": "python3 --version && whoami"}
        )
        self.assertEqual(blocked2.status_code, 403)
        self.assertFalse(blocked2.get_json()["allowed"])

        # 4. Perintah yang butuh konfirmasi (tanpa confirmed=true)
        confirm_needed = self.client.post(
            "/execute",
            json={"command": "python3 -m venv env_demo", "workspacePath": str(self.tmp)},
        )
        self.assertEqual(confirm_needed.status_code, 200)
        self.assertTrue(confirm_needed.get_json()["requires_confirmation"])

    def test_07_extensibility_add_elixir_without_core_code_change(self) -> None:
        """Membuktikan bahasa baru (Elixir) + template baru bisa ditambah tanpa ubah kode Python."""
        kb_data = json.loads(self.kb_copy.read_text(encoding="utf-8"))
        kb_data["languages"]["elixir"] = {
            "display_name": "Elixir",
            "file_ext": ".ex",
            "vscode_ids": ["elixir"],
            "aliases": ["elixir", "ex"],
            "keywords": ["elixir", "genserver", "defmodule", "pipe operator", "mix"],
            "run_cmd": "elixir",
            "project_cmd": "mix new",
            "comment_prefix": "#",
        }
        kb_data["entries"].append(
            {
                "id": "elixir_genserver_basic",
                "language": "elixir",
                "intent": "concurrency",
                "keywords": ["elixir", "genserver", "process", "state", "otp"],
                "question_examples": ["cara buat genserver di elixir"],
                "answer": "Gunakan perilaku `use GenServer` untuk membuat proses OTP ber-state di Elixir.",
                "code_template": "elixir_genserver",
                "tags": ["concurrency", "otp"],
                "min_sdk_version": "1.15.0",
                "source": "Knowledge Base Lokal",
            }
        )
        self.kb_copy.write_text(json.dumps(kb_data, indent=2), encoding="utf-8")

        ex_dir = self.templates_copy / "elixir"
        ex_dir.mkdir(parents=True, exist_ok=True)
        (ex_dir / "elixir_genserver.j2").write_text(
            "defmodule {{ class_name | default('CounterServer') }} do\n"
            "  use GenServer\n"
            "  def init(state), do: {:ok, state}\n"
            "end\n",
            encoding="utf-8",
        )

        # Reload via /sync (tanpa restart atau ubah kode Python!)
        self.client.post("/sync", json={"languages": [], "include_packages": False})
        resp = self.client.post(
            "/chat", json={"message": "cara buat genserver class CacheServer di elixir"}
        ).get_json()
        self.assertEqual(resp["analysis"]["language"], "elixir")
        self.assertIn("defmodule CacheServer", resp["code"])

    def test_08_kotlin_mobile_flutter_bridge_and_sdk_sync(self) -> None:
        """Memverifikasi dukungan penuh Kotlin: Flutter MethodChannel, Jetpack Compose, Coroutines, file .kt, dan SDK sync."""
        # 1. Pertanyaan Flutter + Kotlin MethodChannel harus mendeteksi Kotlin dan merender MainActivity.kt
        mc = self.client.post(
            "/chat",
            json={"message": "cara buat methodchannel kotlin untuk flutter"},
        ).get_json()
        self.assertEqual(mc["analysis"]["language"], "kotlin")
        self.assertIn("MethodChannel", mc["code"])
        self.assertIn("FlutterActivity", mc["code"])

        # 2. Jetpack Compose UI
        compose = self.client.post(
            "/chat",
            json={"message": "buat tampilan layar jetpack compose class ProfileScreen di kotlin"},
        ).get_json()
        self.assertEqual(compose["analysis"]["language"], "kotlin")
        self.assertIn("@Composable", compose["code"])
        self.assertIn("fun ProfileScreen", compose["code"])

        # 3. Context-aware file aktif .kt ("buat fungsi baca file json")
        kt_ctx = self.client.post(
            "/chat",
            json={
                "message": "buat fungsi baca file json bernama loadAppConfig",
                "context": {"languageId": "kotlin", "fileName": "ConfigReader.kt"},
            },
        ).get_json()
        self.assertEqual(kt_ctx["analysis"]["language"], "kotlin")
        self.assertIn("fun loadAppConfig", kt_ctx["code"])
        self.assertIn("readText", kt_ctx["code"])

        # 4. Local Knowledge Sync parser .kt (@Composable + @Deprecated ReplaceWith)
        fake_kt_sdk = self.tmp / "kotlin_android_sdk"
        src_dir = fake_kt_sdk / "src" / "main" / "kotlin"
        src_dir.mkdir(parents=True)
        (src_dir / "ComposeWidgets.kt").write_text(
            "/** Komponen navigasi modern untuk aplikasi Android Compose. */\n"
            "@Composable\n"
            "fun AdaptiveNavBar(selectedIndex: Int) {}\n\n"
            "/** Komponen bar lama. */\n"
            '@Deprecated("Gunakan AdaptiveNavBar", replaceWith = ReplaceWith("AdaptiveNavBar(0)"))\n'
            "@Composable\n"
            "fun OldBottomBar() {}\n",
            encoding="utf-8",
        )

        sync_res = self.client.post(
            "/sync",
            json={
                "custom_sdk_paths": {"kotlin": str(fake_kt_sdk)},
                "version_overrides": {"kotlin": "2.1.0"},
                "languages": ["kotlin"],
                "include_packages": False,
            },
        ).get_json()
        self.assertEqual(sync_res["status"], "ok")
        self.assertGreaterEqual(sync_res["synced_languages"][0]["symbols_indexed"], 2)

        # Query simbol @Composable baru
        q_new = self.client.post(
            "/chat", json={"message": "jelaskan AdaptiveNavBar di kotlin"}
        ).get_json()
        self.assertIn("AdaptiveNavBar", q_new["answer"])
        self.assertTrue(any("Kotlin SDK 2.1.0" in s["label"] for s in q_new["sources"]))

        # Query simbol @Deprecated dengan ReplaceWith
        q_dep = self.client.post(
            "/chat", json={"message": "apa itu OldBottomBar di kotlin"}
        ).get_json()
        self.assertTrue(len(q_dep["deprecated_warnings"]) >= 1)
        self.assertIn("AdaptiveNavBar", q_dep["deprecated_warnings"][0]["replacement"])

    def test_09_brain_memory_image_analysis_and_cache_clear(self) -> None:
        """Memverifikasi memori sesi brain/, analisis gambar lokal Pillow+NumPy, dan pembersihan cache."""
        import base64
        import io
        from PIL import Image, ImageDraw

        sid = "test_session_brain"

        # 1. Kirim chat pertama dengan konteks Kotlin agar tersimpan di brain/
        first = self.client.post(
            "/chat",
            json={
                "session_id": sid,
                "message": "buat tampilan layar jetpack compose di kotlin",
                "context": {
                    "attachedFiles": [
                        {
                            "fileName": "HomeScreen.kt",
                            "relativePath": "app/HomeScreen.kt",
                            "filePath": str(self.tmp / "HomeScreen.kt"),
                            "languageId": "kotlin",
                        }
                    ]
                },
            },
        ).get_json()
        self.assertEqual(first["brain_context"]["session_id"], sid)
        self.assertEqual(first["brain_context"]["turns_count"], 1)
        self.assertIn("HomeScreen.kt", first["brain_context"]["recent_files"])

        # Catat file accepted ke brain
        rec = self.client.post(
            "/brain/record-accept",
            json={"session_id": sid, "file_path": str(self.tmp / "HomeScreen.kt"), "mode": "modify"},
        )
        self.assertEqual(rec.status_code, 200)

        # 2. Tanya memori konteks sesi ("tadi bahas apa") -> harus ingat HomeScreen.kt & kotlin
        mem = self.client.post(
            "/chat",
            json={"session_id": sid, "message": "tadi bahas apa dan file apa yang terakhir diubah?"},
        ).get_json()
        self.assertIn("HomeScreen.kt", mem["answer"])
        self.assertIn("kotlin", mem["answer"].lower())

        # 3. Buat screenshot dummy (Dark Mode + area merah error) dan kirim lewat /chat
        img = Image.new("RGB", (360, 720), color=(24, 28, 36))
        draw = ImageDraw.Draw(img)
        draw.rectangle([20, 40, 340, 120], fill=(220, 40, 40))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64_img = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

        img_resp = self.client.post(
            "/chat",
            json={
                "session_id": sid,
                "message": "analisis screenshot UI ini",
                "images": [{"fileName": "ui_error.png", "mimeType": "image/png", "dataBase64": b64_img}],
                "cache_threshold_mb": 0.0001,
            },
        ).get_json()
        self.assertEqual(img_resp["status"], "ok")
        self.assertFalse(img_resp["needs_clarification"])
        self.assertIn("360 × 720 px", img_resp["answer"])
        self.assertIn("Dark Mode", img_resp["answer"])
        self.assertIn("Portrait", img_resp["answer"])
        self.assertIn("merah", img_resp["answer"].lower())
        self.assertTrue(img_resp["brain_context"]["exceeds_threshold"])

        # 4. Cek /brain/stats dan bersihkan cache media + semua cache
        stats = self.client.get("/brain/stats?threshold_mb=0.0001").get_json()
        self.assertGreaterEqual(stats["media_files_count"], 1)
        self.assertGreater(stats["media_bytes"], 0)
        self.assertTrue(stats["exceeds_threshold"])

        cleared_media = self.client.post("/brain/clear", json={"scope": "media"}).get_json()
        self.assertGreaterEqual(cleared_media["removed_files"], 1)
        self.assertEqual(cleared_media["stats_after"]["media_files_count"], 0)

        cleared_all = self.client.post("/brain/clear", json={"scope": "all_cache"}).get_json()
        self.assertEqual(cleared_all["stats_after"]["sessions_count"], 0)

    def test_10_cross_platform_os_navigator_and_reference_project(self) -> None:
        """Memverifikasi navigasi folder OS lintas platform, memori posisi current_dir, auto-index proyek referensi, & blokir file sensitif."""
        sid = "test_os_nav"

        # 1. GET /os/info mengembalikan OS label dan home_dir
        os_info = self.client.get(f"/os/info?session_id={sid}").get_json()
        self.assertEqual(os_info["status"], "ok")
        self.assertTrue(os_info["os_label"])
        self.assertTrue(os_info["home_dir"])

        # 2. Buat struktur folder simulasi OS (Documents/Programming/flutter_wallet_demo)
        fake_docs = self.tmp / "FakeDocs"
        proj_dir = fake_docs / "Programming" / "flutter_wallet_demo"
        (proj_dir / "lib").mkdir(parents=True)
        (proj_dir / "pubspec.yaml").write_text(
            "name: flutter_wallet_demo\ndependencies:\n  flutter:\n    sdk: flutter\n  dio: ^5.0.0\n",
            encoding="utf-8",
        )
        (proj_dir / "lib" / "wallet_service.dart").write_text(
            "/// Service dompet digital lokal untuk mengelola saldo transaksi.\n"
            "class WalletBalanceService {\n"
            "  int getBalance() => 100000;\n"
            "}\n",
            encoding="utf-8",
        )
        (proj_dir / ".env").write_text("SECRET_KEY=top_secret_123\n", encoding="utf-8")

        # 3. Arahkan ke folder induk FakeDocs lewat chat -> harus mengingat posisi current_dir di brain
        nav1 = self.client.post(
            "/chat",
            json={"session_id": sid, "message": f"arahkan ke folder {fake_docs}"},
        ).get_json()
        self.assertIn("Programming/", nav1["answer"])
        self.assertEqual(nav1["brain_context"]["current_dir"], str(fake_docs.resolve()))

        # 4. Tanya posisi sekarang -> harus ingat berada di FakeDocs
        where = self.client.post(
            "/chat",
            json={"session_id": sid, "message": "lagi di folder mana sekarang?"},
        ).get_json()
        self.assertIn(str(fake_docs.resolve()), where["answer"])

        # 5. Masuk berantai ke Programming -> lalu baca proyek flutter_wallet_demo
        nav2 = self.client.post(
            "/chat",
            json={"session_id": sid, "message": "masuk ke folder Programming"},
        ).get_json()
        self.assertIn("flutter_wallet_demo", nav2["answer"])
        self.assertIn("Flutter", nav2["answer"])

        nav3 = self.client.post(
            "/chat",
            json={"session_id": sid, "message": "baca proyek flutter_wallet_demo"},
        ).get_json()
        self.assertIn("flutter_wallet_demo", nav3["answer"])
        self.assertIn("dio", nav3["answer"])
        self.assertIn("Otomatis Di-Index", nav3["answer"])

        # 6. Tanya class dari proyek referensi tersebut -> langsung ketemu dari indeks lokal!
        q_ref = self.client.post(
            "/chat",
            json={"session_id": sid, "message": "jelaskan WalletBalanceService di dart"},
        ).get_json()
        self.assertIn("WalletBalanceService", q_ref["answer"])
        self.assertTrue(any("wallet_service.dart" in s["label"] for s in q_ref["sources"]))

        # 7. Keamanan: membaca .env harus ditolak!
        blocked_env = self.client.post(
            "/os/read",
            json={"session_id": sid, "path": str(proj_dir / ".env")},
        )
        self.assertEqual(blocked_env.status_code, 400)
        self.assertIn("diblokir", blocked_env.get_json()["error"].lower())

    def test_11_feature_flags_error_analyzer_specs_and_compare(self) -> None:
        """Memverifikasi /system/specs, Mobile Error Analyzer (Flutter & Kotlin), serta Feature Flags Classic vs Compare."""
        # 1. Cek endpoint /system/specs
        specs = self.client.get("/system/specs").get_json()
        self.assertEqual(specs["status"], "ok")
        self.assertGreater(specs["cpu"]["logical_cores"], 0)
        self.assertTrue(specs["recommendation"]["recommended_model"])

        # 2. Mobile Error Analyzer: Flutter RenderFlex overflow (Opsi 1 Classic)
        err_flutter = self.client.post(
            "/chat",
            json={
                "message": "A RenderFlex overflowed by 48 pixels on the right di Flutter",
                "engine_mode": "classic",
                "online_docs_enabled": False,
            },
        ).get_json()
        self.assertTrue(err_flutter["flags"]["error_analyzer_hit"])
        self.assertEqual(err_flutter["flags"]["engine_mode"], "classic")
        self.assertEqual(err_flutter["flags"]["engine_used"], "classic_local")
        self.assertIn("Expanded", err_flutter["code"])

        # 3. Mobile Error Analyzer: Kotlin NetworkOnMainThreadException
        err_kt = self.client.post(
            "/chat",
            json={
                "message": "android.os.NetworkOnMainThreadException saat panggil API di Kotlin",
                "engine_mode": "classic",
            },
        ).get_json()
        self.assertTrue(err_kt["flags"]["error_analyzer_hit"])
        self.assertIn("Dispatchers.IO", err_kt["code"])

        # 4. Compare Mode (Opsi 1 vs Opsi 2) dengan port Ollama tidak aktif -> tetap rapi & terukur
        cmp_res = self.client.post(
            "/chat",
            json={
                "message": "setState() called after dispose() di Flutter 3.50",
                "engine_mode": "compare",
                "online_docs_enabled": False,
                "ollama_model": "qwen2.5-coder:1.5b",
                "ollama_url": "http://127.0.0.1:19999",
            },
        ).get_json()
        self.assertEqual(cmp_res["flags"]["engine_mode"], "compare")
        self.assertIn("comparison", cmp_res)
        self.assertIn("OPSI 1", cmp_res["comparison"]["option1_classic"]["flag_label"])
        self.assertIn("mounted", cmp_res["comparison"]["option1_classic"]["code"])
        self.assertIn("OPSI 2", cmp_res["comparison"]["option2_ollama"]["flag_label"])
        self.assertFalse(cmp_res["comparison"]["option2_ollama"]["available"])
        self.assertIn("ollama serve", cmp_res["comparison"]["option2_ollama"]["error"])

        # 5. Parser respons Ollama: blok ```bahasa pada sapaan TIDAK boleh bikin file generated_bahasa.txt
        from local_llm_client import parse_llm_response

        ans_greet, code_greet, lang_greet = parse_llm_response(
            "```bahasa\nHalo! Apa yang bisa saya bantu hari ini?\n```",
            user_message="hello apakah bisa bahasa indonesia ?",
        )
        self.assertEqual(ans_greet, "Halo! Apa yang bisa saya bantu hari ini?")
        self.assertEqual(code_greet, "")
        self.assertEqual(lang_greet, "")

        # Perintah terminal ```bash tidak boleh memicu staging file .sh saat bukan permintaan skrip
        ans_sh, code_sh, _ = parse_llm_response(
            "Jalankan perintah berikut:\n\n```bash\nflutter pub get\n```",
            user_message="cara update paket flutter",
        )
        self.assertIn("flutter pub get", ans_sh)
        self.assertEqual(code_sh, "")

        # Kode pemrograman asli ```dart tetap diekstrak bersih
        ans_dart, code_dart, lang_dart = parse_llm_response(
            "Ini contoh widget stateless.\n\n```dart\nclass DemoCard extends StatelessWidget {}\n```",
            user_message="buat widget flutter DemoCard",
        )
        self.assertEqual(ans_dart, "Ini contoh widget stateless.")
        self.assertIn("class DemoCard", code_dart)
        self.assertEqual(lang_dart, "dart")

    def test_12_hardware_adaptive_model_catalog_and_tiers(self) -> None:
        """Memverifikasi katalog model coding Ollama adaptif lintas kelas hardware (CPU -> RTX 8GB -> Mac M3 Pro -> RTX 4090)."""
        from system_profiler import SystemProfiler

        profiler = SystemProfiler()

        # 1. Endpoint live /system/specs harus menyertakan hardware_fingerprint, inference_profile, dan model_catalog
        live = self.client.get("/system/specs").get_json()
        self.assertEqual(live["status"], "ok")
        self.assertTrue(live["hardware_fingerprint"])
        self.assertIn("inference_profile", live["recommendation"])
        self.assertGreaterEqual(len(live["recommendation"]["model_catalog"]), 6)

        # 2. Simulasi Laptop Sekarang: CPU-Only 15 GB RAM -> rekomendasi 1.5b; 7b/14b/16b/32b TERKUNCI & tidak bisa diunduh
        rec_cpu = profiler.recommend_models(
            ram={"total_gb": 15.0, "available_gb": 6.0},
            gpu={"name": "Intel UHD 620", "has_discrete_gpu": False, "vram_gb": 0.0, "accelerator": "CPU Only"},
            installed_models=[{"name": "qwen2.5-coder:1.5b", "size_gb": 0.99}],
        )
        self.assertEqual(rec_cpu["tier_id"], 1)
        self.assertEqual(rec_cpu["recommended_model"], "qwen2.5-coder:1.5b")
        self.assertEqual(rec_cpu["inference_profile"]["num_ctx"], 2048)
        sup_cpu_ids = [m["id"] for m in rec_cpu["supported_models"]]
        locked_cpu_ids = [m["id"] for m in rec_cpu["locked_models"]]
        self.assertEqual(sup_cpu_ids[0], "qwen2.5-coder:1.5b")
        self.assertIn("qwen2.5-coder:0.5b", sup_cpu_ids)
        self.assertIn("qwen2.5-coder:3b", sup_cpu_ids)
        self.assertNotIn("qwen2.5-coder:7b", sup_cpu_ids)
        self.assertIn("qwen2.5-coder:7b", locked_cpu_ids)
        self.assertIn("qwen2.5-coder:32b", locked_cpu_ids)
        cat_cpu = {m["id"]: m for m in rec_cpu["model_catalog"]}
        self.assertTrue(cat_cpu["qwen2.5-coder:1.5b"]["installed"])
        self.assertTrue(cat_cpu["qwen2.5-coder:1.5b"]["can_download"])
        self.assertFalse(cat_cpu["qwen2.5-coder:7b"]["can_download"])
        self.assertEqual(cat_cpu["qwen2.5-coder:7b"]["pull_command"], "")

        # 3. Simulasi Ganti Laptop RTX 4060 8 GB VRAM -> otomatis buka qwen2.5-coder:7b (supported & can_download=True)
        rec_rtx8 = profiler.recommend_models(
            ram={"total_gb": 16.0, "available_gb": 10.0},
            gpu={"name": "NVIDIA RTX 4060", "has_discrete_gpu": True, "vram_gb": 8.0, "accelerator": "NVIDIA CUDA"},
        )
        self.assertEqual(rec_rtx8["tier_id"], 3)
        self.assertEqual(rec_rtx8["recommended_model"], "qwen2.5-coder:7b")
        self.assertEqual(rec_rtx8["inference_profile"]["num_ctx"], 4096)
        sup_rtx8_ids = [m["id"] for m in rec_rtx8["supported_models"]]
        self.assertIn("qwen2.5-coder:7b", sup_rtx8_ids)
        self.assertNotIn("qwen2.5-coder:32b", sup_rtx8_ids)
        cat_rtx8 = {m["id"]: m for m in rec_rtx8["model_catalog"]}
        self.assertTrue(cat_rtx8["qwen2.5-coder:7b"]["can_download"])
        self.assertFalse(cat_rtx8["qwen2.5-coder:32b"]["can_download"])

        # 4. Simulasi MacBook Pro M3 Pro 36 GB Unified Memory -> otomatis rekomendasi qwen2.5-coder:14b (num_ctx 8192)
        rec_mac = profiler.recommend_models(
            ram={"total_gb": 36.0, "available_gb": 24.0},
            gpu={"name": "Apple M3 Pro", "has_discrete_gpu": True, "is_unified_memory": True, "vram_gb": 25.9, "accelerator": "Apple Metal (Unified)"},
        )
        self.assertEqual(rec_mac["tier_id"], 4)
        self.assertEqual(rec_mac["recommended_model"], "qwen2.5-coder:14b")
        self.assertEqual(rec_mac["inference_profile"]["num_ctx"], 8192)

        # 5. Simulasi Workstation RTX 4090 24 GB VRAM -> otomatis rekomendasi qwen2.5-coder:32b
        rec_4090 = profiler.recommend_models(
            ram={"total_gb": 64.0, "available_gb": 48.0},
            gpu={"name": "NVIDIA RTX 4090", "has_discrete_gpu": True, "vram_gb": 24.0, "accelerator": "NVIDIA CUDA"},
        )
        self.assertEqual(rec_4090["tier_id"], 5)
        self.assertEqual(rec_4090["recommended_model"], "qwen2.5-coder:32b")
        self.assertEqual(rec_4090["inference_profile"]["num_predict"], 2048)

    def test_13_attached_file_inspector_exact_line_count_and_rag_grounding(self) -> None:
        """Memverifikasi inspeksi file @mention (hitung baris eksak 63 baris, struktur HTML, & RAG grounding anti-halusinasi)."""
        from file_inspector import format_rag_context

        # Buat file cobaa.html persis 63 baris
        html_lines = [
            "<!DOCTYPE html>",
            '<html lang="id">',
            "<head>",
            '  <meta charset="UTF-8" />',
            "  <title>Cobaa</title>",
            "  <style>",
            "    body { margin: 20px; }",
        ]
        # Tambah baris CSS hingga total menjadi tepat 63 baris
        for i in range(44):
            html_lines.append(f"    .item-{i} {{ padding: {i}px; }}")
        html_lines.extend(
            [
                "  </style>",
                "</head>",
                "<body>",
                '  <main class="card">',
                "    <h1>Cobaa</h1>",
                '    <button class="btn">Uji</button>',
                "  </main>",
                "  <script>",
                "    console.log('ready');",
                "  </script>",
                "</body>",
                "</html>",
            ]
        )
        self.assertEqual(len(html_lines), 63)
        html_content = "\n".join(html_lines)

        # 1. Opsi 1 (Classic Local) harus langsung menjawab tepat 63 baris & tanpa membuat proposed_change
        res = self.client.post(
            "/chat",
            json={
                "message": "hallo bisa cek di @cobaa.html ada berapa line code ?",
                "engine_mode": "classic",
                "context": {
                    "attachedFiles": [
                        {
                            "fileName": "cobaa.html",
                            "relativePath": "cobaa.html",
                            "filePath": str(self.tmp / "cobaa.html"),
                            "languageId": "html",
                            "content": html_content,
                        }
                    ]
                },
            },
        ).get_json()
        self.assertEqual(res["status"], "ok")
        self.assertFalse(res["needs_clarification"])
        self.assertIn("63 baris", res["answer"])
        self.assertIn("<style>", res["answer"])
        self.assertEqual(res["code"], "")
        self.assertIsNone(res["proposed_change"])

        # 2. RAG grounding untuk Opsi 2 (Ollama) harus menyertakan fakta pasti "Total baris: 63 baris" & nomor baris
        rag = format_rag_context(html_content, "cobaa.html", language="html")
        self.assertIn("Total baris: 63 baris", rag)
        self.assertIn("63 | </html>", rag)

        # 3. Pertanyaan ubah @cobaa.html tetap masuk HTML Transformer (tidak dibajak inspektor)
        edit_res = self.client.post(
            "/chat",
            json={
                "message": "ubah @cobaa.html jadi dark mode",
                "engine_mode": "classic",
                "context": {
                    "attachedFiles": [
                        {
                            "fileName": "cobaa.html",
                            "relativePath": "cobaa.html",
                            "filePath": str(self.tmp / "cobaa.html"),
                            "languageId": "html",
                            "content": html_content,
                        }
                    ]
                },
            },
        ).get_json()
        self.assertTrue(edit_res["code"])
        self.assertIsNotNone(edit_res["proposed_change"])

    def test_14_cross_platform_rapidocr_and_image_data_reading(self) -> None:
        """Memverifikasi RapidOCR bawaan Python lintas OS membaca teks & error nyata dari screenshot Dark Mode."""
        import base64
        import io
        from PIL import Image, ImageDraw, ImageFont

        # Buat screenshot Dark Mode bertuliskan daftar perubahan file (mirip IDE)
        img = Image.new("RGB", (640, 220), color=(33, 37, 43))
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 22)
        except Exception:
            font = ImageFont.load_default()

        draw.text((24, 24), "server.py  +12  -2", fill=(230, 237, 243), font=font)
        draw.text((24, 72), "local_llm_client.py  +5  -1", fill=(230, 237, 243), font=font)
        draw.text((24, 130), "2 Files With Changes   Accept all", fill=(90, 210, 120), font=font)

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64 = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

        res = self.client.post(
            "/chat",
            json={
                "session_id": "test_ocr_cross_os",
                "message": "bisa baca gambar ini jelasin ?",
                "engine_mode": "classic",
                "images": [{"fileName": "ide_changes.png", "mimeType": "image/png", "dataBase64": b64}],
            },
        ).get_json()
        self.assertEqual(res["status"], "ok")
        self.assertFalse(res["needs_clarification"])
        an = res["image_analyses"][0]
        self.assertTrue(an["ocr_available"])
        self.assertIn("RapidOCR", an["ocr_engine"])
        self.assertTrue(an["ocr_text"])
        self.assertIn("server.py", an["ocr_text"].lower())
        self.assertIn("server.py", res["answer"].lower())
        self.assertNotIn("sudo apt install", res["answer"].lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)

