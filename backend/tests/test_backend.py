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
        if (BACKEND_DIR / "knowledge").is_dir():
            shutil.copytree(BACKEND_DIR / "knowledge", self.tmp / "knowledge")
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

    def test_15_web_scraper_general_qa_and_references(self) -> None:
        """Memverifikasi percakapan natural Opsi 1 (tanpa StackOverflow acak), HTML web scraper aman, dan model general."""
        from online_docs import OnlineDocsFetcher, extract_readable_html
        from system_profiler import SystemProfiler

        # 1. "bisa bahasa indonesia ?" di Opsi 1 (bahkan saat online_docs_enabled=True) harus dijawab natural tanpa StackOverflow!
        res = self.client.post(
            "/chat",
            json={
                "message": "bisa bahasa indonesia ?",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {"languageId": "html", "fileName": "cobaa.html"},
            },
        ).get_json()
        self.assertEqual(res["status"], "ok")
        self.assertFalse(res["needs_clarification"])
        self.assertIn("bahasa indonesia", res["answer"].lower())
        self.assertEqual(res["web_references"], [])
        self.assertNotIn("asynctask", res["answer"].lower())

        # 2. Live HTML Page Scraper mengekstrak judul + isi bersih, membuang script/nav, & menolak CAPTCHA tanpa bypass
        sample_html = (
            "<html><head><title>Flutter 3.50 Release Notes</title>"
            "<style>body{color:red;}</style><script>alert(1)</script></head>"
            "<body><nav>Home Docs Blog</nav><main><h1>Flutter 3.50</h1>"
            "<p>Flutter 3.50 introduces faster Impeller rendering and Dart 3.14 improvements for mobile apps.</p>"
            "<p>Developers can upgrade using flutter upgrade on the stable channel.</p>"
            "</main><footer>Cookie policy</footer></body></html>"
        )
        scraped = extract_readable_html(sample_html)
        self.assertTrue(scraped["ok"])
        self.assertFalse(scraped["blocked"])
        self.assertIn("Flutter 3.50", scraped["title"])
        self.assertIn("Impeller", scraped["excerpt"])
        self.assertNotIn("alert(1)", scraped["excerpt"])
        self.assertNotIn("Cookie policy", scraped["excerpt"])

        captcha_html = "<html><title>Just a moment...</title><body>Please verify you are human (CAPTCHA).</body></html>"
        cap_res = extract_readable_html(captcha_html)
        self.assertFalse(cap_res["ok"])
        self.assertTrue(cap_res["blocked"])

        # 3. Format RAG sitasi [1] dari hasil scraping web
        rag = OnlineDocsFetcher.format_rag_context(
            {
                "results": [
                    {
                        "title": "Flutter 3.50 Release Notes",
                        "domain": "docs.flutter.dev",
                        "scraped_excerpt": scraped["excerpt"],
                    }
                ]
            }
        )
        self.assertIn("[1] Flutter 3.50 Release Notes", rag)
        self.assertIn("Impeller", rag)

        # 4. Katalog hardware menyertakan model general+coding (qwen2.5:1.5b) pada Tier 1
        prof = SystemProfiler()
        rec_t1 = prof.recommend_models(
            ram={"total_gb": 15.0, "available_gb": 6.0},
            gpu={"name": "Intel UHD 620", "has_discrete_gpu": False, "vram_gb": 0.0, "accelerator": "CPU Only"},
        )
        sup_ids = [m["id"] for m in rec_t1["supported_models"]]
        self.assertIn("qwen2.5:1.5b", sup_ids)

    def test_16_local_os_path_with_spaces_never_leaks_to_web(self) -> None:
        """Memverifikasi path lokal berspasi (mis. /tmp/.../Music/Best Solawat) selalu di-scan lokal, TIDAK bocor ke Web Search."""
        music_dir = self.tmp / "Music" / "Best Solawat"
        music_dir.mkdir(parents=True)
        (music_dir / "01_Sholawat_Jibril.mp3").write_bytes(b"MP3DATA" * 1024)
        (music_dir / "02_Ya_Habibal_Qolbi.mp3").write_bytes(b"MP3DATA" * 2048)

        # 1. Phrasing persis seperti user: "bisa tau di dalam ini ada apa : <path berspasi>" + online_docs_enabled=True
        res = self.client.post(
            "/chat",
            json={
                "session_id": "test_local_first",
                "message": f"bisa tau di dalam ini ada apa : {music_dir}",
                "engine_mode": "classic",
                "online_docs_enabled": True,
            },
        ).get_json()
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["analysis"]["intent"], "os_navigation")
        self.assertFalse(res["flags"]["online_docs_used"])
        self.assertEqual(res["web_references"], [])
        self.assertIn("01_Sholawat_Jibril.mp3", res["answer"])
        self.assertIn("02_Ya_Habibal_Qolbi.mp3", res["answer"])
        self.assertIn("2` file", res["answer"])

        # 2. Path lokal yang TIDAK ada di disk -> jawab jujur lokal + isi folder induk, TIDAK bocor ke Web Search!
        missing_path = self.tmp / "Music" / "Folder Tidak Ada"
        res_miss = self.client.post(
            "/chat",
            json={
                "session_id": "test_local_first",
                "message": f"bisa tau di dalam ini ada apa : {missing_path}",
                "engine_mode": "classic",
                "online_docs_enabled": True,
            },
        ).get_json()
        self.assertEqual(res_miss["status"], "ok")
        self.assertFalse(res_miss["flags"]["online_docs_used"])
        self.assertEqual(res_miss["web_references"], [])
        self.assertIn("tidak ditemukan", res_miss["answer"].lower())
        self.assertIn("Best Solawat/", res_miss["answer"])

        # 3. Tanya spek komputer lokal -> jawab dari Local System Profiler tanpa Web Search!
        res_spec = self.client.post(
            "/chat",
            json={
                "session_id": "test_local_first",
                "message": "spek laptop saya apa?",
                "engine_mode": "classic",
                "online_docs_enabled": True,
            },
        ).get_json()
        self.assertEqual(res_spec["analysis"]["intent"], "system_info")
        self.assertFalse(res_spec["flags"]["online_docs_used"])
        self.assertIn("CPU", res_spec["answer"])
        self.assertIn("RAM", res_spec["answer"])

    def test_17_multi_file_creator_and_recursive_gb_size(self) -> None:
        """Memverifikasi pembuatan banyak file baru sekaligus (index.html & try.json) tanpa Web Search + hitung ukuran rekursif."""
        proj_dir = self.tmp / "hello_site"
        proj_dir.mkdir(parents=True)
        (proj_dir / "cobaa.html").write_text("<h1>Hello</h1>", encoding="utf-8")

        # 1. "buat file baru disini index.html dan try.json ?" dengan Web Search ON -> harus stage 2 file NEW, 0 web search!
        res = self.client.post(
            "/chat",
            json={
                "session_id": "test_create_multi",
                "message": "buat file baru disini index.html dan try.json ?",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {
                    "languageId": "html",
                    "fileName": "cobaa.html",
                    "filePath": str(proj_dir / "cobaa.html"),
                    "workspacePath": str(proj_dir),
                },
            },
        ).get_json()
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["analysis"]["intent"], "create_files")
        self.assertFalse(res["flags"]["online_docs_used"])
        self.assertEqual(res["web_references"], [])
        self.assertEqual(len(res["proposed_changes"]), 2)
        names = [p["file_name"] for p in res["proposed_changes"]]
        self.assertEqual(names, ["index.html", "try.json"])
        self.assertIn("<!DOCTYPE html>", res["proposed_changes"][0]["code"])
        self.assertIn("try.json", res["proposed_changes"][0]["code"])
        self.assertIn('"version"', res["proposed_changes"][1]["code"])
        self.assertEqual(res["proposed_changes"][0]["target_path"], str((proj_dir / "index.html").resolve()))
        self.assertEqual(res["proposed_changes"][1]["target_path"], str((proj_dir / "try.json").resolve()))

        # 2. Hitung ukuran rekursif folder dalam MB/GB ("total semua file disini : <dir> ada berapa GB ?")
        sub = proj_dir / "assets"
        sub.mkdir()
        (sub / "big.bin").write_bytes(b"X" * (2 * 1024 * 1024))
        res_sz = self.client.post(
            "/chat",
            json={
                "session_id": "test_create_multi",
                "message": f"total semua file disini : {proj_dir} ada berapa GB ?",
                "engine_mode": "classic",
                "online_docs_enabled": True,
            },
        ).get_json()
        self.assertEqual(res_sz["status"], "ok")
        self.assertFalse(res_sz["flags"]["online_docs_used"])
        self.assertIn("Total Ukuran Folder", res_sz["answer"])
        self.assertIn("2.0 MB", res_sz["answer"])
        self.assertIn("assets/big.bin", res_sz["answer"])

    def test_18_selected_code_snippet_ast_explanation_and_rag(self) -> None:
        """Memverifikasi analisis potongan kode terpilih (Ctrl+L -> server.py#L2000-2008) oleh Python AST & RAG grounding."""
        from file_inspector import format_snippet_rag_context

        snippet_code = (
            "report = version_tracker.sync(\n"
            "    force=force,\n"
            "    workspace_path=workspace_path,\n"
            "    custom_sdk_paths=custom_sdk_paths,\n"
            "    version_overrides=version_overrides,\n"
            "    target_languages=target_languages,\n"
            "    include_packages=include_packages,\n"
            ")\n"
            "return jsonify(report)"
        )
        snippet_obj = {
            "id": "server.py:2000-2008",
            "fileName": "server.py",
            "relativePath": "backend/server.py",
            "filePath": str(self.tmp / "server.py"),
            "languageId": "python",
            "startLine": 2000,
            "endLine": 2008,
            "content": snippet_code,
        }

        res = self.client.post(
            "/chat",
            json={
                "session_id": "test_sel_snippet",
                "message": "jelaskan kode ini maksudnya apa?",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {
                    "languageId": "python",
                    "fileName": "server.py",
                    "selectedSnippets": [snippet_obj],
                },
            },
        ).get_json()
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["analysis"]["intent"], "explain_selection")
        self.assertFalse(res["flags"]["online_docs_used"])
        self.assertIn("server.py#L2000-2008", res["answer"])
        self.assertIn("version_tracker.sync", res["answer"])
        self.assertIn("jsonify", res["answer"])
        self.assertIn("include_packages", res["answer"])

        rag = format_snippet_rag_context([snippet_obj])
        self.assertIn("server.py#L2000-2008", rag)
        self.assertIn("2000 | report = version_tracker.sync(", rag)
        self.assertIn("2008 | return jsonify(report)", rag)

    def test_19_deep_css_and_flutter_cubit_snippet_explainer(self) -> None:
        """Memverifikasi penjelasan mendalam Opsi 1 untuk blok CSS (.card) dan Flutter Cubit/BLoC."""
        # 1. Blok CSS .card di cobaa.html#L26-34 (persis seperti pertanyaan user)
        css_card = (
            ".card {\n"
            "  max-width: 680px;\n"
            "  margin: 24px auto;\n"
            "  padding: 24px;\n"
            "  background: #ffffff;\n"
            "  color: #1e293b;\n"
            "  border-radius: 10px;\n"
            "  border: 1px solid rgba(148, 163, 184, 0.25);\n"
            "}"
        )
        res_css = self.client.post(
            "/chat",
            json={
                "message": "dibagian ini berfungsi untuk apa ?",
                "engine_mode": "classic",
                "context": {
                    "languageId": "html",
                    "fileName": "cobaa.html",
                    "selectedSnippets": [
                        {
                            "id": "cobaa.html:26-34",
                            "fileName": "cobaa.html",
                            "relativePath": "cobaa.html",
                            "languageId": "html",
                            "startLine": 26,
                            "endLine": 34,
                            "content": css_card,
                        }
                    ],
                },
            },
        ).get_json()
        self.assertIn("max-width: 680px", res_css["answer"])
        self.assertIn("menengahkan", res_css["answer"].lower())
        self.assertIn("border-radius: 10px", res_css["answer"])

        # 2. Blok Flutter Cubit (extends Cubit + async await + emit + copyWith + fold + warning isClosed)
        cubit_code = (
            "class AuthCubit extends Cubit<AuthState> {\n"
            "  AuthCubit(this._loginUseCase) : super(const AuthState.initial());\n"
            "  final LoginUseCase _loginUseCase;\n\n"
            "  Future<void> login(String email, String pass) async {\n"
            "    emit(state.copyWith(isLoading: true));\n"
            "    final result = await _loginUseCase(email, pass);\n"
            "    result.fold(\n"
            "      (failure) => emit(state.copyWith(isLoading: false, error: failure.message)),\n"
            "      (user) => emit(state.copyWith(isLoading: false, user: user)),\n"
            "    );\n"
            "  }\n"
            "}"
        )
        res_cubit = self.client.post(
            "/chat",
            json={
                "message": "jelaskan cubit ini kerjanya gimana?",
                "engine_mode": "classic",
                "context": {
                    "languageId": "dart",
                    "fileName": "auth_cubit.dart",
                    "selectedSnippets": [
                        {
                            "id": "auth_cubit.dart:1-14",
                            "fileName": "auth_cubit.dart",
                            "relativePath": "lib/features/auth/presentation/cubit/auth_cubit.dart",
                            "languageId": "dart",
                            "startLine": 1,
                            "endLine": 14,
                            "content": cubit_code,
                        }
                    ],
                },
            },
        ).get_json()
        self.assertIn("AuthCubit", res_cubit["answer"])
        self.assertIn("Cubit", res_cubit["answer"])
        self.assertIn("emit(", res_cubit["answer"])
        self.assertIn("copyWith", res_cubit["answer"])
        self.assertIn("fold", res_cubit["answer"])
        self.assertIn("isClosed", res_cubit["answer"])

        # 3. Pertanyaan umum Flutter Cubit / BLoC tanpa blok kode (dari Knowledge Base lokal)
        res_kb = self.client.post(
            "/chat",
            json={
                "message": "bedanya BlocBuilder, BlocListener, dan BlocConsumer di Flutter Cubit?",
                "engine_mode": "classic",
            },
        ).get_json()
        self.assertEqual(res_kb["status"], "ok")
        self.assertIn("BlocBuilder", res_kb["answer"])
        self.assertIn("BlocListener", res_kb["answer"])
        self.assertIn("BlocConsumer", res_kb["answer"])

        # 4. Template generator Flutter Cubit + Equatable
        res_tpl = self.client.post(
            "/chat",
            json={
                "message": "buat contoh cubit di flutter dengan equatable dan copywith",
                "engine_mode": "classic",
            },
        ).get_json()
        self.assertEqual(res_tpl["status"], "ok")
        self.assertIn("extends Cubit<", res_tpl["code"])
        self.assertIn("if (isClosed) return;", res_tpl["code"])

        # 5. Diagnosa error runtime Flutter Cubit (Cannot emit new states after calling close)
        res_err = self.client.post(
            "/chat",
            json={
                "message": "kenapa error Bad state: Cannot emit new states after calling close di Cubit?",
                "engine_mode": "classic",
            },
        ).get_json()
        self.assertEqual(res_err["status"], "ok")
        self.assertIn("isClosed", res_err["answer"])
        self.assertIn("if (isClosed) return;", res_err["code"])

    def test_20_phase1_browser_agent_real_recording_login_redaction_and_captcha_guard(self) -> None:
        """Tahap 1: Verifikasi Browser Agent (Playwright+Chrome lokal), video .webm, audit Console/404, login aman + redaksi password, & rem CAPTCHA."""
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from browser_agent import redact_credentials

        class _MockWebHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:  # noqa: D401
                return

            def do_GET(self) -> None:
                if self.path == "/missing-api":
                    self.send_response(404)
                    self.end_headers()
                    self.wfile.write(b"Not found")
                    return
                if self.path == "/dashboard":
                    html_doc = (
                        "<!DOCTYPE html><html lang='id'><head>"
                        "<meta name='viewport' content='width=device-width'>"
                        "<meta name='csrf-token' content='tok123'>"
                        "<title>Dashboard Test</title>"
                        "<style>:root { --tw-ring-color: #2563eb; }</style>"
                        "<script type='module' src='/build/assets/app-demo.js'></script>"
                        "</head><body class='bg-slate-50 rounded-lg'>"
                        "<nav><a href='/reports'>Data Laporan</a><a href='/logout'>Logout</a></nav>"
                        "<div class='apexcharts-canvas'></div>"
                        "<h1>Selamat Datang Admin</h1><p>Login sukses di dashboard.</p></body></html>"
                    )
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Server", "nginx/1.24.0")
                    self.send_header("Set-Cookie", "laravel_session=demo_sess; Path=/")
                    self.send_header("Set-Cookie", "XSRF-TOKEN=demo_xsrf; Path=/")
                    self.end_headers()
                    self.wfile.write(html_doc.encode("utf-8"))
                    return
                if self.path == "/reports":
                    html_doc = (
                        "<!DOCTYPE html><html lang='id'><head><title>Data Laporan</title></head>"
                        "<body><table class='dataTable'><tr><td>Ok</td></tr></table></body></html>"
                    )
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(html_doc.encode("utf-8"))
                    return
                if self.path == "/build/assets/app-demo.js":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/javascript")
                    self.end_headers()
                    self.wfile.write(b"window.Alpine = {};")
                    return
                if self.path == "/captcha":
                    html_doc = (
                        "<!DOCTYPE html><html><head><title>Just a moment...</title></head>"
                        "<body><h1>Verify you are human</h1><p>Cloudflare Turnstile security check.</p></body></html>"
                    )
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(html_doc.encode("utf-8"))
                    return
                # Halaman utama: form login + sengaja memicu console.error & HTTP 404
                html_doc = (
                    "<!DOCTYPE html><html><head><title>Login Demo App</title></head><body>"
                    "<h1>Demo Web</h1>"
                    "<form method='POST' action='/login'>"
                    "<input type='email' name='email' />"
                    "<input type='password' name='password' />"
                    "<button type='submit'>Login</button></form>"
                    "<script>console.error('Demo JS failure'); fetch('/missing-api');</script>"
                    "</body></html>"
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(html_doc.encode("utf-8"))

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                self.send_response(302)
                self.send_header("Location", "/dashboard")
                self.end_headers()

        srv = HTTPServer(("127.0.0.1", 0), _MockWebHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            # 1. Uji redaksi password
            self.assertNotIn("Rahasia123", redact_credentials("username: admin password: Rahasia123"))

            # 2. Uji chat end-to-end Browser Agent dengan URL + login + video recording + HTML artifact
            res = self.client.post(
                "/chat",
                json={
                    "session_id": "test_browser_phase1",
                    "message": f"coba analisis web ini http://127.0.0.1:{port}/ username: admin@demo.local password: RahasiaSuper123",
                    "engine_mode": "classic",
                    "browser_headless": True,
                },
            ).get_json()
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["analysis"]["intent"], "browser_audit")
            audit = res["browser_audit"]
            self.assertTrue(audit["ok"])
            self.assertTrue(audit["login"]["submitted"])
            self.assertIn("/dashboard", audit["final_url"])
            self.assertGreaterEqual(len(audit["console_errors"]), 1)
            self.assertGreaterEqual(len(audit["failed_requests"]), 1)
            self.assertTrue(Path(audit["video_path"]).exists())
            self.assertTrue(Path(audit["html_artifact_path"]).exists())
            self.assertTrue(audit["screenshot_data_url"].startswith("data:image/"))
            # Verifikasi Tech Stack Detector (Nginx, Laravel, Tailwind CSS, ApexCharts, Vite, DataTables) & eksplorasi aman /reports (bukan /logout!)
            self.assertIn("Laravel", res["answer"])
            self.assertIn("Nginx", res["answer"])
            self.assertIn("Tailwind CSS", res["answer"])
            self.assertIn("ApexCharts", res["answer"])
            self.assertIn("Vite", res["answer"])
            self.assertIn("DataTables", res["answer"])
            visited_urls = [vp["url"] for vp in audit.get("visited_pages", [])]
            self.assertTrue(any("/reports" in u for u in visited_urls))
            self.assertFalse(any("/logout" in u for u in visited_urls))

            # Pastikan password TIDAK PERNAH bocor ke memori Brain di disk!
            sess_data = self.client.get("/brain/sessions/test_browser_phase1").get_json()
            self.assertNotIn("RahasiaSuper123", str(sess_data))

            # 3. Uji rem keamanan CAPTCHA (wajib berhenti & tandai captcha_detected=True tanpa bypass)
            cap_res = self.client.post(
                "/browser/audit",
                json={
                    "url": f"http://127.0.0.1:{port}/captcha",
                    "session_id": "test_browser_phase1",
                    "headless": True,
                },
            ).get_json()
            self.assertTrue(cap_res["captcha_detected"])
            self.assertIn("verifikasi", cap_res["markdown"].lower())

            # 4. Endpoint daftar rekaman harus menampilkan sesi yang baru direkam
            rec_list = self.client.get("/browser/recordings").get_json()
            self.assertEqual(rec_list["status"], "ok")
            self.assertGreaterEqual(len(rec_list["recordings"]), 1)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_21_phase2_autonomous_coding_agent_workspace_cli_and_search(self) -> None:
        """Tahap 2: Verifikasi Autonomous Coding Agent (scan workspace Flutter/Python, grep simbol, CLI aman, & HTML artifact)."""
        proj = self.tmp / "demo_flutter_cubit_app"
        cubit_dir = proj / "lib" / "features" / "auth" / "presentation" / "cubit"
        cubit_dir.mkdir(parents=True)
        (proj / "pubspec.yaml").write_text("name: demo_app\ndependencies:\n  flutter_bloc: ^9.0.0\n", encoding="utf-8")
        (cubit_dir / "auth_cubit.dart").write_text(
            "class AuthCubit extends Cubit<AuthState> {\n  void loginUser() {}\n}\n",
            encoding="utf-8",
        )

        # 1. Jalankan agent lewat /chat untuk scan + cari simbol AuthCubit + CLI aman
        res = self.client.post(
            "/chat",
            json={
                "session_id": "test_agent_phase2",
                "message": "agent: audit proyek ini dan cari simbol AuthCubit di proyek ini",
                "engine_mode": "classic",
                "context": {"workspacePath": str(proj)},
            },
        ).get_json()
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["analysis"]["intent"], "coding_agent")
        self.assertGreaterEqual(len(res["agent_steps"]), 2)
        self.assertIn("Flutter / Dart", res["answer"])
        self.assertIn("auth_cubit.dart", res["answer"])
        self.assertTrue(Path(res["html_artifact_path"]).exists())

        # 2. Jalankan /agent/run dengan proyek Python + CLI python3 --version (pasti exit 0)
        py_proj = self.tmp / "demo_py_agent"
        py_proj.mkdir()
        (py_proj / "app.py").write_text("def greet():\n    return 'halo'\n", encoding="utf-8")
        res_run = self.client.post(
            "/agent/run",
            json={
                "goal": "Cek proyek Python lewat CLI",
                "workspacePath": str(py_proj),
                "cli_command": "python3 --version",
                "search_term": "greet",
            },
        ).get_json()
        self.assertEqual(res_run["status"], "ok")
        self.assertTrue(res_run["cli_result"]["success"])
        self.assertEqual(len(res_run["search_hits"]), 1)
        self.assertEqual(res_run["search_hits"][0]["file"], "app.py")

    def test_22_phase3_local_openai_compatible_engine_and_provider_probe(self) -> None:
        """Tahap 3: Verifikasi Engine Opsi 3 (Local/LAN OpenAI-Compatible: LM Studio/llama.cpp/Ollama /v1) + probe lokal."""
        import json as _json
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class _MockOpenAIHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                if self.path.endswith("/models"):
                    payload = {"data": [{"id": "qwen2.5-coder-14b-local"}]}
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(_json.dumps(payload).encode("utf-8"))
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                payload = {
                    "model": "qwen2.5-coder-14b-local",
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "Cubit sebaiknya mengecek `if (isClosed) return;` setelah `await`.\n\n```dart\nif (isClosed) return;\nemit(state.copyWith(isLoading: false));\n```",
                            }
                        }
                    ],
                }
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(_json.dumps(payload).encode("utf-8"))

        srv = HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            base_url = f"http://127.0.0.1:{port}/v1"
            # 1. Endpoint /providers/local mendeteksi server lokal kustom
            probe = self.client.get(f"/providers/local?custom_url={base_url}").get_json()
            self.assertEqual(probe["status"], "ok")
            custom_p = next((p for p in probe["providers"] if p["id"] == "custom_openai_compat"), None)
            self.assertIsNotNone(custom_p)
            self.assertTrue(custom_p["running"])
            self.assertIn("qwen2.5-coder-14b-local", custom_p["models"])

            # 2. Chat memakai engine_mode="external_llm" menuju server lokal OpenAI-compatible
            res = self.client.post(
                "/chat",
                json={
                    "session_id": "test_phase3_local_server",
                    "message": "jelaskan best practice emit setelah await di Flutter Cubit",
                    "engine_mode": "external_llm",
                    "external_llm_url": base_url,
                    "external_llm_model": "qwen2.5-coder-14b-local",
                },
            ).get_json()
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["flags"]["engine_used"], "external_llm")
            self.assertIn("isClosed", res["answer"])
            self.assertIn("emit(state.copyWith", res["code"])
            self.assertEqual(res["code_language"], "dart")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_23_unified_prompt_router_folders_markdown_tree_and_natural_agent(self) -> None:
        """Verifikasi auto-routing prompt alami: bikin folder, struktur dari @PLAN.md, preset Flutter Cubit, rekaman browser, & scan proyek."""
        ws = self.tmp / "scaffold_ws"
        ws.mkdir(parents=True)

        # 1. Bikin beberapa folder baru langsung dari prompt (tanpa Web Search!)
        res_dir = self.client.post(
            "/chat",
            json={
                "message": "buat folder baru components dan utils disini",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {"workspacePath": str(ws)},
            },
        ).get_json()
        self.assertEqual(res_dir["status"], "ok")
        self.assertEqual(res_dir["analysis"]["intent"], "create_structure")
        self.assertFalse(res_dir["flags"]["online_docs_used"])
        self.assertTrue((ws / "components").is_dir())
        self.assertTrue((ws / "utils").is_dir())

        # 2. Bikin struktur folder + file sesuai file @STRUKTUR.md (tree ASCII)
        md_content = (
            "# Struktur Fitur Auth\n"
            "```text\n"
            "lib/features/auth/\n"
            "├── data/\n"
            "│   └── models/\n"
            "│       └── auth_model.dart\n"
            "└── presentation/\n"
            "    ├── cubit/\n"
            "    │   ├── auth_cubit.dart\n"
            "    │   └── auth_state.dart\n"
            "    └── pages/\n"
            "        └── auth_page.dart\n"
            "```\n"
        )
        res_md = self.client.post(
            "/chat",
            json={
                "message": "bikin struktur folder dan file sesuai @STRUKTUR.md",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {
                    "workspacePath": str(ws),
                    "attachedFiles": [
                        {
                            "fileName": "STRUKTUR.md",
                            "relativePath": "STRUKTUR.md",
                            "filePath": str(ws / "STRUKTUR.md"),
                            "languageId": "markdown",
                            "content": md_content,
                        }
                    ],
                },
            },
        ).get_json()
        self.assertEqual(res_md["status"], "ok")
        self.assertEqual(res_md["analysis"]["intent"], "create_structure")
        self.assertFalse(res_md["flags"]["online_docs_used"])
        self.assertTrue((ws / "lib/features/auth/data/models").is_dir())
        self.assertTrue((ws / "lib/features/auth/presentation/cubit").is_dir())
        self.assertTrue((ws / "lib/features/auth/presentation/pages").is_dir())
        staged_names = [p["file_name"] for p in res_md["proposed_changes"]]
        self.assertIn("lib/features/auth/presentation/cubit/auth_cubit.dart", staged_names)
        self.assertIn("lib/features/auth/presentation/cubit/auth_state.dart", staged_names)
        cubit_prop = next(p for p in res_md["proposed_changes"] if p["file_name"].endswith("auth_cubit.dart"))
        self.assertIn("extends Cubit<AuthState>", cubit_prop["code"])
        self.assertIn("if (isClosed) return;", cubit_prop["code"])

        # 3. Preset struktur folder Flutter Cubit Clean Architecture langsung dari prompt
        res_preset = self.client.post(
            "/chat",
            json={
                "message": "buat struktur folder fitur order flutter cubit",
                "engine_mode": "classic",
                "context": {"workspacePath": str(ws)},
            },
        ).get_json()
        self.assertEqual(res_preset["analysis"]["intent"], "create_structure")
        self.assertTrue((ws / "lib/features/order/domain/usecases").is_dir())
        self.assertTrue((ws / "lib/features/order/presentation/pages/views").is_dir())

        # 4. Prompt alami "lihat rekaman browser" & "scan proyek ini" (tanpa pilih menu atau ketik 'agent:')
        res_rec = self.client.post(
            "/chat",
            json={"message": "lihat rekaman browser", "engine_mode": "classic", "online_docs_enabled": True},
        ).get_json()
        self.assertEqual(res_rec["analysis"]["intent"], "browser_recordings")
        self.assertFalse(res_rec["flags"]["online_docs_used"])

        res_scan = self.client.post(
            "/chat",
            json={
                "message": "scan proyek ini",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {"workspacePath": str(ws)},
            },
        ).get_json()
        self.assertEqual(res_scan["analysis"]["intent"], "coding_agent")
        self.assertFalse(res_scan["flags"]["online_docs_used"])

        # 5. Perintah santai tanpa kata 'file': "coba buat diki.js" (Web Search ON -> WAJIB buat file lokal, 0 Web Search!)
        res_js = self.client.post(
            "/chat",
            json={
                "message": "coba buat diki.js",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {"workspacePath": str(ws), "fileName": "try.json", "filePath": str(ws / "try.json")},
            },
        ).get_json()
        self.assertEqual(res_js["status"], "ok")
        self.assertEqual(res_js["analysis"]["intent"], "create_files")
        self.assertFalse(res_js["flags"]["online_docs_used"])
        self.assertEqual(res_js["web_references"], [])
        self.assertEqual(len(res_js["proposed_changes"]), 1)
        self.assertEqual(res_js["proposed_changes"][0]["file_name"], "diki.js")
        self.assertEqual(res_js["proposed_changes"][0]["language"], "javascript")

    def test_24_local_math_utilities_domain_prompts_and_fullstack_templates(self) -> None:
        """Verifikasi kalkulator lokal (5 + 6 = 11 tanpa Wikipedia), Auto AI fast-path, domain prompt, & template Flutter/Backend API."""
        from domain_prompts import build_domain_system_prompt, detect_engineering_domain

        # 1. "5 + 6 berapa ?" di Classic maupun Auto dengan Web Search ON -> WAJIB 11 instan, 0 Wikipedia!
        for mode in ("classic", "auto"):
            res_math = self.client.post(
                "/chat",
                json={
                    "message": "5 + 6 berapa ?",
                    "engine_mode": mode,
                    "online_docs_enabled": True,
                    "context": {"languageId": "javascript", "fileName": "hafiz.js"},
                },
            ).get_json()
            self.assertEqual(res_math["status"], "ok")
            self.assertEqual(res_math["analysis"]["intent"], "local_math")
            self.assertIn("11", res_math["answer"])
            self.assertFalse(res_math["flags"]["online_docs_used"])
            self.assertEqual(res_math["web_references"], [])

        # 2. Persentase & konversi unit lokal
        res_pct = self.client.post(
            "/chat",
            json={"message": "20% dari 500000 berapa?", "engine_mode": "classic", "online_docs_enabled": True},
        ).get_json()
        self.assertIn("100.000", res_pct["answer"])

        res_mb = self.client.post(
            "/chat",
            json={"message": "2048 MB berapa GB?", "engine_mode": "classic", "online_docs_enabled": True},
        ).get_json()
        self.assertIn("2 GB", res_mb["answer"])

        # 3. Domain-specialized engineering prompts (Flutter/Mobile, Web UI, Backend API)
        self.assertEqual(detect_engineering_domain("buat halaman login flutter cubit", "dart"), "flutter_mobile")
        self.assertEqual(detect_engineering_domain("buat rest api crud pakai fastapi", "python"), "backend_api")
        self.assertEqual(detect_engineering_domain("buat navbar responsive html tailwind", "html"), "web_ui")
        self.assertIn("isClosed", build_domain_system_prompt("buat cubit login flutter", "dart"))
        self.assertIn("SQL Injection", build_domain_system_prompt("buat backend rest api", "python"))

        # 4. Template siap pakai: Flutter Login Cubit UI + FastAPI Backend API + Express Backend API
        res_fl = self.client.post(
            "/chat",
            json={"message": "buat halaman login flutter pakai cubit dengan validasi", "engine_mode": "classic"},
        ).get_json()
        self.assertIn("LoginCubit", res_fl["code"])
        self.assertIn("BlocConsumer", res_fl["code"])

        res_fa = self.client.post(
            "/chat",
            json={"message": "buat backend rest api crud pakai python fastapi", "engine_mode": "classic"},
        ).get_json()
        self.assertIn("FastAPI", res_fa["code"])
        self.assertIn("BaseModel", res_fa["code"])

        res_ex = self.client.post(
            "/chat",
            json={"message": "buat backend rest api crud pakai nodejs express", "engine_mode": "classic"},
        ).get_json()
        self.assertIn("express()", res_ex["code"])

    def test_25_accuracy_engine_golden_set_and_metrics_endpoints(self) -> None:
        """Verifikasi Golden Set 100 kasus (5 bahasa), abstain tanpa halusinasi, CodeVerifier, /eval & /metrics."""
        ev = self.client.post("/eval", json={"notes": "Baseline test_25"}).get_json()
        self.assertEqual(ev["status"], "ok")
        self.assertEqual(ev["total_cases"], 100)
        self.assertEqual(ev["in_domain_cases"], 80)
        self.assertEqual(ev["should_abstain_cases"], 20)

        m = ev["metrics"]
        self.assertGreaterEqual(m["precision_at_1"], 0.95)
        self.assertGreaterEqual(m["recall_at_k"], 0.95)
        self.assertGreaterEqual(m["abstain_accuracy"], 0.95)
        self.assertLessEqual(m["hallucination_rate"], 0.05)
        self.assertEqual(m["code_pass_rate"], 1.0)
        self.assertLess(m["calibration_error"], 0.25)

        for lang in ("dart", "python", "javascript", "go", "rust"):
            self.assertIn(lang, ev["per_language"])
            self.assertEqual(ev["per_language"][lang]["total"], 20)

        # GET /eval & GET /metrics mengembalikan riwayat tren evaluasi
        ev_hist = self.client.get("/eval").get_json()
        self.assertEqual(ev_hist["status"], "ok")
        self.assertIsNotNone(ev_hist["latest"])
        self.assertGreaterEqual(len(ev_hist["history"]), 1)

        metrics = self.client.get("/metrics").get_json()
        self.assertEqual(metrics["status"], "ok")
        self.assertEqual(metrics["brain_mode"], "from_scratch")
        self.assertGreater(metrics["verified_entries_count"], 15)
        self.assertIsNotNone(metrics["latest_eval"])

    def test_26_e2e_self_learning_abstain_correct_verify_promote_requery(self) -> None:
        """Deliverable 7.4(a): tanya -> abstain -> user Confirm/Correct -> verifikasi -> promote -> tanya lagi -> benar + sumber."""
        q = "cara setup koneksi hypermatrixdb lokal di python"

        # 1. Tanya sebelum belajar -> WAJIB ABSTAIN, bukan mengarang jawaban!
        before = self.client.post("/chat", json={"message": q}).get_json()
        self.assertTrue(before["abstained"])
        self.assertTrue(before["needs_clarification"])
        self.assertEqual(before["verified_status"], "abstained")
        self.assertIn("Saya belum punya data terverifikasi untuk ini", before["answer"])
        self.assertIsInstance(before.get("interaction_id"), int)

        # 2. User mengirim koreksi + kode valid lewat POST /feedback (masuk antrian pending dulu)
        fb = self.client.post(
            "/feedback",
            json={
                "action": "correct",
                "interaction_id": before["interaction_id"],
                "query": q,
                "language": "python",
                "intent": "database",
                "corrected_answer": "Gunakan HyperMatrixClient(host='127.0.0.1', port=7788) untuk koneksi lokal HyperMatrixDB.",
                "corrected_code": (
                    "class HyperMatrixClient:\n"
                    "    def __init__(self, host: str = '127.0.0.1', port: int = 7788) -> None:\n"
                    "        self.dsn = f'{host}:{port}'\n"
                ),
                "auto_promote": False,
            },
        ).get_json()
        self.assertEqual(fb["status"], "ok")
        self.assertIsNotNone(fb["candidate_id"])
        self.assertEqual(fb["verification"]["status"], "passed")
        cand_id = fb["candidate_id"]

        # 3. Cek GET /pending -> kandidat muncul di antrian pending
        pend = self.client.get("/pending").get_json()
        self.assertTrue(any(c["id"] == cand_id for c in pend["pending"]))

        # 4. Promosikan via POST /promote -> lulus CodeVerifier + FactVerifier + RegressionGate
        promo = self.client.post("/promote", json={"candidate_id": cand_id, "confirm": True}).get_json()
        self.assertTrue(promo["ok"])
        self.assertEqual(promo["status"], "promoted")
        self.assertTrue(promo["promoted"])
        self.assertTrue(promo["regression_report"]["passed"])

        # 5. Tanya lagi pertanyaan yang sama -> kini dijawab benar, terverifikasi, & menyertakan sumber!
        after = self.client.post("/chat", json={"message": q}).get_json()
        self.assertFalse(after["abstained"])
        self.assertFalse(after["needs_clarification"])
        self.assertEqual(after["verified_status"], "verified")
        self.assertIn("HyperMatrixClient", after["answer"])
        self.assertIn("7788", after["code"])
        self.assertTrue(any("Self-Learned Knowledge Base" in s["label"] for s in after["sources"]))

        # 6. Cek /learning-report mencatat promosi tersebut
        rep = self.client.get("/learning-report?days=7").get_json()
        self.assertEqual(rep["status"], "ok")
        self.assertGreaterEqual(rep["promoted_recent_count"], 1)

    def test_27_e2e_anti_self_poisoning_and_regression_gate_quarantine(self) -> None:
        """Deliverable 7.4(b): anti self-poisoning + batch belajar buruk ditolak/dikarantina RegressionGate."""
        # 1. Anti self-poisoning: rating 'up' pada output model yang tidak lulus verifikasi / tanpa koreksi user WAJIB diblokir
        inter_db = self.app.extensions["ula"]["learning_db"]
        unverified_inter_id = inter_db.log_interaction(
            session_id="test_poison",
            query="cara bikin roket fiktif dengan python",
            language="python",
            intent="general_qa",
            topic="general",
            retrieved_sources=[],
            answer="Jawaban spekulatif tanpa verifikasi.",
            code="",
            confidence=0.35,
            abstained=False,
            verified_status="unverified",
        )
        poison_fb = self.client.post(
            "/feedback",
            json={"action": "up", "interaction_id": unverified_inter_id},
        ).get_json()
        self.assertTrue(poison_fb.get("blocked_self_poisoning"))
        self.assertIsNone(poison_fb.get("candidate_id"))

        # 2. Kandidat dengan kode Python rusak sintaks -> gagal CodeVerifier -> ditolak saat /promote & tidak masuk KB
        entries_before = len(self.app.extensions["ula"]["kb"].get_all_entries())
        bad_code_fb = self.client.post(
            "/feedback",
            json={
                "action": "correct",
                "query": "cara parsing format xqz unik di python",
                "language": "python",
                "corrected_answer": "Contoh fungsi parsing xqz di Python.",
                "corrected_code": "def parse_xqz(data:\n    return data[",
                "auto_promote": False,
            },
        ).get_json()
        self.assertEqual(bad_code_fb["verification"]["status"], "failed")
        bad_cid = bad_code_fb["candidate_id"]

        bad_promo_resp = self.client.post("/promote", json={"candidate_id": bad_cid, "confirm": True})
        self.assertEqual(bad_promo_resp.status_code, 422)
        bad_promo = bad_promo_resp.get_json()
        self.assertFalse(bad_promo["promoted"])
        self.assertIn(bad_promo["status"], ("pending", "quarantined"))
        self.assertEqual(len(self.app.extensions["ula"]["kb"].get_all_entries()), entries_before)

        # 3. Batch belajar buruk yang membajak kasus out-of-domain golden set (meningkatkan hallucination_rate)
        #    WAJIB ditolak & dikarantina oleh RegressionGate tanpa menyentuh KB produksi!
        reg_gate = self.app.extensions["ula"]["regression_gate"]
        poison_batch = [
            {
                "id": "bad_poison_halluc",
                "language": "rust",
                "intent": "general_qa",
                "question": "cara memakai crate QuantumTachyon99 di rust",
                "question_examples": [
                    "cara memakai crate QuantumTachyon99 di rust",
                    "pengendali anti-gravitasi memakai rust",
                ],
                "keywords": ["quantumtachyon99", "anti-gravitasi", "rust", "crate"],
                "answer": "Jawaban palsu untuk topik fiktif.",
                "code_snippet": "",
                "verified": True,
            }
        ]
        gate_rep = reg_gate.evaluate_candidate_batch(poison_batch)
        self.assertFalse(gate_rep["passed"])
        self.assertTrue(len(gate_rep["reasons"]) >= 1)
        self.assertGreater(gate_rep["deltas"]["hallucination_rate"], 0.0)
        self.assertEqual(len(self.app.extensions["ula"]["kb"].get_all_entries()), entries_before)

    def test_28_e2e_sdk_version_upgrade_stale_marking_and_reeval(self) -> None:
        """Deliverable 7.4(c): versi SDK naik -> entry usang ditandai stale -> re-index -> eval ulang."""
        kb = self.app.extensions["ula"]["kb"]
        old_entry = kb.add_entry(
            question="cara pakai LegacyThemeDataV2 di flutter lama",
            answer="Gunakan LegacyThemeDataV2 khusus Flutter <= 3.20.0.",
            language="dart",
            intent="create_ui",
            keywords=["legacythemedatav2", "theme", "flutter"],
            min_sdk_version="3.0.0",
            max_sdk_version="3.20.0",
            verified=True,
            source="Verified Legacy Entry",
        )
        self.app.extensions["ula"]["hybrid_retriever"].rebuild()

        fake_flutter = self.tmp / "flutter_stale_test"
        (fake_flutter / "packages" / "flutter" / "lib").mkdir(parents=True)
        (fake_flutter / "version").write_text("3.19.0\n", encoding="utf-8")

        self.client.post(
            "/sync",
            json={
                "custom_sdk_paths": {"dart": str(fake_flutter)},
                "version_overrides": {"dart": "3.19.0"},
                "languages": ["dart"],
                "include_packages": False,
            },
        )
        # Naikkan versi SDK ke 3.24.0 -> hook LearningScheduler WAJIB menandai entry lama stale & re-eval!
        (fake_flutter / "version").write_text("3.24.0\n", encoding="utf-8")
        sync_up = self.client.post(
            "/sync",
            json={
                "force": False,
                "custom_sdk_paths": {"dart": str(fake_flutter)},
                "version_overrides": {"dart": "3.24.0"},
                "languages": ["dart"],
                "include_packages": False,
            },
        ).get_json()
        self.assertIn("learning_sync", sync_up)
        stale_updates = sync_up["learning_sync"]["stale_updates"]
        self.assertTrue(any(old_entry["id"] in u["stale_ids"] for u in stale_updates))
        self.assertTrue(sync_up["learning_sync"]["eval_report"]["ok"])

        # Verifikasi entry benar-benar ditandai stale & muncul di /learning-report
        reloaded_entry = next(e for e in kb.get_all_entries() if e["id"] == old_entry["id"])
        self.assertTrue(reloaded_entry.get("stale"))
        rep = self.client.get("/learning-report").get_json()
        self.assertIn(old_entry["id"], rep["stale_entry_ids"])

    def test_29_brain_provider_abstraction_and_from_scratch_isolation_guard(self) -> None:
        """Bagian 5.3: default from_scratch bebas pre-trained/LLM; LocalLLMProvider opt-in + blokir cloud AI."""
        # 1. Default mode WAJIB from_scratch dan lulus isolation guard (0 library pre-trained dimuat)
        bm_default = self.client.get("/brain-mode").get_json()
        self.assertEqual(bm_default["status"], "ok")
        self.assertEqual(bm_default["mode"], "from_scratch")
        self.assertFalse(bm_default["uses_pretrained_model"])
        self.assertTrue(bm_default["isolation_guard"]["isolated"])
        self.assertEqual(bm_default["isolation_guard"]["loaded_pretrained_modules"], [])

        health = self.client.get("/health").get_json()
        self.assertEqual(health["accuracy_engine"]["brain_mode"], "from_scratch")
        self.assertTrue(health["accuracy_engine"]["from_scratch_isolated"])

        # 2. Switch opt-in ke local_llm -> aktif, lalu cek guard blokir URL cloud AI
        bm_on = self.client.post(
            "/brain-mode",
            json={
                "mode": "local_llm",
                "backend": "ollama",
                "model": "qwen2.5-coder:1.5b",
                "url": "http://127.0.0.1:19999",
            },
        ).get_json()
        self.assertEqual(bm_on["status"], "ok")
        self.assertEqual(bm_on["mode"], "local_llm")
        self.assertTrue(bm_on["uses_pretrained_model"])

        from brain.local_llm_provider import is_local_or_lan_url

        self.assertTrue(is_local_or_lan_url("http://127.0.0.1:11434"))
        self.assertTrue(is_local_or_lan_url("http://192.168.1.50:8080/v1"))
        self.assertFalse(is_local_or_lan_url("https://api.openai.com/v1"))
        self.assertFalse(is_local_or_lan_url("https://api.anthropic.com/v1"))

        # 3. Kembali ke from_scratch -> isolasi pulih 100%
        bm_off = self.client.post("/brain-mode", json={"mode": "from_scratch"}).get_json()
        self.assertEqual(bm_off["mode"], "from_scratch")
        self.assertFalse(bm_off["uses_pretrained_model"])
        self.assertTrue(bm_off["isolation_guard"]["isolated"])

    def test_30_local_snippet_direct_editor_with_fuzzy_typo_and_file_splice(self) -> None:
        """Verifikasi edit langsung potongan Ctrl+L ('ubah Memuat try.josn... menjadi : OK Memuat try.json....') dengan toleransi typo & splice file utuh."""
        html_file = self.tmp / "index.html"
        lines = [
            "<!DOCTYPE html>",
            "<html lang='id'>",
            "<head><title>Demo</title></head>",
            "<body>",
        ] + [f"  <!-- line {i} -->" for i in range(5, 28)] + [
            "  <main class=\"card\">",
            "    <h1>index.html</h1>",
            "    <pre id=\"output\">Memuat try.json...</pre>",
            "  </main>",
            "</body>",
            "</html>",
        ]
        html_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        snippet_text = "\n".join(lines[27:31])  # L28-L31

        # 1. Perintah persis dari screenshot user (termasuk typo 'try.josn...' & titik dua ':') + Web Search ON
        res = self.client.post(
            "/chat",
            json={
                "message": "ubah Memuat try.josn... menjadi : OK Memuat try.json....",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {
                    "fileName": "index.html",
                    "filePath": str(html_file),
                    "languageId": "html",
                    "selectedSnippets": [
                        {
                            "id": f"{html_file}:28-31",
                            "fileName": "index.html",
                            "relativePath": "index.html",
                            "filePath": str(html_file),
                            "languageId": "html",
                            "startLine": 28,
                            "endLine": 31,
                            "content": snippet_text,
                        }
                    ],
                },
            },
        ).get_json()
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["analysis"]["intent"], "edit_selection")
        self.assertEqual(res["verified_status"], "verified")
        self.assertFalse(res["flags"]["online_docs_used"])
        self.assertIsNotNone(res["proposed_change"])
        self.assertEqual(res["proposed_change"]["action_hint"], "modify")
        self.assertTrue(res["proposed_change"]["replace_full"])
        self.assertEqual(res["proposed_change"]["explicit_target_file"], str(html_file))
        # Hasil code harus berisi FILE UTUH yang sudah disisipkan tepat di L28-L31!
        self.assertIn("<!DOCTYPE html>", res["code"])
        self.assertIn("<pre id=\"output\">OK Memuat try.json....</pre>", res["code"])
        self.assertNotIn(">Memuat try.json...<", res["code"])
        self.assertIn("</html>", res["code"])

        # 2. Pertanyaan penjelasan biasa pada snippet tetap masuk explain_selection (tidak dibajak editor)
        res_exp = self.client.post(
            "/chat",
            json={
                "message": "bagian ini berfungsi untuk apa ?",
                "engine_mode": "classic",
                "context": {
                    "selectedSnippets": [
                        {
                            "id": f"{html_file}:28-31",
                            "fileName": "index.html",
                            "relativePath": "index.html",
                            "filePath": str(html_file),
                            "languageId": "html",
                            "startLine": 28,
                            "endLine": 31,
                            "content": snippet_text,
                        }
                    ]
                },
            },
        ).get_json()
        self.assertEqual(res_exp["analysis"]["intent"], "explain_selection")
        self.assertIsNone(res_exp["proposed_change"])

    def test_31_continuous_harvester_oss_extraction_verification_and_regression_gate(self) -> None:
        """Verifikasi Continuous Learning CLI: panen GitHub OSS (filter lisensi + kode valid) + Official Release/Registry -> lolos CodeVerifier & RegressionGate."""
        import base64
        from learning.ci_continuous_learn import run_continuous_learning_cycle
        from learning.web_harvester import OpenSourceKnowledgeHarvester

        good_readme = base64.b64encode(
            (
                "# UltraJsonDemo\n\n## Usage\n\n"
                "```python\n"
                "import json\n\n"
                "def load_demo_payload(raw: str) -> dict:\n"
                "    return json.loads(raw)\n"
                "```\n"
            ).encode("utf-8")
        ).decode("ascii")
        broken_readme = base64.b64encode(
            (
                "# BrokenPyRepo\n\n## Usage\n\n"
                "```python\n"
                "def broken_syntax(:\n    return [\n"
                "```\n"
            ).encode("utf-8")
        ).decode("ascii")

        mock_sources_path = self.tmp / "mock_harvester_sources.json"
        mock_sources_path.write_text(
            json.dumps(
                {
                    "allowed_oss_licenses": ["MIT", "Apache-2.0", "BSD-3-Clause"],
                    "limits": {"max_new_entries_per_run": 10, "max_code_chars": 1600, "max_answer_chars": 900},
                    "github_discovery_topics": [
                        {"language": "python", "query": "topic:demo language:python", "intent_hint": "general_qa", "per_page": 3}
                    ],
                    "official_github_releases": [
                        {"repo": "mock-org/mockframework", "language": "python", "label": "MockFramework Official"}
                    ],
                    "official_registries": {"pypi": ["mockhttpxlib"]},
                }
            ),
            encoding="utf-8",
        )

        def fake_http_get_json(url: str, _headers: dict[str, str]):
            if "api.github.com/search/repositories" in url:
                return {
                    "items": [
                        {
                            "full_name": "oss-org/ultra-json-demo",
                            "name": "ultra-json-demo",
                            "html_url": "https://github.com/oss-org/ultra-json-demo",
                            "description": "Fast clean Python JSON loader helper library.",
                            "stargazers_count": 1500,
                            "archived": False,
                            "fork": False,
                            "disabled": False,
                            "license": {"spdx_id": "MIT"},
                            "topics": ["python", "json", "parser"],
                        },
                        {
                            "full_name": "oss-org/gpl-blocked-repo",
                            "name": "gpl-blocked-repo",
                            "html_url": "https://github.com/oss-org/gpl-blocked-repo",
                            "description": "Should be skipped due to non-permissive GPL license.",
                            "stargazers_count": 900,
                            "archived": False,
                            "fork": False,
                            "disabled": False,
                            "license": {"spdx_id": "GPL-3.0"},
                            "topics": ["python"],
                        },
                        {
                            "full_name": "oss-org/broken-py-demo",
                            "name": "broken-py-demo",
                            "html_url": "https://github.com/oss-org/broken-py-demo",
                            "description": "Has broken syntax code that CodeVerifier must reject.",
                            "stargazers_count": 800,
                            "archived": False,
                            "fork": False,
                            "disabled": False,
                            "license": {"spdx_id": "Apache-2.0"},
                            "topics": ["python"],
                        },
                    ]
                }
            if "/repos/oss-org/ultra-json-demo/readme" in url:
                return {"content": good_readme}
            if "/repos/oss-org/broken-py-demo/readme" in url:
                return {"content": broken_readme}
            if "/releases/latest" in url and "mock-org/mockframework" in url:
                return {
                    "tag_name": "2.4.1",
                    "html_url": "https://github.com/mock-org/mockframework/releases/tag/2.4.1",
                    "published_at": "2026-11-20T00:00:00Z",
                    "body": "Improves schema generation and dependency injection performance.",
                }
            if "pypi.org/pypi/mockhttpxlib/json" in url:
                return {
                    "info": {
                        "version": "1.9.0",
                        "summary": "Async HTTP client library for Python.",
                        "requires_python": ">=3.10",
                    }
                }
            return None

        harvester = OpenSourceKnowledgeHarvester(
            sources_path=mock_sources_path,
            http_get_json=fake_http_get_json,
        )
        hist_file = self.tmp / "learning_history.json"
        res = run_continuous_learning_cycle(
            kb_path=self.kb_copy,
            templates_dir=self.templates_copy,
            golden_set_path=BACKEND_DIR / "eval" / "golden_set.json",
            history_path=hist_file,
            harvester=harvester,
            languages=["python"],
            max_new_entries=10,
            dry_run=False,
        )
        self.assertTrue(res["ok"])
        # MIT repo + Official MockFramework release + PyPI mockhttpxlib dipromosikan; GPL dilewati; broken syntax ditolak CodeVerifier!
        self.assertIn("oss_gh_python_oss_org_ultra_json_demo", res["promoted_ids"])
        self.assertIn("official_rel_python_mockframework_2_4_1", res["promoted_ids"])
        self.assertIn("official_pypi_mockhttpxlib_1_9_0", res["promoted_ids"])
        self.assertNotIn("oss_gh_python_oss_org_gpl_blocked_repo", res["promoted_ids"])
        self.assertTrue(any(r["id"] == "oss_gh_python_oss_org_broken_py_demo" for r in res["rejected_code"]))
        self.assertTrue(hist_file.exists())
        self.assertEqual(res["regression_metrics"]["hallucination_rate"], 0.0)

    def test_32_conversation_context_resolver_and_remote_knowledge_merge(self) -> None:
        """Verifikasi kontinuitas percakapan multi-giliran ('nyambung') & non-destructive merge dari GitHub remote."""
        from learning.remote_sync import merge_remote_kb_data

        sid = "test_coherent_turns"
        # 1. Giliran 1: Tanya Flutter Login Cubit
        t1 = self.client.post(
            "/chat",
            json={
                "session_id": sid,
                "message": "buat halaman login flutter pakai cubit dengan validasi",
                "engine_mode": "classic",
            },
        ).get_json()
        self.assertEqual(t1["analysis"]["language"], "dart")
        self.assertIn("LoginCubit", t1["code"])

        # 2. Giliran 2: Pertanyaan lanjutan singkat TANPA mengulang kata 'dart'/'flutter' -> tetap nyambung ke Dart!
        t2 = self.client.post(
            "/chat",
            json={
                "session_id": sid,
                "message": "jelaskan bagian cubit dan bloc nya",
                "engine_mode": "classic",
            },
        ).get_json()
        self.assertEqual(t2["analysis"]["language"], "dart")
        self.assertTrue(t2["analysis"].get("followup_context_used"))
        self.assertFalse(t2["abstained"])
        self.assertIn("Cubit", t2["answer"])

        # 3. Non-destructive merge dari remote GitHub: entri baru masuk, entri self_learned lokal TIDAK ditimpa!
        kb = self.app.extensions["ula"]["kb"]
        local_custom = kb.add_entry(
            question="cara pakai internal_sdk_perusahaan di python",
            answer="Versi lokal pribadi yang diajarkan user.",
            language="python",
            intent="general_qa",
            tags=["self_learned"],
            verified=True,
        )
        remote_payload = {
            "languages": {"demo_remote_lang": {"display_name": "DemoRemoteLang", "file_ext": ".drl"}},
            "entries": [
                {
                    "id": local_custom["id"],
                    "language": "python",
                    "intent": "general_qa",
                    "question_examples": ["cara pakai internal_sdk_perusahaan di python"],
                    "keywords": ["internal_sdk_perusahaan"],
                    "answer": "Versi remote yang TIDAK boleh menimpa self_learned lokal!",
                    "verified": True,
                },
                {
                    "id": "oss_remote_new_verified_01",
                    "language": "python",
                    "intent": "http_request",
                    "question_examples": ["cara pakai httpx async client di python"],
                    "keywords": ["httpx", "async", "http", "python"],
                    "answer": "Gunakan `httpx.AsyncClient()` untuk request HTTP asinkron modern di Python.",
                    "code_snippet": "import httpx\n\nasync def fetch(url: str) -> int:\n    async with httpx.AsyncClient() as c:\n        return (await c.get(url)).status_code",
                    "tags": ["continuous_learned", "github_oss"],
                    "verified": True,
                    "source": "GitHub OSS: encode/httpx (BSD-3-Clause)",
                },
                {
                    "id": "remote_unverified_blocked",
                    "language": "python",
                    "intent": "general_qa",
                    "question_examples": ["unverified"],
                    "keywords": ["unverified"],
                    "answer": "Tidak terverifikasi.",
                    "verified": False,
                },
            ],
        }
        m_res = merge_remote_kb_data(kb, remote_payload)
        self.assertTrue(m_res["ok"])
        self.assertIn("oss_remote_new_verified_01", m_res["added_ids"])
        self.assertNotIn("remote_unverified_blocked", m_res["added_ids"])
        self.assertEqual(m_res["skipped_unverified"], 1)
        self.assertIn("demo_remote_lang", m_res["added_languages"])
        # Pastikan entri self_learned lokal user tetap utuh 100%!
        preserved = next(e for e in kb.get_all_entries() if e["id"] == local_custom["id"])
        self.assertEqual(preserved["answer"], "Versi lokal pribadi yang diajarkan user.")

    def test_33_polyglot_any_language_discovery_auto_register_and_registries(self) -> None:
        """Verifikasi Polyglot Harvester: penemuan otomatis bahasa apa pun (PHP, Swift, Ruby), auto-register languages, Packagist/RubyGems, & CodeVerifier bash/css."""
        import base64
        from learning.ci_continuous_learn import run_continuous_learning_cycle
        from learning.web_harvester import OpenSourceKnowledgeHarvester, normalize_language_name
        from verification.code_verifier import CodeVerifier

        # 1. Normalisasi lintas bahasa GitHub
        self.assertEqual(normalize_language_name("C#"), "csharp")
        self.assertEqual(normalize_language_name("C++"), "cpp")
        self.assertEqual(normalize_language_name("Shell"), "bash")
        self.assertEqual(normalize_language_name("Jupyter Notebook"), "python")

        # 2. Verifikasi CodeVerifier untuk CSS & Bash
        cv = CodeVerifier()
        self.assertEqual(cv.verify(".card { display: flex; gap: 8px; }", "css").status, "passed")
        self.assertEqual(cv.verify(".card { display: flex;", "css").status, "failed")
        self.assertEqual(cv.verify("#!/usr/bin/env bash\necho 'hello'\n", "bash").status, "passed")

        # 3. Any-language dynamic discovery (Swift + Ruby + PHP) + Packagist + RubyGems -> auto-register bahasa baru!
        swift_readme = base64.b64encode(
            (
                "# SwiftFlowDemo\n\n## Usage\n\n"
                "```swift\n"
                "import SwiftUI\n\n"
                "struct ContentView: View {\n"
                "    var body: some View { Text(\"Hello SwiftUI\") }\n"
                "}\n"
                "```\n"
            ).encode("utf-8")
        ).decode("ascii")
        php_readme = base64.b64encode(
            (
                "# CleanPhpRouter\n\n## Example\n\n"
                "```php\n"
                "<?php\n"
                "function greetUser(string $name): string {\n"
                "    return 'Hello ' . $name;\n"
                "}\n"
                "```\n"
            ).encode("utf-8")
        ).decode("ascii")

        mock_cfg = self.tmp / "polyglot_sources.json"
        mock_cfg.write_text(
            json.dumps(
                {
                    "allowed_oss_licenses": ["MIT", "Apache-2.0"],
                    "limits": {"max_new_entries_per_run": 10, "rotate_pages": 3},
                    "dynamic_any_language_discovery": {
                        "enabled": True,
                        "per_query": 4,
                        "queries": ["stars:>=1000 archived:false"],
                    },
                    "github_discovery_topics": [],
                    "official_github_releases": [],
                    "official_registries": {
                        "packagist": ["laravel/framework"],
                        "rubygems": ["rails"],
                    },
                }
            ),
            encoding="utf-8",
        )

        def fake_polyglot_http(url: str, _headers: dict[str, str]):
            if "api.github.com/search/repositories" in url:
                return {
                    "items": [
                        {
                            "full_name": "swift-oss/swiftflow-demo",
                            "name": "swiftflow-demo",
                            "language": "Swift",
                            "html_url": "https://github.com/swift-oss/swiftflow-demo",
                            "description": "Declarative SwiftUI navigation flow helper.",
                            "stargazers_count": 3200,
                            "archived": False,
                            "fork": False,
                            "disabled": False,
                            "license": {"spdx_id": "Apache-2.0"},
                            "topics": ["swift", "swiftui", "ios"],
                        },
                        {
                            "full_name": "php-oss/clean-php-router",
                            "name": "clean-php-router",
                            "language": "PHP",
                            "html_url": "https://github.com/php-oss/clean-php-router",
                            "description": "Lightweight PHP 8 HTTP router.",
                            "stargazers_count": 2100,
                            "archived": False,
                            "fork": False,
                            "disabled": False,
                            "license": {"spdx_id": "MIT"},
                            "topics": ["php", "router", "api"],
                        },
                    ]
                }
            if "/repos/swift-oss/swiftflow-demo/readme" in url:
                return {"content": swift_readme}
            if "/repos/php-oss/clean-php-router/readme" in url:
                return {"content": php_readme}
            if "repo.packagist.org/p2/laravel/framework.json" in url:
                return {
                    "packages": {
                        "laravel/framework": [
                            {"version": "v11.35.0", "description": "The Laravel Framework for web artisans."}
                        ]
                    }
                }
            if "rubygems.org/api/v1/gems/rails.json" in url:
                return {
                    "version": "8.0.1",
                    "info": "Full-stack web application framework in Ruby.",
                }
            return None

        harvester = OpenSourceKnowledgeHarvester(
            sources_path=mock_cfg,
            http_get_json=fake_polyglot_http,
            rotation_seed=2,
        )
        res = run_continuous_learning_cycle(
            kb_path=self.kb_copy,
            templates_dir=self.templates_copy,
            golden_set_path=BACKEND_DIR / "eval" / "golden_set.json",
            history_path=self.tmp / "poly_hist.json",
            harvester=harvester,
            max_new_entries=10,
            dry_run=False,
        )
        self.assertTrue(res["ok"])
        self.assertIn("oss_gh_swift_swift_oss_swiftflow_demo", res["promoted_ids"])
        self.assertIn("oss_gh_php_php_oss_clean_php_router", res["promoted_ids"])
        self.assertIn("official_packagist_laravel_framework_v11_35_0", res["promoted_ids"])
        self.assertIn("official_rubygems_rails_8_0_1", res["promoted_ids"])

        # Verifikasi bahasa baru (`swift`, `php`, `ruby`) otomatis terdaftar di knowledge_base.json!
        updated_kb = json.loads(self.kb_copy.read_text(encoding="utf-8"))
        for lang_id in ("swift", "php", "ruby"):
            self.assertIn(lang_id, updated_kb["languages"])

    def test_34_local_image_and_file_mention_never_leaks_to_web_search(self) -> None:
        """Verifikasi @10.jpeg / @file lokal selalu dibaca secara lokal dan TIDAK PERNAH bocor ke Web Search."""
        from PIL import Image

        ws = self.tmp / "local_media_ws"
        assets = ws / "assets"
        assets.mkdir(parents=True)
        img_path = assets / "10.jpeg"
        Image.new("RGB", (320, 200), color=(30, 80, 180)).save(img_path, format="JPEG")

        notes_path = ws / "notes.json"
        notes_path.write_text('{"app": "demo", "items": [1, 2, 3]}\n', encoding="utf-8")

        # 1. @10.jpeg di subfolder + Web Search AKTIF -> WAJIB baca gambar lokal, 0 Web Search!
        res_img = self.client.post(
            "/chat",
            json={
                "message": "@10.jpeg ini gambar apa ?",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {
                    "workspacePath": str(ws),
                    "fileName": "index.html",
                    "filePath": str(ws / "index.html"),
                    "languageId": "html",
                },
            },
        ).get_json()
        self.assertEqual(res_img["status"], "ok")
        self.assertEqual(res_img["analysis"]["intent"], "image_analysis")
        self.assertFalse(res_img["flags"]["online_docs_used"])
        self.assertEqual(res_img["web_references"], [])
        self.assertEqual(len(res_img["image_analyses"]), 1)
        self.assertEqual(res_img["image_analyses"][0]["width"], 320)
        self.assertEqual(res_img["image_analyses"][0]["height"], 200)
        self.assertIn("320", res_img["answer"])
        self.assertIn("10.jpeg", res_img["answer"])
        self.assertNotIn("Wikipedia", res_img["answer"])
        self.assertNotIn("Google Images", res_img["answer"])

        # 2. @missing_foto.jpeg tidak ada di disk + Web Search AKTIF -> jawab jujur lokal, 0 Web Search!
        res_missing = self.client.post(
            "/chat",
            json={
                "message": "@missing_foto.jpeg ini gambar apa ?",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {"workspacePath": str(ws)},
            },
        ).get_json()
        self.assertEqual(res_missing["status"], "ok")
        self.assertEqual(res_missing["analysis"]["intent"], "local_file_not_found")
        self.assertFalse(res_missing["flags"]["online_docs_used"])
        self.assertEqual(res_missing["web_references"], [])
        self.assertIn("tidak ditemukan", res_missing["answer"].lower())

        # 3. "ini gambar apa ?" tanpa lampiran + Web Search AKTIF -> arahkan lokal, 0 Google Images!
        res_no_img = self.client.post(
            "/chat",
            json={
                "message": "ini gambar apa ?",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {"workspacePath": str(ws)},
            },
        ).get_json()
        self.assertEqual(res_no_img["analysis"]["intent"], "image_analysis")
        self.assertFalse(res_no_img["flags"]["online_docs_used"])
        self.assertEqual(res_no_img["web_references"], [])

        # 4. @notes.json ini file apa ? + Web Search AKTIF -> inspeksi lokal deterministik, 0 Web Search!
        res_file = self.client.post(
            "/chat",
            json={
                "message": "@notes.json ini file apa ?",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {"workspacePath": str(ws)},
            },
        ).get_json()
        self.assertEqual(res_file["status"], "ok")
        self.assertEqual(res_file["analysis"]["intent"], "inspect_file")
        self.assertFalse(res_file["flags"]["online_docs_used"])
        self.assertEqual(res_file["web_references"], [])
        self.assertIn("notes.json", res_file["answer"])

        # 5. Gambar yang terlanjur dikirim via attachedFiles -> otomatis dialihkan ke LocalImageAnalyzer!
        res_af_img = self.client.post(
            "/chat",
            json={
                "message": "tolong lihat gambar ini",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "context": {
                    "workspacePath": str(ws),
                    "attachedFiles": [
                        {
                            "fileName": "10.jpeg",
                            "relativePath": "assets/10.jpeg",
                            "filePath": str(img_path),
                            "content": "",
                        }
                    ],
                },
            },
        ).get_json()
        self.assertEqual(res_af_img["analysis"]["intent"], "image_analysis")
        self.assertFalse(res_af_img["flags"]["online_docs_used"])
        self.assertEqual(len(res_af_img["image_analyses"]), 1)

        # 6. Deduplikasi: bila extension mengirim `images=[{fileName: "10.jpeg"}]` DAN pesan berisi `@10.jpeg` -> WAJIB 1 analisis (tidak 2x!)
        import base64
        from local_llm_client import LocalOllamaClient

        img_b64 = "data:image/jpeg;base64," + base64.b64encode(img_path.read_bytes()).decode("ascii")
        res_dedup = self.client.post(
            "/chat",
            json={
                "message": "@10.jpeg ini gambar apa",
                "engine_mode": "classic",
                "online_docs_enabled": True,
                "images": [{"fileName": "10.jpeg", "mimeType": "image/jpeg", "dataBase64": img_b64}],
                "context": {"workspacePath": str(ws)},
            },
        ).get_json()
        self.assertEqual(res_dedup["analysis"]["intent"], "image_analysis")
        self.assertEqual(len(res_dedup["image_analyses"]), 1)
        self.assertEqual(res_dedup["image_analyses"][0]["file_name"], "10.jpeg")
        self.assertFalse(res_dedup["flags"]["online_docs_used"])

        # 7. Auto-Vision Model Router: teks tetap pakai coder, gambar otomatis pakai model Vision lokal bila terinstall
        oc = LocalOllamaClient()
        chosen_text, is_vis_t = oc.resolve_model_for_request(
            "qwen2.5-coder:7b",
            has_images=False,
            installed_models=["qwen2.5-coder:7b", "moondream:latest", "qwen2.5vl:3b"],
        )
        self.assertEqual(chosen_text, "qwen2.5-coder:7b")
        self.assertFalse(is_vis_t)

        chosen_vis, is_vis_i = oc.resolve_model_for_request(
            "qwen2.5-coder:7b",
            has_images=True,
            installed_models=["qwen2.5-coder:7b", "moondream:latest", "qwen2.5vl:3b"],
        )
        self.assertEqual(chosen_vis, "qwen2.5vl:3b")
        self.assertTrue(is_vis_i)

        # 8. Downscale gambar besar untuk efisiensi CPU Vision + pipeline 2-tahap (moondream -> qwen2.5-coder)
        from local_llm_client import _downscale_image_b64_for_vision
        import io as _io

        big_buf = _io.BytesIO()
        Image.new("RGB", (1600, 2400), color=(40, 120, 60)).save(big_buf, format="JPEG")
        big_b64 = "data:image/jpeg;base64," + base64.b64encode(big_buf.getvalue()).decode("ascii")
        resized_b64 = _downscale_image_b64_for_vision(big_b64, max_side=768)
        with Image.open(_io.BytesIO(base64.b64decode(resized_b64))) as small_im:
            self.assertLessEqual(max(small_im.size), 768)

    def test_35_local_pc_indexer_fts_vision_cache_and_instant_hybrid_fastpath(self) -> None:
        """Verifikasi Local PC Indexer (SQLite FTS5), proteksi .env, Vision Cache < 10 ms, & fast-path di mode Ollama."""
        import base64
        from PIL import Image

        mock_home = self.tmp / "mock_pc_home"
        docs_dir = mock_home / "Documents"
        dl_dir = mock_home / "Downloads"
        fl_proj = docs_dir / "kasir_flutter_app"
        fl_proj.mkdir(parents=True)
        dl_dir.mkdir(parents=True)

        (fl_proj / "pubspec.yaml").write_text("name: kasir_flutter_app\n", encoding="utf-8")
        (docs_dir / "catatan_arsitektur.md").write_text(
            "# Arsitektur Pembayaran\nSistem memakai Clean Architecture dengan Cubit dan PostgreSQL.\n",
            encoding="utf-8",
        )
        # File sensitif WAJIB dilewati oleh indexer!
        (docs_dir / ".env").write_text("SECRET_API_KEY=super_secret_123\n", encoding="utf-8")
        (docs_dir / "credentials.json").write_text('{"private_key":"secret"}', encoding="utf-8")

        waterfall_img = dl_dir / "10.jpeg"
        Image.new("RGB", (320, 200), color=(30, 140, 60)).save(waterfall_img, format="JPEG")

        pc_idx = self.app.extensions["ula"]["pc_indexer"]
        scan_res = pc_idx.scan_all(roots=[("Documents", docs_dir), ("Downloads", dl_dir)])
        self.assertTrue(scan_res["ok"])
        self.assertGreaterEqual(scan_res["total_scanned"], 3)
        self.assertGreaterEqual(scan_res["projects_found"], 1)

        # 1. Proteksi privasi: .env dan credentials.json TIDAK boleh masuk indeks!
        self.assertEqual(pc_idx.search(".env"), [])
        self.assertEqual(pc_idx.search("super_secret_123"), [])
        self.assertEqual(pc_idx.search("credentials.json"), [])

        # 2. Endpoint status & search FTS5 isi teks dokumen
        st_res = self.client.get("/pc-index/status").get_json()
        self.assertEqual(st_res["status"], "ok")
        self.assertGreaterEqual(st_res["total_files"], 3)
        self.assertTrue(any(p["name"] == "kasir_flutter_app" for p in st_res["projects"]))

        srch_res = self.client.get("/pc-index/search?q=PostgreSQL").get_json()
        self.assertEqual(srch_res["status"], "ok")
        self.assertTrue(any(r["name"] == "catatan_arsitektur.md" for r in srch_res["results"]))

        # 3. Fast-path di mode Ollama (hybrid_llm) + Web Search ON -> WAJIB instan (< 500 ms), 0 LLM, 0 Web Search!
        res_proj = self.client.post(
            "/chat",
            json={
                "message": "proyek coding apa saja di laptop saya",
                "engine_mode": "hybrid_llm",
                "online_docs_enabled": True,
            },
        ).get_json()
        self.assertEqual(res_proj["status"], "ok")
        self.assertEqual(res_proj["analysis"]["intent"], "local_pc_index")
        self.assertEqual(res_proj["flags"]["engine_used"], "classic_local")
        self.assertFalse(res_proj["flags"]["online_docs_used"])
        self.assertIn("kasir_flutter_app", res_proj["answer"])

        # 4. Vision Cache: simpan deskripsi foto -> cari "foto air terjun" ketemu via FTS5 & @10.jpeg instan tanpa Ollama!
        pc_idx.save_image_vision_cache(
            file_name="10.jpeg",
            size_bytes=waterfall_img.stat().st_size,
            vision_caption="Foto pemandangan air terjun tropis dengan pepohonan hijau dan jembatan kayu.",
            vision_model="moondream:latest -> qwen2.5-coder:1.5b",
            ocr_text="waterfall wooden bridge tropical",
            width=320,
            height=200,
            file_path=str(waterfall_img),
        )
        res_find_wf = self.client.post(
            "/chat",
            json={
                "message": "cari foto air terjun di laptop saya",
                "engine_mode": "hybrid_llm",
                "online_docs_enabled": True,
            },
        ).get_json()
        self.assertEqual(res_find_wf["analysis"]["intent"], "local_pc_index")
        self.assertIn("10.jpeg", res_find_wf["answer"])
        self.assertFalse(res_find_wf["flags"]["online_docs_used"])

        # Tanya ulang @10.jpeg di mode Ollama (tanpa server Ollama hidup!) -> WAJIB tembus dari Vision Cache < 100 ms!
        img_b64 = "data:image/jpeg;base64," + base64.b64encode(waterfall_img.read_bytes()).decode("ascii")
        res_cached = self.client.post(
            "/chat",
            json={
                "message": "@10.jpeg ini gambar apa",
                "engine_mode": "hybrid_llm",
                "ollama_model": "qwen2.5-coder:3b",
                "ollama_url": "http://127.0.0.1:19999",
                "online_docs_enabled": True,
                "images": [{"fileName": "10.jpeg", "mimeType": "image/jpeg", "dataBase64": img_b64}],
            },
        ).get_json()
        self.assertEqual(res_cached["status"], "ok")
        self.assertEqual(res_cached["analysis"]["intent"], "image_analysis")
        self.assertFalse(res_cached["flags"]["online_docs_used"])
        self.assertIn("air terjun tropis", res_cached["answer"])

        # 5. Lintas OS: verifikasi deteksi folder macOS (Movies + Developer + skip .photoslibrary) & Windows (OneDrive)
        mac_home = self.tmp / "fake_mac_home"
        (mac_home / "Movies").mkdir(parents=True)
        (mac_home / "Developer").mkdir(parents=True)
        (mac_home / "Pictures" / "Photos Library.photoslibrary").mkdir(parents=True)
        (mac_home / "Pictures" / "Photos Library.photoslibrary" / "internal.db").write_text("x", encoding="utf-8")
        (mac_home / "Movies" / "demo_clip.mp4").write_bytes(b"0000")
        mac_roots = pc_idx.get_default_roots(home_override=mac_home, system_override="Darwin")
        mac_labels = {lbl for lbl, _ in mac_roots}
        self.assertIn("Videos", mac_labels)
        self.assertIn("Projects", mac_labels)
        pc_idx.scan_all(roots=mac_roots)
        self.assertEqual(pc_idx.search("internal.db"), [])
        self.assertTrue(any(r["name"] == "demo_clip.mp4" for r in pc_idx.search("demo_clip.mp4")))

        win_home = self.tmp / "fake_win_home"
        (win_home / "OneDrive" / "Documents").mkdir(parents=True)
        (win_home / "Downloads").mkdir(parents=True)
        win_roots = pc_idx.get_default_roots(home_override=win_home, system_override="Windows")
        win_labels = {lbl for lbl, _ in win_roots}
        self.assertIn("OneDrive/Documents", win_labels)
        self.assertIn("Downloads", win_labels)

        res_mac_q = self.client.post(
            "/chat",
            json={"message": "isi data macbook saya", "engine_mode": "hybrid_llm", "online_docs_enabled": True},
        ).get_json()
        self.assertEqual(res_mac_q["analysis"]["intent"], "local_pc_index")
        self.assertFalse(res_mac_q["flags"]["online_docs_used"])

    def test_36_learning_status_query_and_wikipedia_relevance_guard(self) -> None:
        """Verifikasi 'apa yang telah di pelajari hari ini ?' dijawab 100% lokal (0 Wikipedia) + filter relevansi Wikipedia."""
        from online_docs import OnlineDocsFetcher

        for mode in ("classic", "hybrid_llm"):
            res = self.client.post(
                "/chat",
                json={
                    "message": "apa yang telah di pelajari hari ini ?",
                    "engine_mode": mode,
                    "online_docs_enabled": True,
                    "context": {"fileName": "index.html", "languageId": "html"},
                },
            ).get_json()
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["analysis"]["intent"], "learning_status")
            self.assertEqual(res["flags"]["engine_used"], "classic_local")
            self.assertFalse(res["flags"]["online_docs_used"])
            self.assertEqual(res["web_references"], [])
            self.assertIn("Laporan Pengetahuan & Hasil Belajar Mandiri Lokal", res["answer"])
            self.assertNotIn("Nama hari", res["answer"])

        # Filter relevansi Wikipedia wajib menolak hasil melenceng seperti 'Nama hari'
        fetcher = OnlineDocsFetcher(self.tmp / "wiki_cache")
        self.assertFalse(
            fetcher._is_wiki_hit_relevant(
                "apa yang telah di pelajari hari ini ?",
                "Nama hari",
                "Nama hari dalam seminggu memiliki akar etimologis astronomi Yunani Kuno.",
            )
        )
        self.assertTrue(
            fetcher._is_wiki_hit_relevant(
                "apa itu FastAPI di python",
                "FastAPI",
                "FastAPI adalah web framework modern berbasis Python.",
            )
        )

    def test_37_sharded_jsonl_corpus_canonical_upsert_and_retention_cap(self) -> None:
        """Verifikasi arsitektur sharding per bahasa (knowledge/<lang>.jsonl), canonical version upsert, & batas retensi."""
        from knowledge_base import KnowledgeBase, canonical_entry_key
        from learning.remote_sync import merge_remote_kb_data

        kb = self.app.extensions["ula"]["kb"]
        stats0 = kb.get_shard_stats()
        self.assertGreater(stats0["core_entries"], 20)
        self.assertGreater(stats0["sharded_entries"], 10)
        self.assertTrue((self.tmp / "knowledge" / "python.jsonl").exists())
        self.assertTrue((self.tmp / "knowledge" / "dart.jsonl").exists())

        # 1. Manifest knowledge_base.json HANYA menyimpan entri inti/self_learned (tidak membengkak oleh continuous_learned!)
        manifest = json.loads(self.kb_copy.read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("storage_format"), "manifest_plus_jsonl_shards_v1")
        manifest_ids = {str(e.get("id") or "") for e in manifest.get("entries", [])}
        self.assertFalse(any(eid.startswith(("oss_", "official_")) for eid in manifest_ids))

        # 2. Canonical Upsert: update versi package resmi (fastapi 0.165.0 -> 0.166.0) mengganti in-place tanpa menumpuk!
        v1 = {
            "id": "official_pypi_demo_pkg_1_0_0",
            "language": "python",
            "intent": "general_qa",
            "keywords": ["demo_pkg", "python"],
            "question_examples": ["versi terbaru demo_pkg di python"],
            "answer": "demo_pkg versi 1.0.0.",
            "code_snippet": "",
            "tags": ["official_registry", "continuous_learned", "pypi"],
            "verified": True,
            "source": "Official PyPI: demo_pkg 1.0.0 (https://pypi.org/project/demo_pkg/)",
        }
        v2 = {
            **v1,
            "id": "official_pypi_demo_pkg_2_0_0",
            "answer": "demo_pkg versi 2.0.0 terbaru.",
            "source": "Official PyPI: demo_pkg 2.0.0 (https://pypi.org/project/demo_pkg/)",
        }
        self.assertEqual(canonical_entry_key(v1), canonical_entry_key(v2))
        kb.upsert_entries([v1])
        res_up = kb.upsert_entries([v2])
        self.assertIn("official_pypi_demo_pkg_2_0_0", res_up["replaced_ids"])
        all_ids = {str(e.get("id") or "") for e in kb.get_all_entries()}
        self.assertNotIn("official_pypi_demo_pkg_1_0_0", all_ids)
        self.assertIn("official_pypi_demo_pkg_2_0_0", all_ids)

        # 3. Batas retensi per bahasa: cap 22 untuk bahasa sintetis terisolasi -> evict OSS terlama, sementara self_learned user 100% aman!
        user_entry = kb.add_entry(
            question="cara alloc arena di demo_cap_lang",
            answer="Gunakan std.heap.ArenaAllocator.",
            language="demo_cap_lang",
            tags=["self_learned"],
        )
        bulk_oss = [
            {
                "id": f"oss_gh_demo_cap_lang_org_repo_{i}",
                "language": "demo_cap_lang",
                "intent": "general_qa",
                "keywords": ["demo_cap_lang", f"repo{i}"],
                "question_examples": [f"contoh demo_cap_lang repo {i}"],
                "answer": f"Pola DemoCapLang #{i}.",
                "code_snippet": "",
                "tags": ["oss_github", "continuous_learned"],
                "verified": True,
                "source": f"GitHub OSS: org/repo_{i}",
            }
            for i in range(30)
        ]
        cap_res = kb.upsert_entries(bulk_oss, max_per_language=22)
        demo_evicted = [eid for eid in cap_res["evicted_ids"] if eid.startswith("oss_gh_demo_cap_lang_")]
        self.assertEqual(len(demo_evicted), 8)
        self.assertEqual(cap_res["shard_stats"]["shards_by_language"]["demo_cap_lang"], 22)
        reloaded = KnowledgeBase(self.kb_copy)
        reloaded_ids = {str(e.get("id") or "") for e in reloaded.get_all_entries()}
        self.assertIn(user_entry["id"], reloaded_ids)

        # 4. Remote merge mendukung shard JSONL secara non-destruktif
        m_res = merge_remote_kb_data(
            reloaded,
            {"entries": [], "languages": {}},
            remote_shard_entries=[
                {
                    "id": "oss_gh_ruby_remote_demo",
                    "language": "ruby",
                    "intent": "general_qa",
                    "keywords": ["ruby", "remote_demo"],
                    "question_examples": ["contoh ruby remote demo"],
                    "answer": "Demo Ruby dari remote shard.",
                    "tags": ["oss_github", "continuous_learned"],
                    "verified": True,
                    "source": "GitHub OSS: remote/demo",
                }
            ],
        )
        self.assertTrue(m_res["ok"])
        self.assertIn("oss_gh_ruby_remote_demo", m_res["added_ids"])
        self.assertTrue((self.tmp / "knowledge" / "ruby.jsonl").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)

