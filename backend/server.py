"""Backend HTTP Server (Flask) untuk Universal Local Coding Assistant.

Berjalan 100% lokal di http://127.0.0.1:5000 tanpa panggilan AI/LLM eksternal.
Endpoint utama:
- GET  /health     : Status server, model NLP, jumlah knowledge & indeks SDK lokal
- POST /chat       : Deteksi bahasa+intent+topik, cari di KB + indeks SDK/docs, render Jinja2
- POST /execute    : Jalankan perintah lokal aman berbasis WHITELIST
- POST /learn      : Mode Self-Learning (simpan pengetahuan baru & re-train model NLP)
- GET  /languages  : Daftar seluruh bahasa pemrograman yang dikonfigurasi
- GET  /templates  : Daftar template kode Jinja2 hasil auto-discovery
- POST /generate   : Render template kode tertentu dengan variabel kustom
- POST /sync       : Jalankan Local Knowledge Sync (deteksi versi + scan SDK + docs + packages)
- GET  /versions   : Lihat versi SDK lokal saat ini vs versi terakhir di-index
- GET  /whatsnew   : Lihat changelog, breaking changes, dan API deprecated terbaru
"""

from __future__ import annotations

import atexit
import os
import re
import time
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request
from flask_cors import CORS
from jinja2 import TemplateNotFound

from brain_manager import BrainManager
from browser_agent import (
    LocalBrowserAgent,
    detect_recordings_query,
    extract_browser_task,
    redact_credentials,
)
from coding_agent import AutonomousCodingAgent, detect_agent_task
from db_manager import IndexDatabase
from doc_indexer import DocIndexer
from error_analyzer import MobileErrorAnalyzer
from file_creator import detect_create_files_request
from structure_scaffolder import detect_structure_or_folder_request
from file_inspector import (
    analyze_selected_snippets,
    answer_file_question,
    format_rag_context as format_file_rag_context,
    format_snippet_rag_context,
)
from image_analyzer import LocalImageAnalyzer
from knowledge_base import KnowledgeBase
from local_llm_client import LocalOllamaClient, is_casual_conversation
from nlp_engine import NLPEngine
from online_docs import OnlineDocsFetcher
from os_navigator import OSNavigator
from package_scanner import PackageScanner
from remote_llm_client import OpenAICompatibleLLMClient, probe_local_llm_providers
from sdk_scanner import SDKScanner
from system_profiler import SystemProfiler
from task_executor import TaskExecutor
from template_engine import TemplateEngine
from version_tracker import VersionTracker


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


def create_app(
    kb_path: str | Path | None = None,
    db_path: str | Path | None = None,
    templates_dir: str | Path | None = None,
) -> Flask:
    """Factory aplikasi Flask agar mudah dijalankan maupun diuji otomatis."""
    app = Flask(__name__)
    started_at = time.time()

    # CORS dibatasi hanya untuk origin VS Code webview dan localhost (Bagian 3.6)
    CORS(
        app,
        resources={
            r"/*": {
                "origins": [
                    "vscode-webview://*",
                    "http://127.0.0.1:*",
                    "http://localhost:*",
                ]
            }
        },
        supports_credentials=False,
    )

    # Inisialisasi seluruh komponen lokal (100% offline)
    resolved_db_path = Path(db_path) if db_path else (DATA_DIR / "index.db")
    effective_data_dir = resolved_db_path.parent
    effective_data_dir.mkdir(parents=True, exist_ok=True)

    kb = KnowledgeBase(kb_path or (BASE_DIR / "knowledge_base.json"))
    nlp = NLPEngine(kb, confidence_threshold=0.28)
    templates = TemplateEngine(templates_dir or (BASE_DIR / "templates"))
    db = IndexDatabase(resolved_db_path)
    brain = BrainManager(effective_data_dir)
    image_analyzer = LocalImageAnalyzer()
    os_nav = OSNavigator()
    error_analyzer = MobileErrorAnalyzer()
    online_docs = OnlineDocsFetcher(effective_data_dir / "brain" / "web_cache")
    ollama_client = LocalOllamaClient()
    external_llm_client = OpenAICompatibleLLMClient()
    sys_profiler = SystemProfiler()
    _boot_ram = sys_profiler._get_ram_info()
    _boot_gpu = sys_profiler._get_gpu_info(_boot_ram)
    hw_inference_profile = sys_profiler.recommend_models(_boot_ram, _boot_gpu)["inference_profile"]
    sdk_scanner = SDKScanner(db)
    doc_indexer = DocIndexer(db)
    pkg_scanner = PackageScanner(db, sdk_scanner, doc_indexer)
    version_tracker = VersionTracker(db, sdk_scanner, doc_indexer, pkg_scanner)
    executor = TaskExecutor(
        log_file=effective_data_dir / "execution.log",
        default_workspace=BASE_DIR.parent,
    )
    browser_agent = LocalBrowserAgent(effective_data_dir)
    coding_agent = AutonomousCodingAgent(executor, error_analyzer, effective_data_dir)

    # Simpan referensi komponen pada app.extensions agar dapat diakses saat testing
    app.extensions["ula"] = {
        "kb": kb,
        "nlp": nlp,
        "templates": templates,
        "db": db,
        "brain": brain,
        "image_analyzer": image_analyzer,
        "os_nav": os_nav,
        "error_analyzer": error_analyzer,
        "online_docs": online_docs,
        "ollama_client": ollama_client,
        "external_llm_client": external_llm_client,
        "browser_agent": browser_agent,
        "coding_agent": coding_agent,
        "sys_profiler": sys_profiler,
        "sdk_scanner": sdk_scanner,
        "doc_indexer": doc_indexer,
        "pkg_scanner": pkg_scanner,
        "version_tracker": version_tracker,
        "executor": executor,
    }

    atexit.register(doc_indexer.stop_watching)

    # ------------------------------------------------------------------
    # Helper internal untuk menggabungkan jawaban KB + Index SDK/Docs
    # ------------------------------------------------------------------

    def _transform_attached_html(
        message: str, file_name: str, original_content: str
    ) -> tuple[str, str] | None:
        """Transformasi lokal (100% Python murni) saat user me-mention/drag file `.html`.

        Mempertahankan `<style>` dan `<script>` yang sudah ditulis user lalu merapikan
        struktur HTML5, menambahkan dark mode bila diminta, atau menambahkan body/elemen.
        """
        msg_l = (message or "").lower()
        wants_dark = any(k in msg_l for k in ("dark", "gelap", "hitam"))
        wants_edit = any(
            k in msg_l
            for k in (
                "ubah", "edit", "rapikan", "perbaiki", "lengkapi", "tambah", "buat",
                "ganti", "dark", "gelap", "style", "warna", "tampilan", "modern",
                "tombol", "button", "bantu", "update", "judul", "heading",
            )
        )
        if not wants_edit:
            return None

        style_match = re.search(r"<style[^>]*>([\s\S]*?)</style>", original_content, re.IGNORECASE)
        script_match = re.search(r"<script[^>]*>([\s\S]*?)</script>", original_content, re.IGNORECASE)
        body_match = re.search(r"<body[^>]*>([\s\S]*?)</body>", original_content, re.IGNORECASE)

        existing_style = style_match.group(1).strip() if style_match else ""
        existing_script = script_match.group(1).strip() if script_match else ""
        existing_body = body_match.group(1).strip() if body_match else ""

        # Jika user meminta dark mode, ubah background & warna teks dengan rapi
        if wants_dark:
            bg_val = "#0f172a"
            card_bg = "#1e293b"
            fg_val = "#f1f5f9"
            h2_val = "#93c5fd"
            mode_note = "tema gelap (dark mode)"
        else:
            bg_val = "#f8fafc"
            card_bg = "#ffffff"
            fg_val = "#1e293b"
            h2_val = "#34495e"
            mode_note = "struktur HTML5 lengkap dan rapi"

        title_text = Path(file_name).stem.replace("_", " ").title()
        # Jika style lama sudah ada, perbarui/lengkapi secara non-destruktif
        if existing_style:
            updated_style = existing_style
            if wants_dark:
                updated_style = re.sub(
                    r"background-color\s*:\s*[^;]+;",
                    f"background-color: {bg_val};",
                    updated_style,
                    flags=re.IGNORECASE,
                )
                if "color:" not in updated_style.lower():
                    updated_style = f"    body {{ color: {fg_val}; }}\n{updated_style}"
                updated_style = re.sub(
                    r"(h2\s*\{[^}]*color\s*:\s*)([^;]+)(;)",
                    rf"\g<1>{h2_val}\g<3>",
                    updated_style,
                    flags=re.IGNORECASE,
                )
            extra_css = (
                f"\n    .card {{\n"
                f"      max-width: 680px;\n"
                f"      margin: 24px auto;\n"
                f"      padding: 24px;\n"
                f"      background: {card_bg};\n"
                f"      color: {fg_val};\n"
                f"      border-radius: 10px;\n"
                f"      border: 1px solid rgba(148, 163, 184, 0.25);\n"
                f"    }}\n"
                f"    .btn {{\n"
                f"      padding: 10px 16px;\n"
                f"      border: none;\n"
                f"      border-radius: 6px;\n"
                f"      background: #2563eb;\n"
                f"      color: #ffffff;\n"
                f"      font-weight: 600;\n"
                f"      cursor: pointer;\n"
                f"    }}"
                if ".card" not in updated_style
                else ""
            )
            final_style = f"    {updated_style}{extra_css}"
        else:
            final_style = (
                f"    body {{\n"
                f"      font-family: system-ui, -apple-system, sans-serif;\n"
                f"      background-color: {bg_val};\n"
                f"      color: {fg_val};\n"
                f"      margin: 24px;\n"
                f"      text-align: center;\n"
                f"    }}\n"
                f"    h1 {{ font-size: 2.2rem; margin-bottom: 8px; }}\n"
                f"    h2 {{ color: {h2_val}; font-size: 1.35rem; margin-top: 0; }}"
            )

        if existing_body:
            # Bersihkan tag style/script duplikat jika sebelumnya ada di dalam body
            clean_body = re.sub(r"<style[^>]*>[\s\S]*?</style>", "", existing_body, flags=re.IGNORECASE)
            clean_body = re.sub(r"<script[^>]*>[\s\S]*?</script>", "", clean_body, flags=re.IGNORECASE).strip()
            final_body = clean_body or (
                f'  <main class="card">\n'
                f"    <h1>{title_text}</h1>\n"
                f"    <h2>Halaman HTML5 siap digunakan</h2>\n"
                f'    <button class="btn" id="btnTest" type="button">Klik untuk Uji</button>\n'
                f"  </main>"
            )
        else:
            final_body = (
                f'  <main class="card">\n'
                f"    <h1>{title_text}</h1>\n"
                f"    <h2>Halaman HTML5 terstruktur rapi</h2>\n"
                f'    <p id="infoText">File <code>{file_name}</code> sudah dilengkapi tag HTML5 semantik.</p>\n'
                f'    <button class="btn" id="btnTest" type="button">Uji Interaksi</button>\n'
                f"  </main>"
            )

        if existing_script:
            final_script = existing_script
        else:
            final_script = (
                "    document.getElementById('btnTest')?.addEventListener('click', () => {\n"
                "      const info = document.getElementById('infoText');\n"
                "      if (info) info.textContent = 'Interaksi tombol berhasil berjalan!';\n"
                "    });"
            )

        result_html = (
            f"<!DOCTYPE html>\n"
            f'<html lang="id">\n'
            f"<head>\n"
            f'  <meta charset="UTF-8" />\n'
            f'  <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
            f"  <title>{title_text}</title>\n"
            f"  <style>\n"
            f"{final_style}\n"
            f"  </style>\n"
            f"</head>\n"
            f"<body>\n"
            f"{final_body}\n\n"
            f"  <script>\n"
            f"{final_script}\n"
            f"  </script>\n"
            f"</body>\n"
            f"</html>"
        )
        explanation = (
            f"Saya menyiapkan pembaruan untuk **`{file_name}`** dengan {mode_note} "
            f"(melengkapi `<!DOCTYPE html>`, `<head>`, `<body>` sambil mempertahankan "
            f"`<style>` dan `<script>` yang sudah Anda tulis). Silakan tinjau **Diff** lalu klik **Accept** jika sudah sesuai."
        )
        return explanation, result_html

    def _build_chat_response(
        message: str,
        context: dict[str, Any],
        override_language: str | None = None,
        extra_vars: dict[str, Any] | None = None,
        session_id: str = "default",
        images: list[dict[str, Any]] | None = None,
        cache_threshold_mb: float = 200.0,
        engine_mode: str = "classic",
        online_docs_enabled: bool = False,
        ollama_model: str = "qwen2.5-coder:1.5b",
        ollama_url: str | None = None,
        browser_headless: bool = True,
        external_llm_url: str = "",
        external_llm_model: str = "",
        external_llm_api_key: str = "",
    ) -> dict[str, Any]:
        req_started = time.monotonic()
        norm_mode = (
            engine_mode
            if engine_mode in ("classic", "hybrid_llm", "external_llm", "compare")
            else "classic"
        )
        sid = brain.sanitize_session_id(session_id)
        session_mem = brain.get_session_memory_summary(sid)
        safe_message_for_memory = redact_credentials(message)

        # 1. Simpan & analisis gambar lokal (jika user upload / paste / drag screenshot)
        saved_images: list[dict[str, Any]] = []
        image_analyses: list[dict[str, Any]] = []
        ocr_chunks: list[str] = []
        raw_images_b64: list[str] = []
        for img_item in (images or [])[:4]:
            b64 = str(img_item.get("dataBase64") or img_item.get("data_base64") or "").strip()
            if not b64:
                continue
            raw_images_b64.append(b64)
            fname = str(img_item.get("fileName") or img_item.get("file_name") or "screenshot.png")
            mime = str(img_item.get("mimeType") or img_item.get("mime_type") or "image/png")
            try:
                saved = brain.save_media_image(sid, fname, b64, mime)
                saved_images.append(saved)
                analyzed = image_analyzer.analyze(saved["file_path"])
                analyzed["stored_name"] = saved["stored_name"]
                analyzed["file_path"] = saved["file_path"]
                image_analyses.append(analyzed)
                if analyzed.get("ocr_text"):
                    ocr_chunks.append(analyzed["ocr_text"])
            except Exception as exc:
                image_analyses.append({"ok": False, "file_name": fname, "error": str(exc)})

        # 2. Cek apakah user menanyakan memori konteks sesi (`brain`)
        msg_l = (message or "").lower()
        is_memory_query = bool(
            not saved_images
            and re.search(
                r"\b(tadi bahas apa|ingat konteks|konteks sesi|ringkasan sesi|file apa yang terakhir|riwayat sesi|apa yang tadi|memori brain)\b",
                msg_l,
            )
        )
        if is_memory_query:
            recent_f = ", ".join(f"`{f['fileName']}`" for f in session_mem["recent_files"]) or "belum ada"
            accepted_f = ", ".join(f"`{f['fileName']}` ({f['mode']})" for f in session_mem["accepted_files"]) or "belum ada"
            last_topics = [m["user"][:80] for m in session_mem["recent_messages"][-3:]]
            topics_md = "\n".join(f"- {t}" for t in last_topics) if last_topics else "- Belum ada percakapan sebelumnya di sesi ini."
            mem_answer = (
                f"**Memori Sesi Aktif (`brain/{sid}`):**\n"
                f"- **Jumlah giliran**: {session_mem['turns_count']} pesan | **Gambar tersimpan**: {session_mem['images_count']}\n"
                f"- **Bahasa terakhir**: `{session_mem['last_language'] or 'belum terdeteksi'}` | **Topik terakhir**: `{session_mem['last_topic'] or 'umum'}`\n"
                f"- **File terakhir dibahas**: {recent_f}\n"
                f"- **File yang sudah di-Accept**: {accepted_f}\n\n"
                f"**Percakapan Terakhir:**\n{topics_md}"
            )
            cache_stats = brain.get_cache_stats(threshold_mb=cache_threshold_mb)
            return {
                "status": "ok",
                "needs_clarification": False,
                "can_learn": False,
                "answer": mem_answer,
                "code": "",
                "code_language": session_mem["last_language"] or "plaintext",
                "proposed_change": None,
                "image_analyses": [],
                "sources": [{"type": "brain_memory", "label": f"Sumber: Local Brain ({sid})", "sdk_version": None, "score": 1.0}],
                "deprecated_warnings": [],
                "version_info": {"installed_sdk_version": None, "compatible": True},
                "brain_context": {
                    "session_id": sid,
                    "turns_count": session_mem["turns_count"],
                    "last_language": session_mem["last_language"],
                    "recent_files": [f["fileName"] for f in session_mem["recent_files"]],
                    "cache_mb": cache_stats["cache_mb"],
                    "exceeds_threshold": cache_stats["exceeds_threshold"],
                    "threshold_mb": cache_stats["threshold_mb"],
                },
                "analysis": {
                    "language": session_mem["last_language"] or "general",
                    "language_confidence": 1.0,
                    "language_source": "brain_memory",
                    "intent": "general_qa",
                    "intent_confidence": 1.0,
                    "topic": session_mem["last_topic"] or "general",
                    "best_score": 1.0,
                },
            }

        # 2b. Navigasi & Inspeksi Folder/Proyek di Seluruh OS (Linux/Windows/macOS)
        def _handle_os_navigation_query() -> dict[str, Any] | None:
            if saved_images:
                return None
            # Jika user meminta membuat file baru -> biarkan file_creator menanganinya
            if re.search(r"\b(?:buat(?:kan)?|bikin(?:kan)?|create|tambah(?:kan)?)\s+(?:(?:sebuah|beberapa|\d+)\s+)?file(?:\s+baru)?\b", msg_l):
                return None
            os_info = os_nav.get_os_info()
            ws_path = context.get("workspacePath") or context.get("workspace_path")
            cur_dir = session_mem.get("current_dir") or ws_path or os_info["home_dir"]

            # A. Cek posisi folder & OS saat ini ("lagi di folder mana", "pwd", "os apa ini")
            if re.search(
                r"\b(lagi di folder mana|berada di mana|posisi folder|folder sekarang|direktori sekarang|os apa ini|sistem operasi|pwd)\b",
                msg_l,
            ):
                std_lines = "\n".join(
                    f"- **{k.capitalize()}**: `{v}`" for k, v in os_info["standard_folders"].items()
                )
                ans = (
                    f"**Informasi OS & Lokasi Aktif:**\n"
                    f"- **Sistem Operasi**: `{os_info['os_label']}` ({os_info['system']} {os_info['architecture']})\n"
                    f"- **Lokasi Aktif Sesi (`current_dir`)**: `{cur_dir}`\n"
                    f"- **Workspace VS Code**: `{ws_path or 'Belum dibuka'}`\n\n"
                    f"**Folder Standar Terdeteksi:**\n{std_lines}"
                )
                return {
                    "answer": ans,
                    "code": "",
                    "code_language": "plaintext",
                    "source_label": f"Sumber: OS Navigator ({os_info['os_label']})",
                    "current_dir": cur_dir,
                }

            # B. Cari file / proyek di folder OS ("cari proyek flutter di documents", "cari file X di folder Y")
            m_find = re.search(
                r"\b(?:cari|temukan|find|search)\s+(?:proyek|project|folder|file)?\s*([a-zA-Z0-9_.-]+)(?:\s+(?:di|dalam|in)\s+(?:folder\s+)?(.+))?$",
                message.strip(),
                re.IGNORECASE,
            )
            if m_find and re.search(r"\b(folder|direktori|documents|dokumen|downloads|desktop|proyek|project|di sini|home)\b", msg_l):
                kw = m_find.group(1).strip()
                raw_where = (m_find.group(2) or "").strip()
                if raw_where.lower() in ("", "sini", "di sini"):
                    search_root = Path(cur_dir)
                else:
                    search_root = os_nav.resolve_path(raw_where, current_dir=cur_dir, workspace_path=ws_path) or Path(cur_dir)
                hits = os_nav.find_in_directory(search_root, kw)
                if hits:
                    hit_lines = [
                        f"- `{h['relative_path']}` ({h['project_type'] or h['kind']}) -> `{h['path']}`"
                        for h in hits[:15]
                    ]
                    ans = (
                        f"Ditemukan **{len(hits)}** hasil untuk `{kw}` di `{search_root}`:\n\n"
                        + "\n".join(hit_lines)
                    )
                else:
                    ans = f"Tidak ditemukan file/proyek dengan nama `{kw}` di `{search_root}` (kedalaman maks 4 level)."
                return {
                    "answer": ans,
                    "code": "",
                    "code_language": "plaintext",
                    "source_label": f"Sumber: OS Search ({search_root})",
                    "current_dir": str(search_root),
                }

            # C. Arahkan / buka / lihat isi / baca folder atau proyek lain di OS
            nav_patterns = [
                r"\b(?:arahkan|pindah|masuk|buka|cek|lihat isi|lihat|tampilkan|explore|scan|baca proyek|baca project|baca folder|cd|ls)\s+(?:ke\s+)?(?:isi\s+)?(?:folder|direktori|dir|proyek|project|program|path)?\s*(.+)$",
                r"\b(?:isi|daftar)\s+(?:folder|direktori)\s+(.+)$",
                r"\b(?:ada\s+apa(?:\s+saja|\s+aja)?|apa\s+isi(?:nya)?)\s+(?:di\s+)?(?:dalam\s+)?(?:folder|direktori)\s+(.+)$",
            ]
            target_raw = None
            explicit_abs_path = os_nav.extract_explicit_os_path(message)
            wants_index_proj = bool(re.search(r"\b(baca proyek|baca project|pelajari proyek|index|scan|contoh program)\b", msg_l))

            # PRIORITAS 1: Jika user menulis path OS eksplisit (/home/..., ~/..., C:\...), SELALU baca secara lokal!
            if explicit_abs_path:
                target_raw = explicit_abs_path
            else:
                for pat in nav_patterns:
                    m_nav = re.search(pat, message.strip(), re.IGNORECASE)
                    if m_nav:
                        cand = m_nav.group(1).strip().rstrip("?.!")
                        cand = re.sub(
                            r"\s+(?:dong|ya|sekarang|di os|di linux|di ubuntu|di windows|di mac|di laptop|di komputer)$",
                            "",
                            cand,
                            flags=re.IGNORECASE,
                        ).strip()
                        if cand:
                            target_raw = cand
                            break

            if target_raw:
                resolved = os_nav.resolve_path(target_raw, current_dir=cur_dir, workspace_path=ws_path)
                if resolved and resolved.is_dir():
                    # Jika user menanyakan ukuran total / berapa GB / berapa file di folder tersebut -> hitung rekursif!
                    wants_size_gb = bool(
                        re.search(
                            r"\b(berapa\s+(?:gb|mb|kb|byte|besar|ukuran)|total\s+(?:semua\s+)?(?:file|ukuran|size)|ukuran\s+(?:total|folder)|size)\b",
                            msg_l,
                        )
                    )
                    if wants_size_gb:
                        sz_info = os_nav.compute_recursive_size(resolved)
                        if sz_info.get("ok"):
                            brain.set_current_dir(sid, str(resolved))
                            size_headline = (
                                f"**{sz_info['total_gb']} GB** (`{sz_info['total_mb']} MB`)"
                                if sz_info["total_gb"] >= 0.1
                                else f"**{sz_info['total_mb']} MB**"
                            )
                            largest_lines = "\n".join(
                                f"- `{lf['relative_path']}` ({lf['size_mb']} MB)"
                                for lf in sz_info.get("largest_files", [])
                            )
                            trunc_note = " *(dibatasi 80.000 file pertama)*" if sz_info.get("truncated") else ""
                            ans = (
                                f"**Total Ukuran Folder (`{resolved}`):**\n"
                                f"- **Total Ukuran Rekursif**: {size_headline}{trunc_note}\n"
                                f"- **Total File**: `{sz_info['total_files']:,}` file di dalam `{sz_info['total_dirs']:,}` subfolder\n"
                                + (f"\n**5 File Terbesar:**\n{largest_lines}" if largest_lines else "")
                            )
                            return {
                                "answer": ans,
                                "code": "",
                                "code_language": "plaintext",
                                "source_label": f"Sumber: OS Disk Calculator ({resolved})",
                                "current_dir": str(resolved),
                            }

                    dir_info = os_nav.inspect_directory(resolved)
                    brain.set_current_dir(sid, str(resolved), project_info=dir_info.get("current_project"))
                    md = os_nav.format_directory_markdown(dir_info, os_info)

                    # Jika folder tersebut sebuah proyek (atau user minta baca/pelajari proyek), otomatis index simbolnya!
                    if dir_info.get("is_project") or wants_index_proj:
                        scan_res = sdk_scanner.scan_workspace(resolved, max_files=60)
                        doc_indexer.index_directory(
                            resolved,
                            language=(dir_info.get("current_project") or {}).get("language", "general"),
                            source_name=f"RefProject:{resolved.name}",
                        )
                        doc_indexer.rebuild_search_index()
                        if scan_res["symbols_indexed"] > 0:
                            md += (
                                f"\n\n**Otomatis Di-Index ke Pengetahuan Lokal:** "
                                f"`{scan_res['symbols_indexed']}` simbol kode dari `{scan_res['files_scanned']}` file "
                                f"di proyek `{resolved.name}` sekarang sudah bisa Anda tanyakan langsung!"
                            )
                    return {
                        "answer": md,
                        "code": "",
                        "code_language": "plaintext",
                        "source_label": f"Sumber: OS Navigator ({resolved})",
                        "current_dir": str(resolved),
                    }
                if resolved and resolved.is_file():
                    file_res = os_nav.read_file_safe(resolved)
                    if file_res.get("ok"):
                        brain.set_current_dir(sid, str(resolved.parent))
                        ext_lang = nlp.language_detector.detect_from_context({"filePath": str(resolved)}) or "plaintext"
                        ans = (
                            f"**Membaca File Lokal:** `{resolved}` ({file_res['lines']} baris, {file_res['size_bytes']} byte)"
                            + (" — *sebagian dipotong karena panjang.*" if file_res.get("truncated") else "")
                        )
                        return {
                            "answer": ans,
                            "code": file_res["content"],
                            "code_language": ext_lang,
                            "source_label": f"Sumber: OS File Reader ({resolved})",
                            "current_dir": str(resolved.parent),
                        }
                    return {
                        "answer": file_res.get("error", "Gagal membaca file."),
                        "code": "",
                        "code_language": "plaintext",
                        "source_label": f"Sumber: OS File Reader ({resolved})",
                        "current_dir": cur_dir,
                    }
                # Jika user menulis path OS eksplisit tapi folder/file belum ada -> jawab jujur lokal, JANGAN lempar ke Web Search!
                if explicit_abs_path:
                    return {
                        "answer": os_nav.describe_missing_path(explicit_abs_path),
                        "code": "",
                        "code_language": "plaintext",
                        "source_label": f"Sumber: OS Navigator ({os_info['os_label']})",
                        "current_dir": cur_dir,
                    }

            # D. Pertanyaan spesifikasi komputer / laptop lokal ("spek laptop saya", "RAM berapa", "penyimpanan tersisa")
            if re.search(
                r"\b(spek\s+(?:laptop|komputer|pc)|spesifikasi\s+(?:laptop|komputer|pc)|ram\s+(?:saya|laptop|komputer)\s+berapa|"
                r"cpu\s+(?:saya|laptop)|gpu\s+(?:saya|laptop)|penyimpanan\s+(?:tersisa|laptop)|disk\s+(?:tersisa|usage))\b",
                msg_l,
            ):
                import shutil as _shutil

                rep = sys_profiler.get_full_report(ollama_url=ollama_url)
                du = _shutil.disk_usage(os_nav.home_dir)
                free_gb = round(du.free / (1024 ** 3), 1)
                total_disk_gb = round(du.total / (1024 ** 3), 1)
                rec = rep["recommendation"]
                ans = (
                    f"**Spesifikasi Komputer Lokal Anda ({os_info['os_label']}):**\n"
                    f"- **CPU**: `{rep['cpu']['model']}` ({rep['cpu']['logical_cores']} threads)\n"
                    f"- **RAM**: `{rep['ram']['total_gb']} GB` total (`{rep['ram']['available_gb']} GB` tersedia)\n"
                    f"- **GPU**: `{rep['gpu']['name']}` ({rep['gpu']['accelerator']})\n"
                    f"- **Penyimpanan (`{os_nav.home_dir}`)**: `{free_gb} GB` bebas dari `{total_disk_gb} GB`\n"
                    f"- **Tier & Rekomendasi Ollama**: `{rec['tier']}` → **`{rec['recommended_model']}`**"
                )
                return {
                    "answer": ans,
                    "code": "",
                    "code_language": "plaintext",
                    "source_label": f"Sumber: Local System Profiler ({os_info['os_label']})",
                    "current_dir": cur_dir,
                    "intent": "system_info",
                }

            return None

        browser_task_pre = extract_browser_task(message)
        recordings_query_pre = detect_recordings_query(message)
        agent_task_pre = detect_agent_task(message)
        is_create_local_pre = bool(
            re.search(
                r"\b(?:buat(?:kan)?|bikin(?:kan)?|create|bangun|scaffold|mkdir)\s+"
                r"(?:(?:sebuah|beberapa|\d+)\s+)?(?:file|folder|direktori|dir|struktur|"
                r"[a-z0-9_/-]+\.[a-z0-9]{1,6})\b",
                msg_l,
            )
        )
        os_nav_hit = (
            None
            if (browser_task_pre or recordings_query_pre or agent_task_pre or is_create_local_pre)
            else _handle_os_navigation_query()
        )
        if os_nav_hit is not None:
            updated_sess = brain.record_turn(
                session_id=sid,
                user_message=message,
                assistant_answer=os_nav_hit["answer"],
                language=os_nav_hit["code_language"] if os_nav_hit["code_language"] != "plaintext" else session_mem.get("last_language"),
                intent="os_navigation",
                topic="file_io",
                attached_files=[],
                saved_images=[],
                code_snippet=os_nav_hit["code"],
            )
            c_stats = brain.get_cache_stats(threshold_mb=cache_threshold_mb)
            total_latency_ms = int((time.monotonic() - req_started) * 1000)
            return {
                "status": "ok",
                "needs_clarification": False,
                "can_learn": False,
                "answer": os_nav_hit["answer"],
                "code": os_nav_hit["code"],
                "code_language": os_nav_hit["code_language"],
                "proposed_change": None,
                "image_analyses": [],
                "web_references": [],
                "flags": {
                    "engine_mode": norm_mode,
                    "engine_used": "classic_local",
                    "online_docs_enabled": bool(online_docs_enabled),
                    "online_docs_used": False,
                    "error_analyzer_hit": False,
                    "ollama_model": ollama_model,
                    "classic_latency_ms": total_latency_ms,
                    "latency_ms": total_latency_ms,
                },
                "sources": [{"type": "os_navigator", "label": os_nav_hit["source_label"], "sdk_version": None, "score": 1.0}],
                "deprecated_warnings": [],
                "version_info": {"installed_sdk_version": None, "compatible": True},
                "brain_context": {
                    "session_id": sid,
                    "turns_count": len(updated_sess.get("messages", [])),
                    "last_language": updated_sess.get("last_language"),
                    "current_dir": os_nav_hit.get("current_dir") or updated_sess.get("current_dir"),
                    "recent_files": [f["fileName"] for f in updated_sess.get("recent_files", [])[:4]],
                    "cache_mb": c_stats["cache_mb"],
                    "exceeds_threshold": c_stats["exceeds_threshold"],
                    "threshold_mb": c_stats["threshold_mb"],
                },
                "analysis": {
                    "language": os_nav_hit["code_language"],
                    "language_confidence": 0.98,
                    "language_source": "os_navigator",
                    "intent": os_nav_hit.get("intent", "os_navigation"),
                    "intent_confidence": 0.98,
                    "topic": "file_io",
                    "best_score": 1.0,
                },
            }

        # 3. Prioritaskan konteks file terlampir (@mention / Drag-Drop), atau fallback ke memori Brain!
        attached_files = list(context.get("attachedFiles") or [])
        if (
            not attached_files
            and session_mem["recent_files"]
            and re.search(r"\b(file tadi|yang tadi|ubah lagi|lanjut|perbaiki lagi|warnanya|dark mode|light mode)\b", msg_l)
        ):
            last_file = session_mem["recent_files"][0]
            lpath = Path(last_file["filePath"])
            if lpath.exists() and lpath.is_file() and lpath.stat().st_size <= 60_000:
                try:
                    attached_files = [
                        {
                            **last_file,
                            "content": lpath.read_text(encoding="utf-8", errors="ignore"),
                        }
                    ]
                except OSError:
                    pass

        primary_attached = attached_files[0] if attached_files else None
        selected_snippets = [
            s for s in (context.get("selectedSnippets") or [])
            if isinstance(s, dict) and str(s.get("content") or "").strip()
        ]
        effective_context = dict(context)
        if primary_attached:
            effective_context["fileName"] = primary_attached.get("fileName") or effective_context.get("fileName")
            effective_context["filePath"] = primary_attached.get("filePath") or effective_context.get("filePath")
            effective_context["languageId"] = primary_attached.get("languageId") or effective_context.get("languageId")
        elif selected_snippets:
            first_sn = selected_snippets[0]
            effective_context["fileName"] = first_sn.get("fileName") or effective_context.get("fileName")
            effective_context["filePath"] = first_sn.get("filePath") or effective_context.get("filePath")
            effective_context["languageId"] = first_sn.get("languageId") or effective_context.get("languageId")

        # Gabungkan teks OCR lokal (jika ada) ke query analisis NLP
        effective_query = message
        if ocr_chunks:
            effective_query = f"{message}\n{' '.join(ocr_chunks)}".strip()

        # Gunakan bahasa terakhir dari brain sebagai fallback ringan bila tidak ada file/override/keyword
        analysis = nlp.analyze(
            text=effective_query or "analisis gambar",
            context=effective_context,
            override_language=override_language,
        )
        if analysis.language == "unknown" and session_mem["last_language"]:
            analysis.language = session_mem["last_language"]
            analysis.language_source = "brain_memory"
            analysis.language_confidence = 0.72

        def _finalize_and_record(
            resp_dict: dict[str, Any],
            error_hit: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            # 1. Jika flag `online_docs_enabled=True`, jalankan Web Search + Live Page Scraping + cache 24 jam
            online_used = False
            online_md = ""
            web_rag_text = ""
            web_refs: list[dict[str, Any]] = []
            resp_intent_early = resp_dict.get("analysis", {}).get("intent") or ""
            wants_explicit_web = bool(re.search(r"\b(cari di web|browsing|dokumentasi online|web search|google)\b", msg_l))
            skip_web_search = (
                resp_intent_early in (
                    "image_analysis", "inspect_file", "casual_chat", "os_navigation",
                    "system_info", "create_files", "create_structure",
                    "browser_audit", "browser_recordings", "coding_agent",
                )
                or (resp_intent_early == "explain_selection" and not wants_explicit_web)
                or is_casual_conversation(message)
                or bool(os_nav.extract_explicit_os_path(message))
            )
            if online_docs_enabled and not skip_web_search and (effective_query or message).strip():
                search_q = (error_hit or {}).get("search_query") or effective_query or message
                target_lang = resp_dict.get("analysis", {}).get("language") or analysis.language
                stored_v = version_tracker.get_stored_versions().get(target_lang)
                od_res = online_docs.search(
                    query=search_q,
                    language=target_lang,
                    sdk_version=stored_v["version"] if stored_v else None,
                )
                online_md = online_docs.format_results_markdown(od_res)
                web_rag_text = online_docs.format_rag_context(
                    od_res,
                    max_chars=2400 if int(hw_inference_profile.get("num_ctx", 2048)) >= 4096 else 1300,
                )
                for r_item in (od_res.get("results") or [])[:5]:
                    web_refs.append(
                        {
                            "source": r_item.get("source", "Web"),
                            "domain": r_item.get("domain", ""),
                            "title": r_item.get("title", ""),
                            "url": r_item.get("url", ""),
                            "snippet": r_item.get("snippet", ""),
                            "scraped": bool(r_item.get("scraped")),
                        }
                    )
                if not web_refs:
                    for ref in (od_res.get("official_links") or [])[:2]:
                        web_refs.append(
                            {
                                "source": "Official Docs",
                                "domain": online_docs._domain_of(ref.get("url", "")),
                                "title": ref.get("title", ""),
                                "url": ref.get("url", ""),
                                "snippet": "Dokumentasi resmi terkait topik yang ditanyakan.",
                                "scraped": False,
                            }
                        )
                if online_md or web_refs:
                    online_used = True
                    if resp_dict.get("needs_clarification") and (od_res.get("results") or od_res.get("official_links")):
                        resp_dict["status"] = "ok"
                        resp_dict["needs_clarification"] = False
                        resp_dict["answer"] = online_md
                    elif online_md:
                        resp_dict["answer"] = f"{resp_dict.get('answer', '')}\n\n{online_md}".strip()
                    resp_dict.setdefault("sources", []).append(
                        {
                            "type": "online_docs",
                            "label": (
                                f"Sumber: Web Search & Scraper ({len(web_refs)} referensi, cache lokal)"
                                if od_res.get("cached")
                                else f"Sumber: Web Search & Scraper ({len(web_refs)} referensi, live web)"
                            ),
                            "sdk_version": stored_v["version"] if stored_v else None,
                            "score": 0.88,
                        }
                    )
            resp_dict["web_references"] = web_refs

            # 2. Tambahkan hasil analisis gambar lokal ke atas jawaban bila ada gambar
            if image_analyses:
                img_md = "\n\n".join(image_analyzer.format_analysis_markdown(a) for a in image_analyses)
                if resp_dict.get("needs_clarification"):
                    resp_dict["status"] = "ok"
                    resp_dict["needs_clarification"] = False
                    resp_dict["can_learn"] = False
                    resp_dict["answer"] = img_md
                else:
                    resp_dict["answer"] = f"{img_md}\n\n---\n\n{resp_dict['answer']}".strip()
                resp_dict["image_analyses"] = image_analyses
                resp_dict.setdefault("sources", []).append(
                    {
                        "type": "local_image",
                        "label": f"Sumber: Local Image Analyzer ({len(image_analyses)} gambar tersimpan di brain/{sid}/media)",
                        "sdk_version": None,
                        "score": 1.0,
                    }
                )
            else:
                resp_dict.setdefault("image_analyses", [])

            classic_latency_ms = int((time.monotonic() - req_started) * 1000)

            # 3. OPSI 2 (Ollama Lokal) / OPSI 3 (Local/LAN OpenAI-Compat) / COMPARE MODE
            engine_used = "classic_local"
            comparison_obj: dict[str, Any] | None = None

            if norm_mode in ("hybrid_llm", "external_llm", "compare"):
                rag_parts: list[str] = []
                resp_intent = resp_dict.get("analysis", {}).get("intent") or ""
                is_file_inspect = resp_intent == "inspect_file"
                is_image_read = resp_intent == "image_analysis"
                is_cpu_tier = int(hw_inference_profile.get("num_ctx", 2048)) < 4096

                # Hindari prompt bloat di CPU: lewati daftar SDK untuk inspeksi file/gambar sederhana
                if not is_file_inspect and not is_image_read:
                    stored_versions = version_tracker.get_stored_versions()
                    if stored_versions:
                        ver_line = ", ".join(
                            f"{v['tool_name']} {v['version']}" for v in stored_versions.values()
                        )
                        rag_parts.append(f"SDK Lokal Terinstall: {ver_line}")

                has_direct_facts = False
                if resp_dict.get("_browser_rag"):
                    rag_parts.append(str(resp_dict.pop("_browser_rag")))
                    has_direct_facts = True
                if resp_dict.get("_agent_rag"):
                    rag_parts.append(str(resp_dict.pop("_agent_rag")))
                    has_direct_facts = True
                if selected_snippets:
                    rag_parts.append(
                        format_snippet_rag_context(
                            selected_snippets,
                            max_chars=3800 if not is_cpu_tier else 1500,
                        )
                    )
                    has_direct_facts = True
                if primary_attached and primary_attached.get("content"):
                    # Jika hanya menanyakan jumlah baris/statistik tanpa minta baris spesifik -> kirim metrik ringkas (~300 char)
                    wants_line_range = bool(re.search(r"\b(?:baris|line)\s*(?:ke\s*)?\d+", msg_l))
                    compact_file = is_file_inspect and not wants_line_range
                    rag_parts.append(
                        format_file_rag_context(
                            content=str(primary_attached["content"]),
                            file_name=str(primary_attached.get("fileName") or "file"),
                            file_path=str(primary_attached.get("filePath") or ""),
                            language=str(primary_attached.get("languageId") or ""),
                            max_chars=4200 if not is_cpu_tier else 1500,
                            compact_only=compact_file,
                        )
                    )
                    has_direct_facts = True
                if image_analyses:
                    for img_an in image_analyses:
                        img_rag = image_analyzer.format_rag_context(img_an)
                        if img_rag:
                            rag_parts.append(img_rag)
                            has_direct_facts = True
                if error_hit:
                    rag_parts.append(f"Diagnosa Error Analyzer:\n{error_hit['answer']}")
                    has_direct_facts = True
                if web_rag_text:
                    rag_parts.append(web_rag_text)
                    has_direct_facts = True
                elif online_md:
                    rag_parts.append(f"Ringkasan Referensi Web:\n{online_md[:600]}")
                elif not has_direct_facts and resp_dict.get("answer") and not resp_dict.get("needs_clarification"):
                    rag_parts.append(f"Referensi KB/SDK Lokal:\n{resp_dict['answer'][:600]}")

                # Untuk pertanyaan inspeksi singkat di CPU, batasi token output agar cepat selesai (< 8 detik)
                eff_predict = int(hw_inference_profile.get("num_predict", 512))
                if is_cpu_tier and (is_file_inspect or is_image_read):
                    eff_predict = min(eff_predict, 220)

                if norm_mode == "external_llm":
                    eff_url = (external_llm_url or "").strip()
                    eff_model = (external_llm_model or "").strip()
                    # Auto-pilih server AI lokal OpenAI-compatible yang aktif bila URL kustom kosong
                    if not eff_url:
                        probed = probe_local_llm_providers(ollama_url=ollama_url or "http://127.0.0.1:11434")
                        active_local = next((p for p in probed if p["running"] and p["id"] != "ollama_local"), None) or next(
                            (p for p in probed if p["running"]), None
                        )
                        if active_local:
                            eff_url = active_local["base_url"]
                            if not eff_model and active_local["models"]:
                                eff_model = active_local["models"][0]
                    eff_model = eff_model or ollama_model
                    llm_res = external_llm_client.generate(
                        user_message=safe_message_for_memory or effective_query,
                        base_url=eff_url,
                        model=eff_model,
                        api_key=external_llm_api_key,
                        rag_context="\n\n".join(rag_parts),
                        history=[] if is_file_inspect else session_mem.get("recent_messages", []),
                        max_tokens=max(eff_predict, 768),
                    )
                else:
                    llm_res = ollama_client.generate(
                        user_message=safe_message_for_memory or effective_query,
                        model=ollama_model,
                        rag_context="\n\n".join(rag_parts),
                        ollama_url=ollama_url,
                        history=[] if is_file_inspect else session_mem.get("recent_messages", []),
                        num_ctx=int(hw_inference_profile.get("num_ctx", 2048)),
                        num_predict=eff_predict,
                        images_base64=raw_images_b64,
                    )

                if norm_mode == "compare":
                    engine_used = "compare_dual"
                    opt1_label = "OPSI 1 · CLASSIC LOCAL" + (" + ONLINE DOCS" if online_used else "")
                    opt2_label = f"OPSI 2 · HYBRID OLLAMA ({ollama_model})" + (" + ONLINE DOCS" if online_used else "")
                    comparison_obj = {
                        "option1_classic": {
                            "flag_label": opt1_label,
                            "latency_ms": classic_latency_ms,
                            "answer": resp_dict.get("answer", ""),
                            "code": resp_dict.get("code", ""),
                            "code_language": resp_dict.get("code_language", "plaintext"),
                            "sources": list(resp_dict.get("sources", [])),
                        },
                        "option2_ollama": {
                            "flag_label": opt2_label,
                            "available": bool(llm_res.get("available")),
                            "latency_ms": llm_res.get("latency_ms", 0),
                            "model": ollama_model,
                            "answer": llm_res.get("answer", "") if llm_res.get("ok") else llm_res.get("error", ""),
                            "code": llm_res.get("code", "") if llm_res.get("ok") else "",
                            "code_language": llm_res.get("code_language") or resp_dict.get("code_language", "plaintext"),
                            "error": "" if llm_res.get("ok") else llm_res.get("error", ""),
                        },
                    }
                    resp_dict["status"] = "ok"
                    resp_dict["needs_clarification"] = False
                    resp_dict["comparison"] = comparison_obj
                else:
                    # Mode hybrid_llm / external_llm: gunakan hasil LLM bila tersedia; fallback jujur ke Classic bila mati
                    if llm_res.get("ok"):
                        engine_used = "external_llm" if norm_mode == "external_llm" else "hybrid_ollama"
                        used_model_name = llm_res.get("model") or external_llm_model or ollama_model
                        resp_dict["status"] = "ok"
                        resp_dict["needs_clarification"] = False
                        resp_dict["can_learn"] = False
                        # Untuk browser_audit / coding_agent, pertahankan laporan fakta lokal di atas + analisis AI di bawah!
                        if resp_intent in ("browser_audit", "coding_agent") and resp_dict.get("answer"):
                            resp_dict["answer"] = (
                                f"{resp_dict['answer']}\n\n---\n\n**Analisis & Saran AI ({used_model_name}):**\n{llm_res['answer']}"
                            )
                        else:
                            resp_dict["answer"] = llm_res["answer"]
                        if llm_res.get("code"):
                            resp_dict["code"] = llm_res["code"]
                            if llm_res.get("code_language"):
                                resp_dict["code_language"] = llm_res["code_language"]
                            resp_dict["proposed_change"] = _build_proposed_change(
                                message=safe_message_for_memory,
                                code=resp_dict["code"],
                                code_language=resp_dict["code_language"],
                                extracted_vars=analysis.extracted_vars,
                                context=effective_context,
                                primary_attached=primary_attached,
                            )
                        else:
                            resp_dict["code"] = ""
                            resp_dict["proposed_change"] = None
                        src_tag = (
                            f"Sumber: Local/LAN OpenAI-Compat ({used_model_name}, {llm_res['latency_ms']} ms)"
                            if norm_mode == "external_llm"
                            else f"Sumber: Local Ollama ({used_model_name}, {llm_res['latency_ms']} ms)"
                        )
                        resp_dict.setdefault("sources", []).insert(
                            0,
                            {
                                "type": "external_llm" if norm_mode == "external_llm" else "local_ollama",
                                "label": src_tag,
                                "sdk_version": None,
                                "score": 1.0,
                            },
                        )
                    else:
                        engine_used = "classic_fallback"
                        mode_note_lbl = (
                            f"Local/LAN Server (`{external_llm_model or ollama_model}`)"
                            if norm_mode == "external_llm"
                            else f"Hybrid Ollama (`{ollama_model}`)"
                        )
                        resp_dict["answer"] = (
                            f"{resp_dict.get('answer', '')}\n\n"
                            f"**Catatan Mode {mode_note_lbl}:** {llm_res.get('error', '')}"
                        ).strip()
            else:
                resp_dict.pop("_browser_rag", None)
                resp_dict.pop("_agent_rag", None)

            total_latency_ms = int((time.monotonic() - req_started) * 1000)
            resp_dict["flags"] = {
                "engine_mode": norm_mode,
                "engine_used": engine_used,
                "online_docs_enabled": bool(online_docs_enabled),
                "online_docs_used": online_used,
                "error_analyzer_hit": bool(error_hit),
                "ollama_model": ollama_model,
                "classic_latency_ms": classic_latency_ms,
                "latency_ms": total_latency_ms,
            }

            updated_sess = brain.record_turn(
                session_id=sid,
                user_message=safe_message_for_memory or f"[{len(saved_images)} gambar]",
                assistant_answer=resp_dict.get("answer", ""),
                language=resp_dict.get("analysis", {}).get("language"),
                intent=resp_dict.get("analysis", {}).get("intent"),
                topic=resp_dict.get("analysis", {}).get("topic"),
                attached_files=attached_files,
                saved_images=saved_images,
                code_snippet=resp_dict.get("code", ""),
            )
            c_stats = brain.get_cache_stats(threshold_mb=cache_threshold_mb)
            resp_dict["brain_context"] = {
                "session_id": sid,
                "turns_count": len(updated_sess.get("messages", [])),
                "last_language": updated_sess.get("last_language"),
                "current_dir": updated_sess.get("current_dir"),
                "recent_files": [f["fileName"] for f in updated_sess.get("recent_files", [])[:4]],
                "cache_mb": c_stats["cache_mb"],
                "exceeds_threshold": c_stats["exceeds_threshold"],
                "threshold_mb": c_stats["threshold_mb"],
            }
            return resp_dict

        # Jalur percakapan santai / sapaan / cek kemampuan (tidak perlu mencari StackOverflow acak!)
        if not saved_images and not primary_attached and is_casual_conversation(message):
            if re.search(r"bahasa\s+indonesia", msg_l):
                casual_ans = (
                    "Ya, saya bisa berbahasa Indonesia! Silakan ajukan pertanyaan apa saja — baik seputar "
                    "coding (Flutter/Dart, Kotlin, Python, HTML/JS, Go, Rust), cek/ubah file (`@nama_file`), "
                    "baca screenshot (`+` → `Files`), maupun pertanyaan umum dengan mengaktifkan mode **`Ollama`** + **`Web Search`**."
                )
            elif re.search(r"(terima\s+kasih|makasih|thanks)", msg_l):
                casual_ans = "Sama-sama! Kabari saja kalau ada kode, error, atau pertanyaan lain yang ingin dibahas."
            elif re.search(r"(siapa\s+kamu|kamu\s+siapa|kamu\s+bisa\s+apa)", msg_l):
                casual_ans = (
                    "Saya **Universal Local Assistant**, asisten AI lokal Anda di VS Code. "
                    "Saya bisa membaca & mengubah file proyek (`@`), membaca teks dari screenshot (`RapidOCR`), "
                    "mendiagnosis error Flutter/Kotlin, menjelajahi folder OS, mencari & men-scrape referensi web (`Web Search`), "
                    "serta bernalar luas menggunakan Local LLM (`Ollama`)."
                )
            else:
                casual_ans = (
                    "Halo! Ada yang bisa saya bantu hari ini? Anda bisa menanyakan seputar coding, "
                    "menautkan file dengan `@`, mengirim screenshot lewat `+` → `Files`, atau mengaktifkan **`Web Search`** untuk riset online."
                )
            return _finalize_and_record(
                {
                    "status": "ok",
                    "needs_clarification": False,
                    "can_learn": False,
                    "answer": casual_ans,
                    "code": "",
                    "code_language": "plaintext",
                    "proposed_change": None,
                    "sources": [
                        {
                            "type": "local_assistant",
                            "label": "Sumber: Local Conversational Handler (0 ms)",
                            "sdk_version": None,
                            "score": 1.0,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": "general",
                        "language_confidence": 1.0,
                        "language_source": "casual_chat",
                        "intent": "casual_chat",
                        "intent_confidence": 1.0,
                        "topic": "greeting",
                        "extracted_vars": {},
                        "best_score": 1.0,
                    },
                }
            )

        # Jalur Tahap 1: Browser Agent + Recording (analisis/audit/login URL web atau localhost)
        if browser_task_pre is not None:
            eff_headless = (
                True
                if browser_task_pre["wants_headless"]
                else (False if browser_task_pre["wants_visible"] else bool(browser_headless))
            )
            b_report = browser_agent.run_audit(
                url=browser_task_pre["url"],
                session_id=sid,
                username=browser_task_pre["username"],
                password=browser_task_pre["password"],
                headless=eff_headless,
            )
            b_md = browser_agent.format_audit_markdown(b_report)
            b_rag = browser_agent.format_rag_context(b_report)
            return _finalize_and_record(
                {
                    "status": "ok" if b_report.get("ok") else "error",
                    "needs_clarification": False,
                    "can_learn": False,
                    "answer": b_md,
                    "code": "",
                    "code_language": "plaintext",
                    "proposed_change": None,
                    "browser_audit": b_report,
                    "agent_steps": b_report.get("steps", []),
                    "html_artifact_path": b_report.get("html_artifact_path", ""),
                    "_browser_rag": b_rag,
                    "sources": [
                        {
                            "type": "browser_agent",
                            "label": (
                                f"Sumber: Local Browser Agent ({b_report.get('browser_name', 'Chrome')}, "
                                f"{b_report.get('load_ms', 0)} ms, rekaman tersimpan)"
                            ),
                            "sdk_version": None,
                            "score": 1.0,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": "html",
                        "language_confidence": 0.99,
                        "language_source": "browser_agent",
                        "intent": "browser_audit",
                        "intent_confidence": 0.99,
                        "topic": "web_audit",
                        "extracted_vars": analysis.extracted_vars,
                        "best_score": 1.0,
                    },
                }
            )

        # Jalur Daftar Rekaman Browser via Prompt Alami ("lihat rekaman browser")
        if recordings_query_pre:
            recs = browser_agent.list_recordings(limit=8)
            if recs:
                rec_lines = [
                    f"- **`{r['run_id']}`** ({r['size_kb']} KB · {len(r['screenshots'])} screenshot) → `{r['video_path'] or r['dir_path']}`"
                    for r in recs
                ]
                rec_ans = (
                    f"**Arsip Rekaman Browser Agent Lokal ({len(recs)} terbaru):**\n"
                    + "\n".join(rec_lines)
                    + "\n\nKlik tombol **Buka Video (.webm)** atau **Folder Rekaman** di atas untuk memutar rekaman terakhir."
                )
                latest = recs[0]
                latest_audit_stub = {
                    "ok": False,
                    "video_path": latest.get("video_path", ""),
                    "recording_dir": latest.get("dir_path", ""),
                }
            else:
                rec_ans = (
                    "Belum ada rekaman Browser Agent yang tersimpan. "
                    "Cukup kirim link web di chat (contoh: `coba analisis web ini https://example.com`) untuk mulai merekam otomatis."
                )
                latest_audit_stub = None
            return _finalize_and_record(
                {
                    "status": "ok",
                    "needs_clarification": False,
                    "can_learn": False,
                    "answer": rec_ans,
                    "code": "",
                    "code_language": "plaintext",
                    "proposed_change": None,
                    "browser_audit": latest_audit_stub,
                    "sources": [
                        {
                            "type": "browser_recordings",
                            "label": f"Sumber: Local Browser Recordings ({len(recs)} sesi)",
                            "sdk_version": None,
                            "score": 1.0,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": "general",
                        "language_confidence": 0.99,
                        "language_source": "browser_recordings",
                        "intent": "browser_recordings",
                        "intent_confidence": 0.99,
                        "topic": "web_audit",
                        "extracted_vars": {},
                        "best_score": 1.0,
                    },
                }
            )

        # Jalur Tahap 2: Autonomous Multi-Step Coding Agent (Workspace Scan + Search + Safe CLI + Diagnostics)
        agent_task = agent_task_pre
        if agent_task is not None and not saved_images:
            ws_dir_candidate = (
                str(context.get("workspacePath") or context.get("workspace_path") or "").strip()
                or (str(Path(str(context.get("filePath"))).parent) if context.get("filePath") else "")
                or session_mem.get("current_dir")
                or str(executor.default_workspace)
            )
            a_report = coding_agent.run(
                goal=agent_task["goal"],
                workspace_path=ws_dir_candidate,
                explicit_cli=agent_task["explicit_cli"],
                wants_cli=agent_task["wants_cli"],
                search_term=agent_task["search_term"],
            )
            a_md = coding_agent.format_report_markdown(a_report)
            a_rag = coding_agent.format_rag_context(a_report)
            a_err_hit = a_report.get("error_diagnosis")
            return _finalize_and_record(
                {
                    "status": "ok" if a_report.get("ok") else "error",
                    "needs_clarification": False,
                    "can_learn": False,
                    "answer": a_md,
                    "code": (a_err_hit or {}).get("fix_code", ""),
                    "code_language": (a_err_hit or {}).get("language", "plaintext"),
                    "proposed_change": None,
                    "coding_agent_report": a_report,
                    "agent_steps": a_report.get("agent_steps", []),
                    "html_artifact_path": a_report.get("html_artifact_path", ""),
                    "_agent_rag": a_rag,
                    "sources": [
                        {
                            "type": "coding_agent",
                            "label": (
                                f"Sumber: Autonomous Local Coding Agent "
                                f"({len(a_report.get('agent_steps') or [])} langkah, {a_report.get('duration_ms', 0)} ms)"
                            ),
                            "sdk_version": None,
                            "score": 1.0,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": analysis.language if analysis.language != "unknown" else "general",
                        "language_confidence": 0.99,
                        "language_source": "coding_agent",
                        "intent": "coding_agent",
                        "intent_confidence": 0.99,
                        "topic": "agent_workflow",
                        "extracted_vars": analysis.extracted_vars,
                        "best_score": 1.0,
                    },
                },
                error_hit=a_err_hit,
            )

        # Jalur Pembuatan Folder Baru & Struktur Folder/File Sesuai `.md` atau Preset Arsitektur
        if not saved_images:
            active_fp_str = str(context.get("filePath") or "").strip()
            ws_dir_str = str(context.get("workspacePath") or context.get("workspace_path") or "").strip()
            struct_base_dir = (
                ws_dir_str
                or (str(Path(active_fp_str).parent) if active_fp_str else "")
                or session_mem.get("current_dir")
                or ""
            )
            struct_req = detect_structure_or_folder_request(
                message=message,
                target_dir=struct_base_dir or None,
                attached_files=attached_files,
            )
            if struct_req is not None:
                props = struct_req.get("proposals") or []
                first_sp = props[0] if props else None
                return _finalize_and_record(
                    {
                        "status": "ok",
                        "needs_clarification": False,
                        "can_learn": False,
                        "answer": struct_req["answer"],
                        "code": struct_req["code"],
                        "code_language": struct_req["language"],
                        "created_folders": struct_req["created_folders"],
                        "proposed_change": (
                            {
                                "suggested_file_name": first_sp["file_name"],
                                "explicit_target_file": first_sp["target_path"] or None,
                                "action_hint": "create",
                                "replace_full": True,
                                "language": first_sp["language"],
                                "active_file_path": active_fp_str or None,
                            }
                            if first_sp
                            else None
                        ),
                        "proposed_changes": props,
                        "sources": [
                            {
                                "type": "structure_scaffolder",
                                "label": struct_req["source_label"],
                                "sdk_version": None,
                                "score": 1.0,
                            }
                        ],
                        "deprecated_warnings": [],
                        "version_info": {"installed_sdk_version": None, "compatible": True},
                        "analysis": {
                            "language": struct_req["language"],
                            "language_confidence": 0.99,
                            "language_source": "structure_scaffolder",
                            "intent": "create_structure",
                            "intent_confidence": 0.99,
                            "topic": "scaffolding",
                            "extracted_vars": analysis.extracted_vars,
                            "best_score": 1.0,
                        },
                    }
                )

        # Jalur Pembuatan 1 atau Banyak File Baru Lokal ("buat file baru disini index.html dan try.json")
        if not saved_images:
            active_fp_str = str(context.get("filePath") or "").strip()
            ws_dir_str = str(context.get("workspacePath") or context.get("workspace_path") or "").strip()
            create_base_dir = (
                str(Path(active_fp_str).parent)
                if active_fp_str
                else (ws_dir_str or session_mem.get("current_dir") or "")
            )
            created_req = detect_create_files_request(
                message,
                target_dir=create_base_dir or None,
                attached_files=attached_files,
            )
            if created_req is not None:
                first_p = created_req["proposals"][0]
                return _finalize_and_record(
                    {
                        "status": "ok",
                        "needs_clarification": False,
                        "can_learn": False,
                        "answer": created_req["answer"],
                        "code": created_req["code"],
                        "code_language": created_req["language"],
                        "proposed_change": {
                            "suggested_file_name": first_p["file_name"],
                            "explicit_target_file": first_p["target_path"] or None,
                            "action_hint": "create",
                            "replace_full": True,
                            "language": first_p["language"],
                            "active_file_path": active_fp_str or None,
                        },
                        "proposed_changes": created_req["proposals"],
                        "sources": [
                            {
                                "type": "file_creator",
                                "label": f"Sumber: Local Multi-File Creator ({len(created_req['proposals'])} file siap Accept)",
                                "sdk_version": None,
                                "score": 1.0,
                            }
                        ],
                        "deprecated_warnings": [],
                        "version_info": {"installed_sdk_version": None, "compatible": True},
                        "analysis": {
                            "language": created_req["language"],
                            "language_confidence": 0.99,
                            "language_source": "file_creator",
                            "intent": "create_files",
                            "intent_confidence": 0.99,
                            "topic": "file_creation",
                            "extracted_vars": analysis.extracted_vars,
                            "best_score": 1.0,
                        },
                    }
                )

        # Jalur Analisis Potongan Kode Terpilih dari Editor (Ctrl+L -> file.py#L2000-2008)
        if selected_snippets:
            sel_text_all = "\n".join(str(s.get("content") or "") for s in selected_snippets)
            sel_err = error_analyzer.analyze_text(f"{message}\n{sel_text_all}")
            sel_analysis = analyze_selected_snippets(message, selected_snippets)
            if sel_analysis is not None:
                sel_lang = sel_analysis["language"]
                refs_lbl = ", ".join(sel_analysis["refs"])
                combined_ans = sel_analysis["answer"]
                fix_code = ""
                if sel_err is not None:
                    combined_ans = f"{sel_analysis['answer']}\n\n---\n\n{sel_err['answer']}"
                    fix_code = sel_err["fix_code"]
                return _finalize_and_record(
                    {
                        "status": "ok",
                        "needs_clarification": False,
                        "can_learn": False,
                        "answer": combined_ans,
                        "code": fix_code,
                        "code_language": sel_lang,
                        "proposed_change": None,
                        "sources": [
                            {
                                "type": "selected_snippet",
                                "label": f"Sumber: Potongan Kode Terpilih ({refs_lbl})",
                                "sdk_version": None,
                                "score": 1.0,
                            }
                        ],
                        "deprecated_warnings": [],
                        "version_info": {"installed_sdk_version": None, "compatible": True},
                        "analysis": {
                            "language": sel_lang,
                            "language_confidence": 0.99,
                            "language_source": "selected_snippet",
                            "intent": "explain_selection",
                            "intent_confidence": 0.99,
                            "topic": "code_explanation",
                            "extracted_vars": analysis.extracted_vars,
                            "best_score": 1.0,
                        },
                    },
                    error_hit=sel_err,
                )

        # Jalur Error Analyzer Mobile (Flutter/Dart 3.x & Kotlin/Android)
        error_diagnosis = error_analyzer.analyze_text(effective_query or message)
        if error_diagnosis is not None:
            err_lang = error_diagnosis["language"]
            return _finalize_and_record(
                {
                    "status": "ok",
                    "needs_clarification": False,
                    "can_learn": False,
                    "answer": error_diagnosis["answer"],
                    "code": error_diagnosis["fix_code"],
                    "code_language": err_lang,
                    "proposed_change": _build_proposed_change(
                        message=message,
                        code=error_diagnosis["fix_code"],
                        code_language=err_lang,
                        extracted_vars=analysis.extracted_vars,
                        context=effective_context,
                        primary_attached=primary_attached,
                    ),
                    "sources": [
                        {
                            "type": "error_analyzer",
                            "label": f"Sumber: Mobile Error Analyzer Lokal ({error_diagnosis['error_id']})",
                            "sdk_version": None,
                            "score": 0.98,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": err_lang,
                        "language_confidence": 0.98,
                        "language_source": "error_analyzer",
                        "intent": "explain_error",
                        "intent_confidence": 0.98,
                        "topic": "error_handling",
                        "extracted_vars": analysis.extracted_vars,
                        "best_score": 0.98,
                    },
                },
                error_hit=error_diagnosis,
            )

        # 3b. Jika user bertanya tentang "file ini" tanpa @mention tapi ada file aktif di VS Code, muat kontennya aman
        if (
            not primary_attached
            and context.get("filePath")
            and re.search(
                r"\b(file\s+ini|kode\s+ini|codingan\s+ini|berapa\s+(?:line|baris)|jumlah\s+(?:line|baris)|line\s+code|baris\s+kode|baris\s+\d+|line\s+\d+)\b",
                msg_l,
            )
        ):
            active_fp = Path(str(context["filePath"]))
            safe_read = os_nav.read_file_safe(active_fp)
            if safe_read.get("ok"):
                primary_attached = {
                    "fileName": context.get("fileName") or active_fp.name,
                    "relativePath": context.get("fileName") or active_fp.name,
                    "filePath": str(active_fp),
                    "languageId": context.get("languageId") or "",
                    "content": safe_read["content"],
                }

        # Jalur inspeksi file lokal deterministik (hitung baris, struktur, cek isi baris — 100% akurat & < 5 ms)
        if primary_attached and isinstance(primary_attached.get("content"), str):
            inspected = answer_file_question(
                message=message,
                content=primary_attached["content"],
                file_name=str(primary_attached.get("fileName") or "file"),
                file_path=str(primary_attached.get("filePath") or ""),
                language=str(primary_attached.get("languageId") or ""),
            )
            if inspected is not None:
                insp_lang = inspected["language"]
                return _finalize_and_record(
                    {
                        "status": "ok",
                        "needs_clarification": False,
                        "can_learn": False,
                        "answer": inspected["answer"],
                        "code": "",
                        "code_language": insp_lang,
                        "proposed_change": None,
                        "sources": [
                            {
                                "type": "file_inspector",
                                "label": f"Sumber: Local File Inspector ({primary_attached.get('relativePath') or primary_attached.get('fileName')})",
                                "sdk_version": None,
                                "score": 1.0,
                            }
                        ],
                        "deprecated_warnings": [],
                        "version_info": {"installed_sdk_version": None, "compatible": True},
                        "analysis": {
                            "language": insp_lang,
                            "language_confidence": 0.99,
                            "language_source": "attached_file",
                            "intent": "inspect_file",
                            "intent_confidence": 0.98,
                            "topic": "file_inspection",
                            "extracted_vars": analysis.extracted_vars,
                            "best_score": 1.0,
                        },
                    }
                )

        # Jalur khusus transformasi file HTML yang di-mention/di-drag (100% lokal)
        if (
            primary_attached
            and str(primary_attached.get("fileName", "")).lower().endswith((".html", ".htm"))
            and isinstance(primary_attached.get("content"), str)
        ):
            transformed = _transform_attached_html(
                message=message,
                file_name=str(primary_attached.get("fileName")),
                original_content=primary_attached.get("content", ""),
            )
            if transformed:
                exp_text, new_html = transformed
                return _finalize_and_record(
                    {
                        "status": "ok",
                        "needs_clarification": False,
                        "can_learn": False,
                        "answer": exp_text,
                        "code": new_html,
                        "code_language": "html",
                        "proposed_change": {
                            "suggested_file_name": primary_attached.get("fileName"),
                            "explicit_target_file": primary_attached.get("filePath"),
                            "action_hint": "modify",
                            "replace_full": True,
                            "language": "html",
                            "active_file_path": primary_attached.get("filePath"),
                        },
                        "sources": [
                            {
                                "type": "attached_file",
                                "label": f"Sumber: File Terlampir ({primary_attached.get('relativePath') or primary_attached.get('fileName')}) + Local HTML5 Transformer",
                                "sdk_version": None,
                                "score": 0.95,
                            }
                        ],
                        "deprecated_warnings": [],
                        "version_info": {"installed_sdk_version": None, "compatible": True},
                        "analysis": {
                            "language": "html",
                            "language_confidence": 0.98,
                            "language_source": "attached_file",
                            "intent": "create_ui",
                            "intent_confidence": 0.9,
                            "topic": "ui",
                            "extracted_vars": analysis.extracted_vars,
                            "best_score": 0.95,
                        },
                    }
                )

        # Jika user mengirim gambar dan meminta membaca/menjelaskan isi gambar (bukan error mobile yang sudah ditangani di atas)
        if image_analyses and (
            not message.strip()
            or re.search(
                r"\b(analisis|analisa|baca|jelasin|jelaskan|lihat|cek|ss|screenshot|gambar|warna|tema|ui|isi\s+gambar|ada\s+apa|explain)\b",
                msg_l,
            )
        ):
            return _finalize_and_record(
                {
                    "status": "ok",
                    "needs_clarification": True,
                    "can_learn": False,
                    "answer": "",
                    "code": "",
                    "code_language": analysis.language if analysis.language != "unknown" else "plaintext",
                    "proposed_change": None,
                    "sources": [],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": analysis.language,
                        "language_confidence": analysis.language_confidence,
                        "language_source": analysis.language_source,
                        "intent": "image_analysis",
                        "intent_confidence": 0.95,
                        "topic": "ui",
                        "best_score": 0.95,
                    },
                }
            )

        # Sumber 1: Knowledge Base lokal (manual + self-learned)
        kb_matches = kb.search(
            query=effective_query or message,
            language=analysis.language,
            intent=analysis.intent,
            top_k=3,
        )
        top_kb = kb_matches[0] if kb_matches else None

        # Sumber 2: Indeks SDK & Dokumentasi lokal hasil Local Knowledge Sync
        sdk_symbols = doc_indexer.search_symbols(
            query=effective_query or message,
            language=analysis.language,
            top_k=4,
        )
        local_docs = doc_indexer.search_documents(
            query=effective_query or message,
            language=analysis.language,
            top_k=2,
        )
        top_sym = sdk_symbols[0] if sdk_symbols else None
        top_doc = local_docs[0] if local_docs else None

        # Cek skor relevansi terbaik dari kedua sumber
        kb_score = top_kb.score if (top_kb and top_kb.content_score >= 0.25) else 0.0
        sym_score = top_sym["score"] if top_sym else 0.0
        doc_score = top_doc["score"] if top_doc else 0.0
        best_overall = max(kb_score, sym_score, doc_score)

        # Cek versi SDK terinstall untuk bahasa terdeteksi
        stored_ver = version_tracker.get_stored_versions().get(analysis.language)
        detected_sdk_version = stored_ver["version"] if stored_ver else None

        # Kasus 1: Confidence terlalu rendah -> minta klarifikasi & tawarkan mode belajar (/learn)
        if best_overall < 0.34:
            index_stats = db.get_stats()
            hint_sync = ""
            if index_stats["symbols_count"] == 0:
                hint_sync = (
                    "\n\nTip: Indeks SDK lokal Anda masih kosong. Jalankan perintah "
                    "**Universal Assistant: Sync Knowledge** agar asisten dapat mencari "
                    "API dan dokumentasi langsung dari SDK di komputer Anda."
                )

            return _finalize_and_record(
                {
                    "status": "needs_clarification",
                    "needs_clarification": True,
                    "can_learn": True,
                    "answer": (
                        "Maaf, saya belum cukup yakin menemukan jawaban yang tepat dari "
                        "Knowledge Base lokal maupun indeks SDK lokal untuk pertanyaan tersebut.\n\n"
                        "Coba perjelas bahasa pemrograman atau nama API/topiknya, atau ajari saya "
                        "menggunakan fitur **Teach Me Something** (`/learn`) agar saya langsung "
                        f"ingat untuk sesi berikutnya.{hint_sync}"
                    ),
                    "code": "",
                    "code_language": analysis.language if analysis.language != "unknown" else "plaintext",
                    "proposed_change": None,
                    "sources": [],
                    "deprecated_warnings": [],
                    "version_info": {
                        "installed_sdk_version": detected_sdk_version,
                        "compatible": True,
                    },
                    "analysis": {
                        "language": analysis.language,
                        "language_confidence": analysis.language_confidence,
                        "language_source": analysis.language_source,
                        "intent": analysis.intent,
                        "intent_confidence": analysis.intent_confidence,
                        "topic": analysis.topic,
                        "best_score": round(best_overall, 4),
                    },
                }
            )

        # Kasus 2: Pilih sumber utama (simbol SDK menang bila user menanyakan simbol API spesifik!)
        use_sdk_primary = (
            top_sym is not None
            and (sym_score >= kb_score + 0.05 or (sym_score >= 0.60 and kb_score < 0.65))
        )
        use_doc_primary = (
            not use_sdk_primary
            and top_doc is not None
            and doc_score > kb_score + 0.12
            and doc_score >= 0.45
        )

        answer_parts: list[str] = []
        code_output = ""
        code_language = analysis.language if analysis.language != "unknown" else "plaintext"
        sources: list[dict[str, Any]] = []
        deprecated_warnings: list[dict[str, Any]] = []
        version_info: dict[str, Any] = {
            "installed_sdk_version": detected_sdk_version,
            "compatible": True,
        }

        if use_sdk_primary and top_sym is not None:
            sym_lang = top_sym["language"]
            code_language = sym_lang
            sdk_ver_label = f" {top_sym['sdk_version']}" if top_sym.get("sdk_version") else ""
            source_text = f"{top_sym['source_name']}{sdk_ver_label} - {top_sym['file_path']} (baris {top_sym['line_number']})"

            answer_parts.append(
                f"Ditemukan API lokal **`{top_sym['symbol_name']}`** ({top_sym['kind']}) "
                f"di **{top_sym['source_name']}{sdk_ver_label}**."
            )
            if top_sym.get("doc_comment"):
                answer_parts.append(f"\nDokumentasi SDK:\n{top_sym['doc_comment']}")

            if top_sym.get("deprecated"):
                replacement = top_sym.get("deprecated_replacement") or "Periksa CHANGELOG SDK untuk pengganti terbaru."
                deprecated_warnings.append(
                    {
                        "symbol": top_sym["symbol_name"],
                        "replacement": replacement,
                        "source": source_text,
                    }
                )
                answer_parts.append(
                    f"\n⚠️ **Peringatan Deprecated**: `{top_sym['symbol_name']}` ditandai deprecated. Saran: {replacement}"
                )

            code_output = top_sym.get("signature", "")
            # Jika ada contoh kode dari dokumen lokal yang relevan, tampilkan juga
            if top_doc and top_doc.get("code_examples"):
                code_output = top_doc["code_examples"][0].get("code", code_output)
                if top_doc["code_examples"][0].get("language"):
                    code_language = top_doc["code_examples"][0]["language"]

            sources.append(
                {
                    "type": "sdk_symbol",
                    "label": f"Sumber: {source_text}",
                    "sdk_version": top_sym.get("sdk_version") or detected_sdk_version,
                    "score": top_sym["score"],
                }
            )

        elif use_doc_primary and top_doc is not None:
            code_language = top_doc["language"] if top_doc["language"] != "general" else code_language
            sdk_ver_label = f" {top_doc['sdk_version']}" if top_doc.get("sdk_version") else ""
            source_text = f"{top_doc['source_name']}{sdk_ver_label} - {top_doc['file_path']}"

            answer_parts.append(f"Dari dokumentasi lokal **{top_doc['title']}**:\n\n{top_doc['excerpt']}")
            if top_doc.get("code_examples"):
                code_output = top_doc["code_examples"][0].get("code", "")
                if top_doc["code_examples"][0].get("language"):
                    code_language = top_doc["code_examples"][0]["language"]

            sources.append(
                {
                    "type": "local_doc",
                    "label": f"Sumber: {source_text}",
                    "sdk_version": top_doc.get("sdk_version") or detected_sdk_version,
                    "score": top_doc["score"],
                }
            )

        elif top_kb is not None:
            entry = top_kb.entry
            entry_lang = entry.get("language", analysis.language)
            code_language = entry_lang if entry_lang != "unknown" else "plaintext"
            answer_parts.append(entry.get("answer", ""))

            # Cek kesesuaian min_sdk_version terhadap SDK yang terinstall
            min_ver = entry.get("min_sdk_version", "")
            if min_ver:
                compat = version_tracker.check_version_compatibility(entry_lang, min_ver)
                version_info = {
                    "installed_sdk_version": compat["installed_version"],
                    "min_sdk_version": min_ver,
                    "compatible": compat["compatible"],
                }
                if not compat["compatible"]:
                    answer_parts.append(
                        f"\n⚠️ Catatan Versi: Contoh ini membutuhkan minimal {entry_lang} "
                        f"`{min_ver}`, sedangkan versi terdeteksi adalah `{compat['installed_version']}`."
                    )

            # Render template Jinja2 jika entry memiliki `code_template`
            tmpl_name = entry.get("code_template", "").strip()
            merged_vars = {**analysis.extracted_vars, **(extra_vars or {})}
            template_source_note = ""
            if tmpl_name:
                try:
                    rendered = templates.render(
                        tmpl_name, variables=merged_vars, language=entry_lang
                    )
                    code_output = rendered["code"]
                    template_source_note = f", template: {rendered['template_path']}"
                except TemplateNotFound:
                    code_output = entry.get("code_snippet", "")
            else:
                code_output = entry.get("code_snippet", "")

            kb_source = entry.get("source", "Knowledge Base Lokal")
            sources.append(
                {
                    "type": "knowledge_base",
                    "label": f"Sumber: {kb_source} (ID: {entry['id']}{template_source_note})",
                    "sdk_version": detected_sdk_version or min_ver or None,
                    "score": top_kb.score,
                }
            )

            # Lampirkan referensi simbol SDK lokal terkait bila ditemukan (dual-source fusion!)
            if top_sym and top_sym["score"] >= 0.25:
                sdk_ver_label = f" {top_sym['sdk_version']}" if top_sym.get("sdk_version") else ""
                rel_src = f"{top_sym['source_name']}{sdk_ver_label} - {top_sym['file_path']}"
                sources.append(
                    {
                        "type": "sdk_symbol",
                        "label": f"Referensi SDK Terkait: {top_sym['symbol_name']} ({rel_src})",
                        "sdk_version": top_sym.get("sdk_version"),
                        "score": top_sym["score"],
                    }
                )
                if top_sym.get("deprecated"):
                    deprecated_warnings.append(
                        {
                            "symbol": top_sym["symbol_name"],
                            "replacement": top_sym.get("deprecated_replacement") or "Lihat dokumentasi SDK terbaru.",
                            "source": rel_src,
                        }
                    )

        # Kumpulkan simbol deprecated tambahan dari hasil pencarian SDK bila relevan
        for sym in sdk_symbols[1:]:
            if sym.get("deprecated") and sym["score"] >= 0.45:
                deprecated_warnings.append(
                    {
                        "symbol": sym["symbol_name"],
                        "replacement": sym.get("deprecated_replacement") or "Cek CHANGELOG SDK.",
                        "source": f"{sym['source_name']} - {sym['file_path']}",
                    }
                )

        proposed_change = _build_proposed_change(
            message=message,
            code=code_output,
            code_language=code_language,
            extracted_vars=analysis.extracted_vars,
            context=effective_context,
            primary_attached=primary_attached,
        )

        return _finalize_and_record(
            {
                "status": "ok",
                "needs_clarification": False,
                "can_learn": False,
                "answer": "\n".join(part for part in answer_parts if part).strip(),
                "code": code_output,
                "code_language": code_language,
                "proposed_change": proposed_change,
                "sources": sources,
                "deprecated_warnings": deprecated_warnings,
                "version_info": version_info,
                "analysis": {
                    "language": analysis.language,
                    "language_confidence": analysis.language_confidence,
                    "language_source": analysis.language_source,
                    "intent": analysis.intent,
                    "intent_confidence": analysis.intent_confidence,
                    "topic": analysis.topic,
                    "extracted_vars": analysis.extracted_vars,
                    "best_score": round(best_overall, 4),
                },
            }
        )

    def _build_proposed_change(
        message: str,
        code: str,
        code_language: str,
        extracted_vars: dict[str, str],
        context: dict[str, Any],
        primary_attached: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Menyusun saran proposal file (buat baru / ubah file) untuk UI Accept/Reject di VS Code."""
        if not code or not code.strip():
            return None

        langs = kb.get_languages()
        lang_meta = langs.get(code_language, {})
        raw_ext = lang_meta.get("file_ext", ".txt")
        ext = raw_ext[0] if isinstance(raw_ext, list) and raw_ext else (raw_ext if isinstance(raw_ext, str) and raw_ext else ".txt")
        if not ext.startswith("."):
            ext = f".{ext}"

        msg_lower = (message or "").lower()
        explicit_target = extracted_vars.get("target_file", "").strip()
        if not explicit_target and primary_attached and primary_attached.get("filePath"):
            explicit_target = str(primary_attached["filePath"]).strip()

        # Tentukan apakah user secara eksplisit minta buat file baru atau edit file yang ada
        wants_create = bool(
            re.search(r"\b(buat file|bikin file|file baru|create file|new file|simpan ke)\b", msg_lower)
        )
        wants_modify = bool(
            primary_attached
            or re.search(r"\b(ubah|edit|perbaiki|ganti|update|tambahkan ke|tambah ke|modify|refactor)\b", msg_lower)
        )
        if wants_create:
            action_hint = "create"
        elif wants_modify:
            action_hint = "modify"
        else:
            action_hint = "auto"

        # Susun nama file default yang idiomatik berdasarkan bahasa dan nama class/fungsi
        if explicit_target:
            suggested_name = explicit_target
        else:
            base_ident = (
                extracted_vars.get("class_name")
                or extracted_vars.get("function_name")
                or ("MainActivity" if "FlutterActivity" in code else "")
                or ("CounterScreen" if "@Composable" in code else "")
                or f"generated_{code_language}"
            )
            if code_language in ("kotlin", "java", "swift"):
                # PascalCase untuk Kotlin/Java/Swift
                clean_base = re.sub(r"[^a-zA-Z0-9]", "", base_ident) or "GeneratedCode"
                suggested_name = f"{clean_base[0].upper()}{clean_base[1:]}{ext}"
            else:
                # snake_case untuk Dart, Python, Go, Rust, JS, dll.
                snake = re.sub(r"(?<!^)(?=[A-Z])", "_", base_ident).lower()
                snake = re.sub(r"[^a-z0-9_]+", "_", snake).strip("_") or "generated_code"
                suggested_name = f"{snake}{ext}"

        return {
            "suggested_file_name": suggested_name,
            "explicit_target_file": explicit_target or None,
            "action_hint": action_hint,
            "language": code_language,
            "active_file_path": context.get("filePath") or None,
        }

    # ------------------------------------------------------------------
    # Endpoints HTTP REST
    # ------------------------------------------------------------------

    @app.get("/health")
    def health() -> Any:
        stats = db.get_stats()
        threshold = float(request.args.get("threshold_mb", 200.0))
        brain_stats = brain.get_cache_stats(threshold_mb=threshold)
        return jsonify(
            {
                "status": "OK",
                "service": "Universal Local Coding Assistant",
                "offline_mode": True,
                "external_ai_calls": False,
                "uptime_seconds": round(time.time() - started_at, 2),
                "nlp": {
                    "model_trained": nlp.is_trained,
                    "trained_samples": nlp.trained_sample_count,
                },
                "knowledge_base": {
                    "languages_count": len(kb.get_languages()),
                    "entries_count": len(kb.get_all_entries()),
                    "templates_count": len(templates.list_templates()),
                },
                "local_index": stats,
                "brain": {
                    "brain_dir": brain_stats["brain_dir"],
                    "sessions_count": brain_stats["sessions_count"],
                    "media_files_count": brain_stats["media_files_count"],
                    "cache_mb": brain_stats["cache_mb"],
                    "exceeds_threshold": brain_stats["exceeds_threshold"],
                    "ocr_available": image_analyzer.is_ocr_available(),
                },
                "browser_agent": browser_agent.get_capabilities(),
            }
        )

    @app.post("/chat")
    def chat() -> Any:
        payload = request.get_json(silent=True) or {}
        message = str(payload.get("message", "")).strip()
        images = payload.get("images") or []
        if not message and not images:
            return (
                jsonify(
                    {
                        "status": "error",
                        "error": "Field 'message' atau 'images' wajib diisi.",
                        "solution": "Kirim pesan teks atau lampirkan minimal satu gambar screenshot.",
                    }
                ),
                400,
            )

        if not nlp.is_trained:
            nlp.train()
            if not nlp.is_trained:
                return (
                    jsonify(
                        {
                            "status": "error",
                            "error": "Model NLP belum terlatih karena knowledge_base.json kosong.",
                            "solution": "Pastikan knowledge_base.json memiliki minimal satu entry lalu restart backend.",
                        }
                    ),
                    503,
                )

        context = payload.get("context") or {}
        override_lang = payload.get("language") or payload.get("override_language")
        extra_vars = payload.get("template_vars") or {}
        session_id = str(payload.get("session_id") or payload.get("sessionId") or "default")
        cache_threshold = float(payload.get("cache_threshold_mb") or 200.0)
        engine_mode = str(payload.get("engine_mode") or "classic").strip().lower()
        online_docs_enabled = bool(payload.get("online_docs_enabled", False))
        ollama_model = str(payload.get("ollama_model") or "qwen2.5-coder:1.5b").strip()
        ollama_url = payload.get("ollama_url")
        browser_headless = bool(payload.get("browser_headless", True))
        external_llm_url = str(payload.get("external_llm_url") or "").strip()
        external_llm_model = str(payload.get("external_llm_model") or "").strip()
        external_llm_api_key = str(payload.get("external_llm_api_key") or "").strip()

        result = _build_chat_response(
            message=message,
            context=context,
            override_language=override_lang,
            extra_vars=extra_vars,
            session_id=session_id,
            images=images if isinstance(images, list) else [],
            cache_threshold_mb=cache_threshold,
            engine_mode=engine_mode,
            online_docs_enabled=online_docs_enabled,
            ollama_model=ollama_model,
            ollama_url=ollama_url,
            browser_headless=browser_headless,
            external_llm_url=external_llm_url,
            external_llm_model=external_llm_model,
            external_llm_api_key=external_llm_api_key,
        )
        return jsonify(result)

    @app.post("/browser/audit")
    def browser_audit_endpoint() -> Any:
        payload = request.get_json(silent=True) or {}
        url = str(payload.get("url") or "").strip()
        if not url:
            return jsonify({"status": "error", "error": "Field 'url' wajib diisi."}), 400
        if not re.match(r"^https?://", url, re.IGNORECASE):
            url = f"http://{url}"
        sid = brain.sanitize_session_id(str(payload.get("session_id") or "default"))
        report = browser_agent.run_audit(
            url=url,
            session_id=sid,
            username=str(payload.get("username") or "").strip(),
            password=str(payload.get("password") or "").strip(),
            headless=bool(payload.get("headless", True)),
        )
        return jsonify(
            {
                "status": "ok" if report.get("ok") else "error",
                "markdown": browser_agent.format_audit_markdown(report),
                **report,
            }
        ), (200 if report.get("ok") else 400)

    @app.get("/browser/recordings")
    def browser_recordings_endpoint() -> Any:
        limit = min(max(int(request.args.get("limit", 20)), 1), 50)
        return jsonify(
            {
                "status": "ok",
                "capabilities": browser_agent.get_capabilities(),
                "recordings": browser_agent.list_recordings(limit=limit),
            }
        )

    @app.post("/agent/run")
    def agent_run_endpoint() -> Any:
        payload = request.get_json(silent=True) or {}
        goal = str(payload.get("goal") or payload.get("message") or "Audit proyek workspace").strip()
        ws = str(payload.get("workspacePath") or payload.get("workspace_path") or executor.default_workspace).strip()
        report = coding_agent.run(
            goal=goal,
            workspace_path=ws,
            explicit_cli=str(payload.get("cli_command") or "").strip(),
            wants_cli=bool(payload.get("run_cli", True)),
            search_term=str(payload.get("search_term") or "").strip(),
        )
        return jsonify(
            {
                "status": "ok" if report.get("ok") else "error",
                "markdown": coding_agent.format_report_markdown(report),
                **report,
            }
        ), (200 if report.get("ok") else 400)

    @app.get("/providers/local")
    def local_providers_endpoint() -> Any:
        ollama_url = str(request.args.get("ollama_url") or "http://127.0.0.1:11434")
        custom_url = str(request.args.get("custom_url") or "")
        providers = probe_local_llm_providers(ollama_url=ollama_url, custom_base_url=custom_url)
        return jsonify({"status": "ok", "providers": providers})

    @app.get("/system/specs")
    def system_specs_endpoint() -> Any:
        ollama_url = request.args.get("ollama_url")
        report = sys_profiler.get_full_report(ollama_url=ollama_url)
        return jsonify({"status": "ok", **report})

    @app.get("/brain/stats")
    def brain_stats_endpoint() -> Any:
        threshold = float(request.args.get("threshold_mb", 200.0))
        stats = brain.get_cache_stats(threshold_mb=threshold)
        return jsonify(
            {
                "status": "ok",
                "ocr_available": image_analyzer.is_ocr_available(),
                **stats,
            }
        )

    @app.get("/brain/sessions")
    def brain_list_sessions() -> Any:
        return jsonify({"status": "ok", "sessions": brain.list_sessions()})

    @app.get("/brain/sessions/<session_id>")
    def brain_get_session(session_id: str) -> Any:
        return jsonify({"status": "ok", "session": brain.load_session(session_id)})

    @app.delete("/brain/sessions/<session_id>")
    def brain_delete_session(session_id: str) -> Any:
        deleted = brain.delete_session(session_id)
        return jsonify({"status": "ok" if deleted else "not_found", "deleted": deleted})

    @app.post("/brain/clear")
    def brain_clear_cache() -> Any:
        payload = request.get_json(silent=True) or {}
        scope = str(payload.get("scope", "all_cache")).strip().lower()
        keep_session = payload.get("keep_session_id")
        if scope not in ("media", "sessions", "logs", "all_cache"):
            return jsonify({"status": "error", "error": "Scope tidak valid (gunakan media, sessions, logs, atau all_cache)."}), 400
        res = brain.clear_cache(scope=scope, keep_session_id=keep_session)
        return jsonify(res)

    @app.post("/brain/record-accept")
    def brain_record_accept() -> Any:
        payload = request.get_json(silent=True) or {}
        session_id = str(payload.get("session_id") or "default")
        file_path = str(payload.get("file_path") or "").strip()
        mode = str(payload.get("mode") or "modify")
        if not file_path:
            return jsonify({"status": "error", "error": "file_path wajib diisi."}), 400
        updated = brain.record_accepted_file(session_id, file_path, mode)
        return jsonify({"status": "ok", "accepted_count": len(updated.get("accepted_files", []))})

    @app.get("/os/info")
    def os_info_endpoint() -> Any:
        sid = request.args.get("session_id", "default")
        mem = brain.get_session_memory_summary(sid)
        return jsonify({"status": "ok", "current_dir": mem.get("current_dir"), **os_nav.get_os_info()})

    @app.post("/os/browse")
    def os_browse_endpoint() -> Any:
        payload = request.get_json(silent=True) or {}
        raw_path = str(payload.get("path") or "").strip()
        sid = str(payload.get("session_id") or "default")
        ws_path = payload.get("workspacePath") or payload.get("workspace_path")
        set_cwd = bool(payload.get("set_cwd", True))
        index_project = bool(payload.get("index_project", False))

        mem = brain.get_session_memory_summary(sid)
        resolved = os_nav.resolve_path(raw_path, current_dir=mem.get("current_dir"), workspace_path=ws_path)
        if not resolved:
            return jsonify({"status": "error", "error": f"Folder '{raw_path}' tidak ditemukan di OS Anda."}), 404

        info = os_nav.inspect_directory(resolved)
        if not info.get("ok"):
            return jsonify({"status": "error", **info}), 400

        if set_cwd:
            brain.set_current_dir(sid, str(resolved), project_info=info.get("current_project"))

        indexed_summary = None
        if index_project or info.get("is_project"):
            scan_res = sdk_scanner.scan_workspace(resolved, max_files=60)
            doc_indexer.index_directory(
                resolved,
                language=(info.get("current_project") or {}).get("language", "general"),
                source_name=f"RefProject:{resolved.name}",
            )
            doc_indexer.rebuild_search_index()
            indexed_summary = scan_res

        os_meta = os_nav.get_os_info()
        return jsonify(
            {
                "status": "ok",
                "os": os_meta,
                "directory": info,
                "indexed": indexed_summary,
                "markdown": os_nav.format_directory_markdown(info, os_meta),
            }
        )

    @app.post("/os/read")
    def os_read_endpoint() -> Any:
        payload = request.get_json(silent=True) or {}
        raw_path = str(payload.get("path") or "").strip()
        sid = str(payload.get("session_id") or "default")
        ws_path = payload.get("workspacePath") or payload.get("workspace_path")
        mem = brain.get_session_memory_summary(sid)
        resolved = os_nav.resolve_path(raw_path, current_dir=mem.get("current_dir"), workspace_path=ws_path)
        if not resolved:
            return jsonify({"status": "error", "error": f"File '{raw_path}' tidak ditemukan."}), 404
        res = os_nav.read_file_safe(resolved)
        return jsonify({"status": "ok" if res.get("ok") else "error", **res}), (200 if res.get("ok") else 400)

    @app.post("/execute")
    def execute() -> Any:
        payload = request.get_json(silent=True) or {}
        action = str(payload.get("action", "command")).strip().lower()
        workspace_path = payload.get("workspacePath") or payload.get("workspace_path")
        confirmed = bool(payload.get("confirmed", False))
        timeout = payload.get("timeout")

        try:
            if action == "run_file":
                file_path = str(payload.get("filePath") or payload.get("file_path") or "").strip()
                language = str(payload.get("language") or "").strip()
                if not file_path:
                    return jsonify({"status": "error", "error": "filePath wajib diisi untuk action run_file."}), 400
                if not language:
                    detected = nlp.language_detector.detect_from_context({"filePath": file_path})
                    language = detected or ""
                command = executor.build_run_file_command(
                    file_path=file_path,
                    language=language,
                    workspace_path=workspace_path or str(Path(file_path).resolve().parent),
                )
            elif action == "create_project":
                language = str(payload.get("language") or "").strip()
                project_name = str(payload.get("projectName") or payload.get("project_name") or "").strip()
                command = executor.build_create_project_command(language, project_name)
            else:
                command = str(payload.get("command", "")).strip()
                if not command:
                    return (
                        jsonify(
                            {
                                "status": "error",
                                "error": "Field 'command' wajib diisi.",
                                "whitelist": executor.get_whitelist_summary(),
                            }
                        ),
                        400,
                    )
        except (ValueError, FileNotFoundError) as exc:
            return jsonify({"status": "error", "allowed": False, "success": False, "error": str(exc)}), 400

        exec_res = executor.execute(
            command=command,
            workspace_path=workspace_path,
            timeout=timeout,
            confirmed=confirmed,
        )
        http_status = 200 if exec_res.allowed else 403
        return jsonify({"status": "ok" if exec_res.success else "blocked" if not exec_res.allowed else "error", **exec_res.to_dict()}), http_status

    @app.post("/learn")
    def learn() -> Any:
        payload = request.get_json(silent=True) or {}
        question = str(payload.get("question", "")).strip()
        answer = str(payload.get("answer", "")).strip()
        language = str(payload.get("language", "general")).strip().lower()
        intent = str(payload.get("intent", "general_qa")).strip().lower()
        code_snippet = str(payload.get("code_snippet") or payload.get("code") or "")
        code_template = str(payload.get("code_template") or "")
        keywords = payload.get("keywords") or []
        tags = payload.get("tags") or ["self_learned"]
        question_examples = payload.get("question_examples") or []

        if not question or not answer:
            return (
                jsonify(
                    {
                        "status": "error",
                        "error": "Field 'question' dan 'answer' wajib diisi.",
                        "solution": "Berikan pertanyaan contoh dan jawaban agar bot bisa mempelajarinya.",
                    }
                ),
                400,
            )

        if isinstance(keywords, str):
            keywords = [k.strip() for k in keywords.split(",") if k.strip()]

        norm_lang = nlp.language_detector.normalize_language(language) or language or "general"
        entry = kb.add_entry(
            question=question,
            answer=answer,
            language=norm_lang,
            intent=intent,
            keywords=keywords,
            code_snippet=code_snippet,
            code_template=code_template,
            tags=tags if isinstance(tags, list) else ["self_learned"],
            question_examples=question_examples if isinstance(question_examples, list) else [],
        )
        train_info = nlp.train()

        return jsonify(
            {
                "status": "ok",
                "message": f"Pengetahuan baru berhasil disimpan (ID: {entry['id']}) dan model NLP telah di-retrain.",
                "entry": entry,
                "retrain": train_info,
            }
        ), 201

    @app.get("/languages")
    def list_languages() -> Any:
        langs = kb.get_languages()
        all_templates = templates.list_templates()
        tmpl_counts: dict[str, int] = {}
        for t in all_templates:
            tmpl_counts[t["language"]] = tmpl_counts.get(t["language"], 0) + 1

        entry_counts: dict[str, int] = {}
        for e in kb.get_all_entries():
            lkey = e.get("language", "general")
            entry_counts[lkey] = entry_counts.get(lkey, 0) + 1

        items = [
            {
                "id": key,
                "display_name": meta.get("display_name", key.capitalize()),
                "file_ext": meta.get("file_ext", ""),
                "run_cmd": meta.get("run_cmd", ""),
                "project_cmd": meta.get("project_cmd", ""),
                "entries_count": entry_counts.get(key, 0),
                "templates_count": tmpl_counts.get(key, 0),
            }
            for key, meta in langs.items()
        ]
        return jsonify({"status": "ok", "languages": items, "total": len(items)})

    @app.get("/templates")
    def list_templates_endpoint() -> Any:
        language = request.args.get("language")
        items = templates.list_templates(language=language)
        return jsonify({"status": "ok", "templates": items, "total": len(items)})

    @app.post("/generate")
    def generate_snippet() -> Any:
        payload = request.get_json(silent=True) or {}
        tmpl_name = str(payload.get("template", "")).strip()
        language = payload.get("language")
        variables = payload.get("variables") or {}
        if not tmpl_name:
            return jsonify({"status": "error", "error": "Field 'template' wajib diisi."}), 400
        try:
            rendered = templates.render(tmpl_name, variables=variables, language=language)
            return jsonify({"status": "ok", **rendered})
        except TemplateNotFound as exc:
            return (
                jsonify(
                    {
                        "status": "error",
                        "error": str(exc),
                        "solution": "Periksa daftar template tersedia melalui GET /templates.",
                    }
                ),
                404,
            )

    @app.post("/sync")
    def sync_knowledge() -> Any:
        payload = request.get_json(silent=True) or {}
        force = bool(payload.get("force", False))
        workspace_path = payload.get("workspacePath") or payload.get("workspace_path")
        custom_sdk_paths = payload.get("custom_sdk_paths") or {}
        version_overrides = payload.get("version_overrides") or {}
        target_languages = payload.get("languages")
        include_packages = bool(payload.get("include_packages", True))

        # Muat ulang knowledge_base.json & templates juga agar editan manual langsung aktif
        kb.load()
        nlp.train()
        templates.discover()

        report = version_tracker.sync(
            force=force,
            workspace_path=workspace_path,
            custom_sdk_paths=custom_sdk_paths,
            version_overrides=version_overrides,
            target_languages=target_languages,
            include_packages=include_packages,
        )
        return jsonify(report)

    @app.get("/versions")
    def get_versions() -> Any:
        report = version_tracker.get_versions_report()
        return jsonify({"status": "ok", **report})

    @app.get("/whatsnew")
    def whats_new() -> Any:
        language = request.args.get("language")
        limit = min(max(int(request.args.get("limit", 30)), 1), 100)
        report = version_tracker.get_whats_new(language=language, limit=limit)
        return jsonify({"status": "ok", **report})

    @app.errorhandler(404)
    def not_found(_err: Any) -> Any:
        return (
            jsonify(
                {
                    "status": "error",
                    "error": "Endpoint tidak ditemukan.",
                    "available_endpoints": [
                        "GET /health",
                        "POST /chat",
                        "POST /execute",
                        "POST /learn",
                        "GET /languages",
                        "GET /templates",
                        "POST /generate",
                        "POST /sync",
                        "GET /versions",
                        "GET /whatsnew",
                    ],
                }
            ),
            404,
        )

    @app.errorhandler(500)
    def internal_error(err: Any) -> Any:
        return (
            jsonify(
                {
                    "status": "error",
                    "error": f"Terjadi kesalahan internal server: {err}",
                    "solution": "Periksa Output Channel 'Universal Assistant' untuk detail log.",
                }
            ),
            500,
        )

    return app


if __name__ == "__main__":
    host = os.environ.get("ULA_HOST", "127.0.0.1")
    port = int(os.environ.get("ULA_PORT", "5000"))
    flask_app = create_app()
    print(f"[Universal Local Coding Assistant] Backend berjalan lokal di http://{host}:{port}", flush=True)
    flask_app.run(host=host, port=port, debug=False, threaded=True)
