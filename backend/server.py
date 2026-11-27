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
import base64
import hmac
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request
from flask_cors import CORS
from jinja2 import TemplateNotFound

from accuracy import ConfidenceCalibrator, EvidenceGrounder, HybridRetriever
from accuracy.context_resolver import ConversationContextResolver
from brain import BrainProviderRegistry, FromScratchProvider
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
from eval import EvaluationRunner, RegressionGate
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
from learning import (
    ActiveLearner,
    CandidateExtractor,
    FeedbackManager,
    InteractionLogDB,
    LearningScheduler,
    PromotionGate,
    SelfLearner,
)
from learning.remote_sync import RemoteKnowledgeSyncer
from local_llm_client import LocalOllamaClient, is_casual_conversation, pick_fast_cpu_helper_model
from local_pc_indexer import LocalPCIndexer
from local_utilities import try_answer_local_utility
from nlp_engine import NLPEngine
from online_docs import OnlineDocsFetcher
from os_navigator import OSNavigator
from package_scanner import PackageScanner
from remote_llm_client import OpenAICompatibleLLMClient, probe_local_llm_providers
from sdk_scanner import SDKScanner
from snippet_editor import (
    is_edit_selection_request,
    try_edit_file_content,
    try_edit_selected_snippets,
)
from system_profiler import SystemProfiler
from task_executor import TaskExecutor
from template_engine import TemplateEngine
from verification import CodeVerifier, FactVerifier
from version_tracker import VersionTracker


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
_IMAGE_MIME_BY_EXT: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}
_LOCAL_MENTION_RE = re.compile(
    r"(?:^|(?<=\s))@([~a-zA-Z0-9_./\\-]+\.[a-zA-Z0-9]{1,8})(?=$|[\s,?!:;)\]\"'])"
)
_LOCAL_IMAGE_OR_FILE_QUESTION_RE = re.compile(
    r"\b(ini\s+(?:gambar|foto|file|berkas)(?:\s+apa)?|"
    r"(?:gambar|foto|file|berkas)\s+ini(?:\s+apa)?|"
    r"(?:gambar|foto)\s+apa(?:\s+ini)?|"
    r"isi\s+(?:gambar|foto|file)\s+ini|"
    r"file\s+apa\s+ini)\b",
    re.IGNORECASE,
)
_SKIP_MENTION_DIRS = frozenset(
    {
        ".git", "node_modules", ".venv", "venv", "__pycache__",
        ".dart_tool", "build", "dist", "out", "target", ".gradle", ".idea", ".vscode",
    }
)


def create_app(
    kb_path: str | Path | None = None,
    db_path: str | Path | None = None,
    templates_dir: str | Path | None = None,
    api_token: str | None = None,
) -> Flask:
    """Factory aplikasi Flask agar mudah dijalankan maupun diuji otomatis."""
    app = Flask(__name__)
    started_at = time.time()
    effective_token = (
        api_token if api_token is not None else os.environ.get("ULA_API_TOKEN", "")
    ).strip()

    # CORS dibatasi hanya untuk origin VS Code webview dan localhost (Bagian 3.6)
    CORS(
        app,
        resources={
            r"/*": {
                "origins": [
                    "vscode-webview://*",
                    "http://127.0.0.1:*",
                    "http://localhost:*",
                ],
                "allow_headers": ["Content-Type", "X-ULA-Token"],
            }
        },
        supports_credentials=False,
    )

    if effective_token:

        @app.before_request
        def _verify_local_api_token() -> Any:
            if request.method == "OPTIONS" or request.path == "/health":
                return None
            provided = (request.headers.get("X-ULA-Token") or "").strip()
            if not provided or not hmac.compare_digest(provided, effective_token):
                return (
                    jsonify(
                        {
                            "status": "error",
                            "error": "Unauthorized: header X-ULA-Token tidak valid atau tidak disertakan.",
                            "solution": "Mulai ulang backend melalui VS Code Extension atau kirim header X-ULA-Token yang sesuai dengan ULA_API_TOKEN.",
                        }
                    ),
                    401,
                )
            return None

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
    pc_indexer = LocalPCIndexer(effective_data_dir / "local_pc_index.db")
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

    # Accuracy Engine + Verification Layer + True Self-Learning Loop + BrainProvider Registry
    hybrid_retriever = HybridRetriever(kb, db)
    context_resolver = ConversationContextResolver()
    evidence_grounder = EvidenceGrounder(templates)
    remote_syncer = RemoteKnowledgeSyncer(BASE_DIR.parent, kb)
    calibrator = ConfidenceCalibrator(state_path=effective_data_dir / "calibration.json")
    code_verifier = CodeVerifier(timeout_seconds=8)
    fact_verifier = FactVerifier(db)
    from_scratch_provider = FromScratchProvider(
        grounder=evidence_grounder,
        calibrator=calibrator,
        code_verifier=code_verifier,
        fact_verifier=fact_verifier,
    )
    brain_registry = BrainProviderRegistry(
        from_scratch_provider=from_scratch_provider,
        config_path=effective_data_dir / "brain_mode.json",
    )
    golden_set_path = BASE_DIR / "eval" / "golden_set.json"
    eval_runner = EvaluationRunner(
        retriever=hybrid_retriever,
        grounder=evidence_grounder,
        calibrator=calibrator,
        code_verifier=code_verifier,
        golden_set_path=golden_set_path,
    )
    regression_gate = RegressionGate(
        kb=kb,
        db=db,
        templates=templates,
        calibrator=calibrator,
        code_verifier=code_verifier,
        golden_set_path=golden_set_path,
    )
    learning_db = InteractionLogDB(effective_data_dir / "learning.db")
    candidate_extractor = CandidateExtractor()
    promotion_gate = PromotionGate(
        kb=kb,
        code_verifier=code_verifier,
        fact_verifier=fact_verifier,
        regression_gate=regression_gate,
    )
    self_learner = SelfLearner(
        kb=kb,
        nlp=nlp,
        retriever=hybrid_retriever,
        log_db=learning_db,
        promotion_gate=promotion_gate,
    )
    feedback_manager = FeedbackManager(
        log_db=learning_db,
        extractor=candidate_extractor,
        code_verifier=code_verifier,
        learner=self_learner,
    )
    active_learner = ActiveLearner(learning_db)
    learning_scheduler = LearningScheduler(
        kb=kb,
        log_db=learning_db,
        learner=self_learner,
        eval_runner=eval_runner,
        active_learner=active_learner,
    )

    # Simpan referensi komponen pada app.extensions agar dapat diakses saat testing
    app.extensions["ula"] = {
        "kb": kb,
        "nlp": nlp,
        "templates": templates,
        "db": db,
        "brain": brain,
        "image_analyzer": image_analyzer,
        "os_nav": os_nav,
        "pc_indexer": pc_indexer,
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
        "hybrid_retriever": hybrid_retriever,
        "context_resolver": context_resolver,
        "remote_syncer": remote_syncer,
        "evidence_grounder": evidence_grounder,
        "calibrator": calibrator,
        "code_verifier": code_verifier,
        "fact_verifier": fact_verifier,
        "from_scratch_provider": from_scratch_provider,
        "brain_registry": brain_registry,
        "eval_runner": eval_runner,
        "regression_gate": regression_gate,
        "learning_db": learning_db,
        "candidate_extractor": candidate_extractor,
        "promotion_gate": promotion_gate,
        "self_learner": self_learner,
        "feedback_manager": feedback_manager,
        "active_learner": active_learner,
        "learning_scheduler": learning_scheduler,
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
            if engine_mode in ("auto", "classic", "hybrid_llm", "external_llm", "compare")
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
                saved_p = Path(saved["file_path"])
                saved_sz = int(saved_p.stat().st_size) if saved_p.exists() else 0
                fast_vis_cache = pc_indexer.get_image_vision_cache(
                    file_name=fname,
                    size_bytes=saved_sz,
                    file_path=saved["file_path"],
                )
                if fast_vis_cache and int(fast_vis_cache.get("image_width") or 0) > 0:
                    # Lewati RapidOCR 3 detik karena gambar identik sudah ada di Local PC Vision Cache (< 5 ms!)
                    analyzed = {
                        "ok": True,
                        "file_name": fname,
                        "original_file_name": fname,
                        "stored_name": saved["stored_name"],
                        "file_path": saved["file_path"],
                        "local_path": fast_vis_cache.get("path") or saved["file_path"],
                        "format": Path(fname).suffix.lstrip(".").upper() or "IMAGE",
                        "width": int(fast_vis_cache["image_width"]),
                        "height": int(fast_vis_cache["image_height"]),
                        "file_size_kb": round(saved_sz / 1024, 1),
                        "orientation": "Portrait" if int(fast_vis_cache["image_height"]) > int(fast_vis_cache["image_width"]) else "Landscape",
                        "theme": "Cached",
                        "dominant_colors": [],
                        "visual_hints": [],
                        "ocr_available": True,
                        "ocr_engine": "Local PC Vision Cache",
                        "ocr_lines": [],
                        "ocr_text": str(fast_vis_cache.get("ocr_text") or ""),
                        "vision_description": str(fast_vis_cache.get("vision_caption") or ""),
                        "vision_model": str(fast_vis_cache.get("vision_model") or "vision_cache"),
                        "interpretation": {
                            "category": "Gambar Terindeks Lokal",
                            "summary": str(fast_vis_cache.get("vision_caption") or ""),
                            "detected_files": [],
                            "ui_actions": [],
                            "error_lines": [],
                        },
                    }
                else:
                    analyzed = image_analyzer.analyze(saved["file_path"])
                    analyzed["original_file_name"] = fname
                    analyzed["file_name"] = fname
                    analyzed["stored_name"] = saved["stored_name"]
                    analyzed["file_path"] = saved["file_path"]
                image_analyses.append(analyzed)
                if analyzed.get("ocr_text"):
                    ocr_chunks.append(analyzed["ocr_text"])
            except Exception as exc:
                image_analyses.append({"ok": False, "file_name": fname, "original_file_name": fname, "error": str(exc)})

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

        # 2a-bis. Cek apakah user menanyakan hasil belajar / riwayat belajar AI sendiri ("apa yang telah dipelajari hari ini?", "sudah belajar apa saja?")
        is_learning_status_query = bool(
            not saved_images
            and re.search(
                r"\b(apa\s+yang\s+(?:telah|sudah)\s+di\s*pelajari|"
                r"(?:sudah|telah)\s+belajar\s+apa(?:\s+saja|\s+aja)?|"
                r"(?:hasil|riwayat|laporan|progress|progres)\s+belajar|"
                r"(?:materi|ilmu|pengetahuan)\s+(?:baru|apa\s+saja)|"
                r"bahasa\s+(?:pemrograman\s+)?apa\s+saja\s+yang\s+(?:kamu\s+)?(?:kuasai|tahu|pelajari|dipelajari)|"
                r"what\s+did\s+you\s+learn|learning\s+(?:history|report|status))\b",
                msg_l,
            )
        )
        if is_learning_status_query:
            import json as _json

            hist_path = BASE_DIR / "eval" / "learning_history.json"
            ci_runs: list[dict[str, Any]] = []
            if hist_path.exists():
                try:
                    raw_hist = _json.loads(hist_path.read_text(encoding="utf-8"))
                    if isinstance(raw_hist, list):
                        ci_runs = [r for r in raw_hist if isinstance(r, dict)]
                except Exception:
                    ci_runs = []

            all_entries = kb.get_all_entries()
            langs_map = kb.get_languages()
            auto_entries = [e for e in all_entries if str(e.get("id", "")).startswith(("oss_", "official_"))]
            today_str = datetime.now().strftime("%Y-%m-%d")
            today_runs = [r for r in ci_runs if str(r.get("run_at", "")).startswith(today_str)]
            target_runs = today_runs or ci_runs[-2:]

            lines_md = [
                "**Laporan Pengetahuan & Hasil Belajar Mandiri Lokal:**",
                f"- **Total Pengetahuan Terverifikasi di KB**: `{len(all_entries)}` entri (`{len(auto_entries)}` hasil belajar otomatis GitHub Actions) lintas **`{len(langs_map)}` bahasa** (`{', '.join(sorted(langs_map.keys()))}`)",
                f"- **Total Siklus GitHub Actions Tercatat**: `{len(ci_runs)}` siklus (`{len(today_runs)}` siklus pada `{today_str}`)",
            ]

            if target_runs:
                total_promoted_shown = sum(int(r.get("promoted_count", 0)) for r in target_runs)
                lines_md.append(
                    f"\n**Materi Baru yang Dipelajari ({'Hari Ini ' + today_str if today_runs else 'Siklus Terbaru'} — `{total_promoted_shown}` entri lulus verifikasi):**"
                )
                shown_items = 0
                for run_item in reversed(target_runs):
                    run_ts = str(run_item.get("run_at", ""))[:19].replace("T", " ")
                    srcs = run_item.get("sources") or []
                    pids = run_item.get("promoted_ids") or []
                    lines_md.append(f"- **Siklus `{run_ts} UTC`** (+`{run_item.get('promoted_count', len(pids))}` entri):")
                    for src_txt in srcs[:15]:
                        lines_md.append(f"  - {src_txt}")
                        shown_items += 1
                    if not srcs and pids:
                        for pid in pids[:15]:
                            lines_md.append(f"  - `{pid}`")
                            shown_items += 1
                    if shown_items >= 25:
                        break
            else:
                lines_md.append(
                    "\nBelum ada riwayat siklus otomatis di `eval/learning_history.json`. "
                    "Jalankan `git pull` atau klik **Universal Assistant: Pull Latest Knowledge from GitHub** untuk menarik hasil belajar terbaru."
                )

            local_rep = learning_scheduler.generate_learning_report(days=7)
            local_ev_cnt = int((local_rep.get("summary") or {}).get("total_events", 0))
            pending_cnt = len(learning_db.list_candidates(status="pending", limit=200))
            lines_md.append(
                f"\n- **Self-Learning Lokal (7 hari terakhir)**: `{local_ev_cnt}` aktivitas tercatat · `{pending_cnt}` kandidat menunggu konfirmasi."
            )

            learn_ans = "\n".join(lines_md)
            updated_sess = brain.record_turn(
                session_id=sid,
                user_message=safe_message_for_memory,
                assistant_answer=learn_ans,
                language="general",
                intent="learning_status",
                topic="self_learning",
                attached_files=[],
                saved_images=[],
                code_snippet="",
            )
            c_stats = brain.get_cache_stats(threshold_mb=cache_threshold_mb)
            total_latency_ms = int((time.monotonic() - req_started) * 1000)
            return {
                "status": "ok",
                "needs_clarification": False,
                "abstained": False,
                "can_learn": False,
                "verified_status": "verified",
                "confidence": 1.0,
                "answer": learn_ans,
                "code": "",
                "code_language": "plaintext",
                "proposed_change": None,
                "image_analyses": [],
                "web_references": [],
                "flags": {
                    "engine_mode": norm_mode,
                    "engine_used": "classic_local",
                    "brain_mode": brain_registry.mode,
                    "online_docs_enabled": bool(online_docs_enabled),
                    "online_docs_used": False,
                    "error_analyzer_hit": False,
                    "ollama_model": ollama_model,
                    "classic_latency_ms": total_latency_ms,
                    "latency_ms": total_latency_ms,
                },
                "brain_mode": brain_registry.mode,
                "sources": [
                    {
                        "type": "learning_history",
                        "label": f"Sumber: Local Knowledge Base & Learning History ({len(all_entries)} entri, {len(ci_runs)} siklus CI)",
                        "sdk_version": None,
                        "score": 1.0,
                    }
                ],
                "deprecated_warnings": [],
                "version_info": {"installed_sdk_version": None, "compatible": True},
                "brain_context": {
                    "session_id": sid,
                    "turns_count": len(updated_sess.get("messages", [])),
                    "last_language": updated_sess.get("last_language"),
                    "current_dir": updated_sess.get("current_dir"),
                    "recent_files": [f["fileName"] for f in updated_sess.get("recent_files", [])[:4]],
                    "cache_mb": c_stats["cache_mb"],
                    "exceeds_threshold": c_stats["exceeds_threshold"],
                    "threshold_mb": c_stats["threshold_mb"],
                },
                "analysis": {
                    "language": "general",
                    "language_confidence": 1.0,
                    "language_source": "learning_history",
                    "intent": "learning_status",
                    "intent_confidence": 1.0,
                    "topic": "self_learning",
                    "extracted_vars": {},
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
                        hybrid_retriever.rebuild()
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
                    if resolved.suffix.lower() in _IMAGE_EXTENSIONS:
                        brain.set_current_dir(sid, str(resolved.parent))
                        analyzed_os_img = image_analyzer.analyze(resolved)
                        analyzed_os_img["local_path"] = str(resolved)
                        return {
                            "answer": image_analyzer.format_analysis_markdown(analyzed_os_img),
                            "code": "",
                            "code_language": "plaintext",
                            "source_label": f"Sumber: Local Image Analyzer ({resolved})",
                            "current_dir": str(resolved.parent),
                            "intent": "image_analysis",
                            "image_analyses": [analyzed_os_img],
                        }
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
        # 2c. Cek Indeks Data Lokal Laptop/PC (SQLite FTS5 — < 15 ms, 100% offline, 0% LLM wait!)
        if (
            os_nav_hit is None
            and not saved_images
            and not browser_task_pre
            and not recordings_query_pre
            and not agent_task_pre
            and not is_create_local_pre
        ):
            ws_for_pc = context.get("workspacePath") or context.get("workspace_path")
            pc_hit = pc_indexer.answer_pc_query(message, extra_workspace=ws_for_pc)
            if pc_hit is not None:
                os_nav_hit = {
                    "answer": pc_hit["answer"],
                    "code": "",
                    "code_language": "plaintext",
                    "source_label": pc_hit["source_label"],
                    "current_dir": session_mem.get("current_dir") or ws_for_pc or str(os_nav.home_dir),
                    "intent": "local_pc_index",
                }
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
                "image_analyses": os_nav_hit.get("image_analyses", []),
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
        raw_attached_files = list(context.get("attachedFiles") or [])
        attached_files: list[dict[str, Any]] = []
        ws_root_str = str(context.get("workspacePath") or context.get("workspace_path") or "").strip()
        active_fp_ctx = str(context.get("filePath") or "").strip()
        active_parent_dir = str(Path(active_fp_ctx).parent) if active_fp_ctx else ""
        cur_dir_ctx = str(session_mem.get("current_dir") or ws_root_str or active_parent_dir or "").strip()

        def _attach_local_image_path(img_path: Path) -> None:
            resolved_str = str(img_path.resolve())
            if any(str(a.get("local_path") or a.get("file_path") or "") == resolved_str for a in image_analyses):
                return
            try:
                if img_path.stat().st_size <= 8 * 1024 * 1024:
                    mime = _IMAGE_MIME_BY_EXT.get(img_path.suffix.lower(), "image/jpeg")
                    raw_b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
                    raw_images_b64.append(f"data:{mime};base64,{raw_b64}")
            except OSError:
                pass
            analyzed_local = image_analyzer.analyze(img_path)
            analyzed_local["local_path"] = resolved_str
            analyzed_local["file_path"] = resolved_str
            image_analyses.append(analyzed_local)
            if analyzed_local.get("ocr_text"):
                ocr_chunks.append(analyzed_local["ocr_text"])

        def _resolve_local_mention_path(raw_tok: str) -> Path | None:
            cand = raw_tok.strip().strip("\"'`")
            if not cand:
                return None
            # 1. Path langsung / relatif via OSNavigator
            hit = os_nav.resolve_path(
                cand,
                current_dir=cur_dir_ctx or None,
                workspace_path=ws_root_str or None,
            )
            if hit and hit.exists() and hit.is_file():
                return hit
            # 2. Langsung di folder file aktif atau root workspace
            search_bases: list[Path] = []
            for base_s in (active_parent_dir, ws_root_str, cur_dir_ctx):
                if base_s:
                    bp = Path(base_s)
                    if bp.exists() and bp.is_dir() and bp not in search_bases:
                        search_bases.append(bp)
            for bp in search_bases:
                direct = (bp / cand).expanduser()
                if direct.exists() and direct.is_file():
                    return direct.resolve()
            # 3. Pencarian dangkal (kedalaman <= 4) di workspace / folder aktif (case-insensitive)
            cand_norm = cand.replace("\\", "/").lower()
            cand_base = Path(cand).name.lower()
            for bp in search_bases[:2]:
                scanned = 0
                base_depth = len(bp.parts)
                for root_s, dirs, files in os.walk(bp):
                    cur_p = Path(root_s)
                    if len(cur_p.parts) - base_depth >= 4:
                        dirs[:] = []
                    else:
                        dirs[:] = sorted(d for d in dirs if d not in _SKIP_MENTION_DIRS and not d.startswith("."))
                    for fn in files:
                        scanned += 1
                        if scanned > 1500:
                            break
                        fp = cur_p / fn
                        rel_low = fp.relative_to(bp).as_posix().lower()
                        if fn.lower() == cand_base or rel_low == cand_norm or rel_low.endswith("/" + cand_norm):
                            return fp.resolve()
                    if scanned > 1500:
                        break
            # 4. Fallback ke Local PC Index (SQLite FTS5) agar @10.jpeg di Downloads/Pictures ketemu < 5 ms!
            for idx_hit in pc_indexer.search(cand_base, limit=5):
                hp = Path(idx_hit["path"])
                if hp.exists() and hp.is_file() and hp.name.lower() == cand_base:
                    return hp.resolve()
            return None

        # Pisahkan gambar dari attachedFiles yang dikirim extension agar dianalisis sebagai gambar, bukan teks UTF-8 rusak
        for af in raw_attached_files:
            if not isinstance(af, dict):
                continue
            af_path_str = str(af.get("filePath") or "").strip()
            af_name = str(af.get("fileName") or af_path_str)
            af_ext = Path(af_name).suffix.lower()
            if af_ext in _IMAGE_EXTENSIONS and af_path_str:
                p_img = Path(af_path_str)
                if p_img.exists() and p_img.is_file():
                    _attach_local_image_path(p_img)
                    continue
            attached_files.append(af)

        # Resolve @namafile.ext secara lokal dari pesan user (mis. "@10.jpeg ini gambar apa ?", "@try.json ini file apa ?")
        mentioned_local_tokens = _LOCAL_MENTION_RE.findall(message or "")
        unresolved_local_mentions: list[str] = []
        known_attached_names = {
            str(f.get("fileName") or "").lower() for f in attached_files if isinstance(f, dict)
        } | {
            str(a.get("file_name") or "").lower() for a in image_analyses if isinstance(a, dict)
        } | {
            str(a.get("original_file_name") or "").lower() for a in image_analyses if isinstance(a, dict)
        } | {
            str(s.get("file_name") or "").lower() for s in saved_images if isinstance(s, dict)
        }
        for tok in mentioned_local_tokens[:4]:
            tok_base = Path(tok).name.lower()
            if tok_base in known_attached_names:
                continue
            resolved_mention = _resolve_local_mention_path(tok)
            if resolved_mention and resolved_mention.is_file():
                if resolved_mention.suffix.lower() in _IMAGE_EXTENSIONS:
                    _attach_local_image_path(resolved_mention)
                    known_attached_names.add(resolved_mention.name.lower())
                else:
                    safe_m = os_nav.read_file_safe(resolved_mention)
                    rel_m = resolved_mention.name
                    if ws_root_str:
                        try:
                            rel_m = resolved_mention.relative_to(Path(ws_root_str).resolve()).as_posix()
                        except Exception:
                            rel_m = str(resolved_mention)
                    if safe_m.get("ok"):
                        attached_files.append(
                            {
                                "fileName": resolved_mention.name,
                                "relativePath": rel_m,
                                "filePath": str(resolved_mention),
                                "languageId": nlp.language_detector.detect_from_context({"filePath": str(resolved_mention)}) or "",
                                "content": safe_m["content"],
                            }
                        )
                    else:
                        st = resolved_mention.stat()
                        attached_files.append(
                            {
                                "fileName": resolved_mention.name,
                                "relativePath": rel_m,
                                "filePath": str(resolved_mention),
                                "languageId": "",
                                "binary_metadata": {
                                    "size_bytes": st.st_size,
                                    "size_kb": round(st.st_size / 1024, 1),
                                    "extension": resolved_mention.suffix.lower() or "(tanpa ekstensi)",
                                    "modified_at": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                                    "note": safe_m.get("error", "File biner lokal."),
                                },
                            }
                        )
                    known_attached_names.add(resolved_mention.name.lower())
            else:
                unresolved_local_mentions.append(tok)

        if (
            not attached_files
            and not image_analyses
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
            has_local_file_or_image_focus = bool(
                image_analyses
                or saved_images
                or attached_files
                or mentioned_local_tokens
                or _LOCAL_IMAGE_OR_FILE_QUESTION_RE.search(message or "")
            )
            skip_web_search = (
                resp_intent_early in (
                    "image_analysis", "inspect_file", "local_file_not_found", "local_pc_index",
                    "learning_status", "edit_selection", "casual_chat", "os_navigation",
                    "system_info", "create_files", "create_structure", "browser_audit",
                    "browser_recordings", "coding_agent", "local_math", "local_utility",
                )
                or (resp_intent_early == "explain_selection" and not wants_explicit_web)
                or (has_local_file_or_image_focus and not wants_explicit_web)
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
                img_src_label = (
                    f"Sumber: Local Image Analyzer ({len(image_analyses)} gambar tersimpan di brain/{sid}/media)"
                    if saved_images
                    else f"Sumber: Local Image Analyzer ({len(image_analyses)} gambar lokal)"
                )
                resp_dict.setdefault("sources", []).append(
                    {
                        "type": "local_image",
                        "label": img_src_label,
                        "sdk_version": None,
                        "score": 1.0,
                    }
                )
            else:
                resp_dict.setdefault("image_analyses", [])

            classic_latency_ms = int((time.monotonic() - req_started) * 1000)

            # 3. AUTO SMART AI / OPSI 2 (Ollama Lokal) / OPSI 3 (Local/LAN) / COMPARE MODE
            engine_used = "classic_local"
            comparison_obj: dict[str, Any] | None = None

            # Tool deterministik lokal (< 20 ms) tidak perlu menunggu LLM CPU 20-40 detik
            _AUTO_FAST_INTENTS = {
                "local_math", "local_utility", "casual_chat", "os_navigation", "system_info",
                "create_files", "create_structure", "browser_recordings", "inspect_file",
                "browser_audit", "local_pc_index", "local_file_not_found", "edit_selection",
                "learning_status",
            }
            _HYBRID_INSTANT_LOCAL_INTENTS = {
                "local_math", "local_utility", "casual_chat", "os_navigation", "system_info",
                "create_files", "create_structure", "browser_recordings", "local_pc_index",
                "local_file_not_found", "edit_selection", "learning_status",
            }
            resp_intent = resp_dict.get("analysis", {}).get("intent") or ""
            auto_should_call_llm = (
                norm_mode == "auto"
                and brain_registry.mode == "local_llm"
                and resp_intent not in _AUTO_FAST_INTENTS
                and resp_dict.get("_provider_mode") != "local_llm"
            )
            hybrid_should_call_llm = (
                norm_mode == "hybrid_llm" and resp_intent not in _HYBRID_INSTANT_LOCAL_INTENTS
            )

            if norm_mode in ("external_llm", "compare") or hybrid_should_call_llm or auto_should_call_llm:
                rag_parts: list[str] = []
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
                wants_code_from_media = bool(
                    re.search(r"\b(buat|bikin|kode|code|html|css|flutter|python|ubah|edit|perbaiki)\b", msg_l)
                )
                if is_cpu_tier and (is_file_inspect or (is_image_read and not wants_code_from_media)):
                    eff_predict = min(eff_predict, 280)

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
                        language_hint=resp_dict.get("analysis", {}).get("language") or analysis.language,
                    )
                else:
                    # 3a. Cek Local PC Vision Cache lebih dulu (< 5 ms!) agar gambar yang sudah dikenal tidak tunggu CPU lagi
                    cached_vis: dict[str, Any] | None = None
                    img_primary = image_analyses[0] if image_analyses and isinstance(image_analyses[0], dict) else None
                    img_size_bytes = 0
                    if img_primary:
                        fp_chk = str(img_primary.get("local_path") or img_primary.get("file_path") or "")
                        if fp_chk and Path(fp_chk).exists():
                            try:
                                img_size_bytes = int(Path(fp_chk).stat().st_size)
                            except OSError:
                                img_size_bytes = 0
                        cached_vis = pc_indexer.get_image_vision_cache(
                            file_name=str(img_primary.get("original_file_name") or img_primary.get("file_name") or ""),
                            size_bytes=img_size_bytes,
                            file_path=fp_chk,
                        )

                    if cached_vis and raw_images_b64 and is_image_read and not wants_code_from_media:
                        img_primary["vision_description"] = cached_vis["vision_caption"]
                        img_primary["vision_model"] = cached_vis.get("vision_model") or "vision_cache"
                        llm_res = {
                            "ok": True,
                            "available": True,
                            "model": f"Local PC Vision Cache ({cached_vis.get('vision_model') or 'cached'})",
                            "latency_ms": 2,
                            "answer": str(cached_vis["vision_caption"]),
                            "code": "",
                            "code_language": "plaintext",
                        }
                    else:
                        eff_ollama_model, is_vis_avail = ollama_client.resolve_model_for_request(
                            requested_model=ollama_model,
                            has_images=bool(raw_images_b64),
                            ollama_url=ollama_url,
                        )
                        if raw_images_b64 and is_vis_avail and eff_ollama_model != ollama_model:
                            # Pipeline 2-Tahap (dengan Vision Cache!):
                            # Jika sudah ada di cache -> lewati Stage 1 (moondream) & langsung ke Stage 2 (Coding Agent)!
                            if cached_vis:
                                vis_res = {
                                    "ok": True,
                                    "vision_model": cached_vis.get("vision_model") or eff_ollama_model,
                                    "description": str(cached_vis["vision_caption"]),
                                    "latency_ms": 1,
                                }
                            else:
                                vis_res = ollama_client.describe_images_with_vision(
                                    images_base64=raw_images_b64,
                                    vision_model=eff_ollama_model,
                                    user_question=safe_message_for_memory or effective_query,
                                    ollama_url=ollama_url,
                                )
                            if vis_res.get("ok"):
                                vis_desc = str(vis_res["description"]).strip()
                                img_display_name = (
                                    str(image_analyses[0].get("file_name") or "gambar")
                                    if image_analyses
                                    else "gambar"
                                )
                                if image_analyses:
                                    image_analyses[0]["vision_description"] = vis_desc
                                    image_analyses[0]["vision_model"] = eff_ollama_model

                                filtered_rag = [
                                    rp for rp in rag_parts
                                    if not ("Teks OCR: (tidak ada teks yang terbaca)" in rp and not ocr_chunks)
                                ]
                                if not wants_code_from_media and is_image_read:
                                    img_meta_note = ""
                                    if image_analyses and image_analyses[0].get("ok"):
                                        ia0 = image_analyses[0]
                                        img_meta_note = (
                                            f" ({ia0.get('format', '-')}, {ia0.get('width')}x{ia0.get('height')} px"
                                            + (f", OCR: {' ; '.join(ocr_chunks)[:200]}" if ocr_chunks else "")
                                            + ")"
                                        )
                                    stage2_user_msg = (
                                        f"Terjemahkan dan rangkum penglihatan visual gambar `{img_display_name}`{img_meta_note} "
                                        f"ke dalam 2-4 kalimat Bahasa Indonesia yang alami dan akurat untuk menjawab: "
                                        f"\"{safe_message_for_memory or effective_query}\".\n\n"
                                        f"Hasil Vision ({eff_ollama_model}):\n{vis_desc}"
                                    )
                                    stage2_rag = ""
                                    # Pakai model 1.5B ringan (bila terinstall) untuk translasi EN->ID 2.5x lebih cepat di CPU!
                                    stage2_model = pick_fast_cpu_helper_model(
                                        ollama_model,
                                        ollama_url=ollama_url or ollama_client.base_url,
                                    )
                                    stage2_predict = 160
                                    stage2_history: list[dict[str, str]] = []
                                else:
                                    filtered_rag.insert(
                                        0,
                                        f"HASIL PENGLIHATAN VISUAL GAMBAR `{img_display_name}` ({eff_ollama_model}):\n{vis_desc}",
                                    )
                                    stage2_user_msg = safe_message_for_memory or effective_query
                                    stage2_rag = "\n\n".join(filtered_rag)
                                    stage2_model = ollama_model
                                    stage2_predict = max(eff_predict, 360)
                                    stage2_history = [] if is_file_inspect else session_mem.get("recent_messages", [])

                                llm_res = ollama_client.generate(
                                    user_message=stage2_user_msg,
                                    model=stage2_model,
                                    rag_context=stage2_rag,
                                    ollama_url=ollama_url,
                                    history=stage2_history,
                                    num_ctx=1024 if (not wants_code_from_media and is_image_read) else int(hw_inference_profile.get("num_ctx", 2048)),
                                    num_predict=stage2_predict,
                                    images_base64=[],
                                    language_hint=resp_dict.get("analysis", {}).get("language") or analysis.language,
                                )
                                if llm_res.get("ok"):
                                    llm_res["model"] = f"{eff_ollama_model} -> {stage2_model}"
                                    llm_res["latency_ms"] = int(vis_res.get("latency_ms", 0)) + int(llm_res.get("latency_ms", 0))
                                    # Simpan ke Local PC Vision Cache (termasuk teks Indonesia + kata kunci Inggris) untuk pencarian instan!
                                    if img_primary and not cached_vis:
                                        cached_caption = str(llm_res.get("answer") or vis_desc).strip()
                                        pc_indexer.save_image_vision_cache(
                                            file_name=str(img_primary.get("original_file_name") or img_primary.get("file_name") or ""),
                                            size_bytes=img_size_bytes,
                                            vision_caption=cached_caption,
                                            vision_model=llm_res["model"],
                                            ocr_text=" ".join(ocr_chunks) + (" " + vis_desc if vis_desc not in cached_caption else ""),
                                            width=int(img_primary.get("width") or 0),
                                            height=int(img_primary.get("height") or 0),
                                            file_path=str(img_primary.get("local_path") or img_primary.get("file_path") or ""),
                                        )
                                else:
                                    llm_res = {
                                        "ok": True,
                                        "available": True,
                                        "model": eff_ollama_model,
                                        "latency_ms": int(vis_res.get("latency_ms", 0)),
                                        "answer": f"**Hasil Pengamatan Vision Lokal (`{eff_ollama_model}`):**\n{vis_desc}",
                                        "code": "",
                                        "code_language": "plaintext",
                                    }
                            else:
                                llm_res = {
                                    "ok": False,
                                    "available": True,
                                    "model": eff_ollama_model,
                                    "latency_ms": 0,
                                    "error": vis_res.get("error", "Vision model lokal gagal memproses gambar."),
                                }
                        elif raw_images_b64 and not is_vis_avail and is_image_read and not ocr_chunks:
                            llm_res = {
                                "ok": False,
                                "available": True,
                                "model": ollama_model,
                                "latency_ms": 0,
                                "error": (
                                    f"Model `{ollama_model}` khusus teks/kode (belum mendukung Vision) dan tidak ada teks OCR pada gambar. "
                                    "Pasang model Vision lokal ringan: `ollama pull moondream` (atau `ollama pull qwen2.5vl:3b`)."
                                ),
                            }
                        else:
                            llm_res = ollama_client.generate(
                                user_message=safe_message_for_memory or effective_query,
                                model=eff_ollama_model,
                                rag_context="\n\n".join(rag_parts),
                                ollama_url=ollama_url,
                                history=[] if is_file_inspect else session_mem.get("recent_messages", []),
                                num_ctx=int(hw_inference_profile.get("num_ctx", 2048)),
                                num_predict=eff_predict,
                                images_base64=raw_images_b64,
                                language_hint=resp_dict.get("analysis", {}).get("language") or analysis.language,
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
                    # Mode auto / hybrid_llm / external_llm: gunakan hasil LLM bila tersedia; fallback jujur ke Classic bila mati
                    if llm_res.get("ok"):
                        engine_used = (
                            "external_llm"
                            if norm_mode == "external_llm"
                            else ("auto_ollama" if norm_mode == "auto" else "hybrid_ollama")
                        )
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
            provider_mode_used = resp_dict.pop("_provider_mode", brain_registry.mode)
            if engine_used == "classic_local" and provider_mode_used == "local_llm":
                engine_used = "local_llm_provider"
            resp_dict["flags"] = {
                "engine_mode": norm_mode,
                "engine_used": engine_used,
                "brain_mode": brain_registry.mode,
                "online_docs_enabled": bool(online_docs_enabled),
                "online_docs_used": online_used,
                "error_analyzer_hit": bool(error_hit),
                "ollama_model": ollama_model,
                "classic_latency_ms": classic_latency_ms,
                "latency_ms": total_latency_ms,
            }
            resp_dict["brain_mode"] = brain_registry.mode
            resp_dict.setdefault("abstained", bool(resp_dict.get("needs_clarification")))
            resp_dict.setdefault(
                "verified_status",
                "abstained" if resp_dict.get("abstained") else "verified",
            )
            resp_dict.setdefault(
                "confidence",
                round(float(resp_dict.get("analysis", {}).get("best_score", 0.95)), 4),
            )
            resp_dict.setdefault("verification", {})

            # Catat interaksi ke SQLite Interaction Log (Bagian 3.1)
            an_meta = resp_dict.get("analysis") or {}
            ver_info = resp_dict.get("version_info") or {}
            inter_id = learning_db.log_interaction(
                session_id=sid,
                query=safe_message_for_memory or f"[{len(saved_images)} gambar]",
                language=str(an_meta.get("language") or "general"),
                intent=str(an_meta.get("intent") or "general_qa"),
                topic=str(an_meta.get("topic") or "general"),
                retrieved_sources=resp_dict.get("sources") or [],
                answer=str(resp_dict.get("answer") or ""),
                code=str(resp_dict.get("code") or ""),
                confidence=float(resp_dict.get("confidence", 0.0)),
                abstained=bool(resp_dict.get("abstained", False)),
                verified_status=str(resp_dict.get("verified_status") or "unverified"),
                sdk_version=str(ver_info.get("installed_sdk_version") or ""),
                brain_mode=brain_registry.mode,
            )
            resp_dict["interaction_id"] = inter_id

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

        # Jalur Utilitas Deterministik Instan (< 1 ms): Matematika ("5 + 6 berapa ?"), Persen, Konversi Unit, Waktu Lokal
        if not saved_images and not primary_attached and not selected_snippets:
            util_hit = try_answer_local_utility(message)
            if util_hit is not None:
                return _finalize_and_record(
                    {
                        "status": "ok",
                        "needs_clarification": False,
                        "can_learn": False,
                        "answer": util_hit["answer"],
                        "code": "",
                        "code_language": "plaintext",
                        "proposed_change": None,
                        "sources": [
                            {
                                "type": "local_utility",
                                "label": util_hit["source_label"],
                                "sdk_version": None,
                                "score": 1.0,
                            }
                        ],
                        "deprecated_warnings": [],
                        "version_info": {"installed_sdk_version": None, "compatible": True},
                        "analysis": {
                            "language": "general",
                            "language_confidence": 1.0,
                            "language_source": "local_utility",
                            "intent": util_hit["intent"],
                            "intent_confidence": 1.0,
                            "topic": "utility",
                            "extracted_vars": {},
                            "best_score": 1.0,
                        },
                    }
                )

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

        # Jalur Edit / Analisis Potongan Kode Terpilih dari Editor (Ctrl+L -> file.py#L2000-2008)
        if selected_snippets:
            # 1. Cek terlebih dahulu apakah user meminta EDIT langsung (mis. "ubah X menjadi Y", "hapus X")
            direct_edit = try_edit_selected_snippets(message, selected_snippets)
            if direct_edit is not None:
                edit_lang = direct_edit["language"]
                code_check = code_verifier.verify(direct_edit["code"], edit_lang)
                ver_status = "unverified" if code_check.status == "failed" else "verified"
                return _finalize_and_record(
                    {
                        "status": "ok",
                        "needs_clarification": False,
                        "abstained": False,
                        "can_learn": False,
                        "verified_status": ver_status,
                        "confidence": round(min(1.0, float(direct_edit["similarity"]) / 100.0), 4),
                        "answer": direct_edit["answer"],
                        "code": direct_edit["code"],
                        "code_language": edit_lang,
                        "verification": {"code": code_check.to_dict()},
                        "proposed_change": {
                            "suggested_file_name": direct_edit["file_name"],
                            "explicit_target_file": direct_edit["file_path"] or None,
                            "action_hint": "modify",
                            "replace_full": bool(direct_edit["spliced_full_file"]),
                            "language": edit_lang,
                            "active_file_path": direct_edit["file_path"] or None,
                        },
                        "sources": [
                            {
                                "type": "snippet_editor",
                                "label": f"Sumber: Local Snippet Direct Editor ({direct_edit['ref_tag']}, match={direct_edit['match_mode']})",
                                "sdk_version": None,
                                "score": 1.0,
                            }
                        ],
                        "deprecated_warnings": [],
                        "version_info": {"installed_sdk_version": None, "compatible": True},
                        "analysis": {
                            "language": edit_lang,
                            "language_confidence": 0.99,
                            "language_source": "selected_snippet",
                            "intent": "edit_selection",
                            "intent_confidence": 0.99,
                            "topic": "code_edit",
                            "extracted_vars": analysis.extracted_vars,
                            "best_score": 1.0,
                        },
                    }
                )

            # 2. Jika user meminta edit bebas pada potongan terpilih tetapi belum cocok pola deterministik
            if is_edit_selection_request(message):
                first_sn = selected_snippets[0]
                sn_lang = str(first_sn.get("languageId") or analysis.language or "plaintext")
                sn_name = str(first_sn.get("fileName") or "file")
                sn_s = int(first_sn.get("startLine") or 1)
                sn_e = int(first_sn.get("endLine") or sn_s)
                ref_lbl = f"{sn_name}#L{sn_s}" + (f"-{sn_e}" if sn_e > sn_s else "")
                return _finalize_and_record(
                    {
                        "status": "ok",
                        "needs_clarification": False,
                        "abstained": False,
                        "can_learn": False,
                        "verified_status": "unverified",
                        "confidence": 0.45,
                        "answer": (
                            f"Saya mendeteksi perintah **edit** untuk potongan **`{ref_lbl}`**, tetapi teks target tidak ditemukan "
                            f"secara persis/mirip di dalam baris terpilih.\n\n"
                            f"- Untuk edit cepat di mode **`from_scratch`**, gunakan format eksplisit: `ubah <teks lama> menjadi <teks baru>` atau `hapus <teks>`.\n"
                            f"- Untuk refactor bebas / perubahan struktur kompleks, aktifkan **`LocalLLMProvider` (`local_llm`)** atau mode **`Ollama`**."
                        ),
                        "code": "",
                        "code_language": sn_lang,
                        "proposed_change": None,
                        "sources": [
                            {
                                "type": "selected_snippet",
                                "label": f"Sumber: Potongan Kode Terpilih ({ref_lbl})",
                                "sdk_version": None,
                                "score": 0.5,
                            }
                        ],
                        "deprecated_warnings": [],
                        "version_info": {"installed_sdk_version": None, "compatible": True},
                        "analysis": {
                            "language": sn_lang,
                            "language_confidence": 0.95,
                            "language_source": "selected_snippet",
                            "intent": "edit_selection",
                            "intent_confidence": 0.95,
                            "topic": "code_edit",
                            "extracted_vars": analysis.extracted_vars,
                            "best_score": 0.5,
                        },
                    }
                )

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

        # 3a. Jika user me-mention @file lokal (mis. @10.jpeg) tapi tidak ditemukan di disk -> jawab jujur lokal, JANGAN cari ke internet!
        if unresolved_local_mentions and not image_analyses and not attached_files:
            checked_dirs = [d for d in (active_parent_dir, ws_root_str, cur_dir_ctx) if d]
            checked_unique = list(dict.fromkeys(checked_dirs))
            checked_md = ", ".join(f"`{d}`" for d in checked_unique) if checked_unique else "`(workspace belum terbuka)`"
            sample_nearby: list[str] = []
            for d_str in checked_unique[:2]:
                dp = Path(d_str)
                if dp.exists() and dp.is_dir():
                    try:
                        for child in sorted(dp.iterdir(), key=lambda c: c.name.lower()):
                            if not child.name.startswith(".") and child.is_file():
                                sample_nearby.append(child.name)
                            if len(sample_nearby) >= 10:
                                break
                    except OSError:
                        pass
                if sample_nearby:
                    break
            missing_list = ", ".join(f"`@{m}`" for m in unresolved_local_mentions)
            nearby_line = (
                "\n- **File lokal yang ada di folder aktif**: " + ", ".join(f"`{n}`" for n in sample_nearby)
                if sample_nearby
                else ""
            )
            missing_ans = (
                f"File lokal {missing_list} **tidak ditemukan** di folder lokal yang diperiksa ({checked_md}).{nearby_line}\n\n"
                "**Cara melampirkan file/gambar lokal agar langsung dibaca:**\n"
                "- Ketik `@` lalu pilih file dari daftar popup (atau ketik path lengkap, mis. `@~/Pictures/10.jpeg`).\n"
                "- Atau klik tombol **`+` → `Files`** / **drag & drop** file gambar langsung ke kotak chat."
            )
            return _finalize_and_record(
                {
                    "status": "ok",
                    "needs_clarification": False,
                    "abstained": False,
                    "can_learn": False,
                    "verified_status": "verified",
                    "confidence": 1.0,
                    "answer": missing_ans,
                    "code": "",
                    "code_language": "plaintext",
                    "proposed_change": None,
                    "sources": [
                        {
                            "type": "local_filesystem",
                            "label": "Sumber: Local File Resolver (file tidak ditemukan di disk lokal)",
                            "sdk_version": None,
                            "score": 1.0,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": "general",
                        "language_confidence": 1.0,
                        "language_source": "local_mention",
                        "intent": "local_file_not_found",
                        "intent_confidence": 1.0,
                        "topic": "file_inspection",
                        "extracted_vars": analysis.extracted_vars,
                        "best_score": 1.0,
                    },
                }
            )

        # 3a-bis. Jika file lokal terlampir berupa file biner non-gambar (mis. .pdf, .zip, .mp3) -> tampilkan metadata lokal
        if primary_attached and isinstance(primary_attached.get("binary_metadata"), dict):
            bm = primary_attached["binary_metadata"]
            bin_ans = (
                f"**Informasi File Lokal (`{primary_attached.get('fileName')}`):**\n"
                f"- **Lokasi**: `{primary_attached.get('filePath')}`\n"
                f"- **Ekstensi**: `{bm.get('extension')}` | **Ukuran**: `{bm.get('size_kb')} KB` (`{bm.get('size_bytes')}` byte)\n"
                f"- **Terakhir Diubah**: `{bm.get('modified_at')}`\n"
                f"- **Catatan**: {bm.get('note')}"
            )
            return _finalize_and_record(
                {
                    "status": "ok",
                    "needs_clarification": False,
                    "abstained": False,
                    "can_learn": False,
                    "verified_status": "verified",
                    "confidence": 1.0,
                    "answer": bin_ans,
                    "code": "",
                    "code_language": "plaintext",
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
                        "language": "plaintext",
                        "language_confidence": 1.0,
                        "language_source": "attached_file",
                        "intent": "inspect_file",
                        "intent_confidence": 1.0,
                        "topic": "file_inspection",
                        "extracted_vars": analysis.extracted_vars,
                        "best_score": 1.0,
                    },
                }
            )

        # 3b. Jika user bertanya tentang "file ini" atau memberi perintah edit langsung pada file aktif VS Code, muat kontennya aman
        if (
            not primary_attached
            and context.get("filePath")
            and (
                is_edit_selection_request(message)
                or re.search(
                    r"\b(file\s+ini|kode\s+ini|codingan\s+ini|berapa\s+(?:line|baris)|jumlah\s+(?:line|baris)|line\s+code|baris\s+kode|baris\s+\d+|line\s+\d+)\b",
                    msg_l,
                )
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

        # Jalur Edit Langsung Deterministik pada File Terlampir (@mention / drag-drop) — semua bahasa!
        if primary_attached and isinstance(primary_attached.get("content"), str):
            direct_file_edit = try_edit_file_content(
                message=message,
                file_name=str(primary_attached.get("fileName") or "file"),
                file_path=str(primary_attached.get("filePath") or ""),
                content=primary_attached["content"],
                language_id=str(primary_attached.get("languageId") or ""),
            )
            if direct_file_edit is not None:
                fe_lang = direct_file_edit["language"]
                fe_check = code_verifier.verify(direct_file_edit["code"], fe_lang)
                return _finalize_and_record(
                    {
                        "status": "ok",
                        "needs_clarification": False,
                        "abstained": False,
                        "can_learn": False,
                        "verified_status": "unverified" if fe_check.status == "failed" else "verified",
                        "confidence": round(min(1.0, float(direct_file_edit["similarity"]) / 100.0), 4),
                        "answer": direct_file_edit["answer"],
                        "code": direct_file_edit["code"],
                        "code_language": fe_lang,
                        "verification": {"code": fe_check.to_dict()},
                        "proposed_change": {
                            "suggested_file_name": direct_file_edit["file_name"],
                            "explicit_target_file": direct_file_edit["file_path"] or None,
                            "action_hint": "modify",
                            "replace_full": True,
                            "language": fe_lang,
                            "active_file_path": direct_file_edit["file_path"] or None,
                        },
                        "sources": [
                            {
                                "type": "snippet_editor",
                                "label": f"Sumber: Local Direct File Editor ({direct_file_edit['file_name']}, match={direct_file_edit['match_mode']})",
                                "sdk_version": None,
                                "score": 1.0,
                            }
                        ],
                        "deprecated_warnings": [],
                        "version_info": {"installed_sdk_version": None, "compatible": True},
                        "analysis": {
                            "language": fe_lang,
                            "language_confidence": 0.99,
                            "language_source": "attached_file",
                            "intent": "edit_selection",
                            "intent_confidence": 0.99,
                            "topic": "code_edit",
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

        # Jika user mengirim atau me-mention gambar lokal dan menanyakan isi gambarnya (bukan error mobile yang sudah ditangani di atas)
        if image_analyses and (
            not message.strip()
            or re.search(
                r"\b(analisis|analisa|baca|jelasin|jelaskan|lihat|cek|ss|screenshot|gambar|foto|image|pic|"
                r"warna|tema|ui|isi\s+gambar|ada\s+apa|apa\s+ini|ini\s+apa|deskripsikan|describe|explain|what)\b",
                msg_l,
            )
        ):
            return _finalize_and_record(
                {
                    "status": "ok",
                    "needs_clarification": True,
                    "abstained": False,
                    "can_learn": False,
                    "verified_status": "verified",
                    "confidence": 0.95,
                    "answer": "",
                    "code": "",
                    "code_language": analysis.language if analysis.language != "unknown" else "plaintext",
                    "proposed_change": None,
                    "sources": [],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": "general",
                        "language_confidence": 0.95,
                        "language_source": "local_image",
                        "intent": "image_analysis",
                        "intent_confidence": 0.98,
                        "topic": "image_inspection",
                        "best_score": 0.95,
                    },
                }
            )

        # Jika user bertanya tentang gambar/foto lokal tapi belum ada gambar terlampir -> jawab lokal, JANGAN cari Google Images!
        if not image_analyses and re.search(
            r"\b(ini\s+(?:gambar|foto)\s+apa|(?:gambar|foto)\s+(?:ini\s+)?apa|isi\s+(?:gambar|foto)\s+ini)\b",
            msg_l,
        ):
            return _finalize_and_record(
                {
                    "status": "ok",
                    "needs_clarification": False,
                    "abstained": False,
                    "can_learn": False,
                    "verified_status": "verified",
                    "confidence": 1.0,
                    "answer": (
                        "Belum ada file gambar lokal yang terlampir pada pesan ini.\n\n"
                        "**Cara menganalisis gambar lokal:**\n"
                        "- Ketik `@` lalu pilih file gambar (mis. `@10.jpeg`), atau\n"
                        "- Klik **`+` → `Files`** / **drag & drop** / **paste (Ctrl+V)** gambar langsung ke kotak chat."
                    ),
                    "code": "",
                    "code_language": "plaintext",
                    "proposed_change": None,
                    "sources": [
                        {
                            "type": "local_image",
                            "label": "Sumber: Local Image Analyzer (menunggu lampiran gambar lokal)",
                            "sdk_version": None,
                            "score": 1.0,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": "general",
                        "language_confidence": 1.0,
                        "language_source": "local_image",
                        "intent": "image_analysis",
                        "intent_confidence": 1.0,
                        "topic": "image_inspection",
                        "best_score": 1.0,
                    },
                }
            )

        # Jalur Utama Accuracy Engine (Bagian 1, 2, 5): Multi-Turn Context -> Hybrid Retrieval -> Grounding/Abstain -> Verification
        stored_versions_all = version_tracker.get_stored_versions()
        active_sdk_map = {
            lang_k: str(v.get("version") or "")
            for lang_k, v in stored_versions_all.items()
            if v.get("version")
        }
        turn_ctx = context_resolver.resolve(
            message=effective_query or message,
            session_mem=session_mem,
            detected_language=analysis.language,
        )
        effective_lang_for_retrieval = turn_ctx.inherited_language or analysis.language
        if turn_ctx.inherited_language and analysis.language in ("unknown", "general"):
            analysis.language = turn_ctx.inherited_language
            analysis.language_source = "followup_context"
            analysis.language_confidence = max(analysis.language_confidence, 0.85)
        detected_sdk_version = active_sdk_map.get(effective_lang_for_retrieval)

        evidence_list = hybrid_retriever.retrieve(
            query=turn_ctx.retrieval_query or effective_query or message,
            language=effective_lang_for_retrieval,
            intent=analysis.intent,
            active_sdk_versions=active_sdk_map,
            top_k=5,
        )

        # Pilih BrainProvider aktif: default `FromScratchProvider` (0 pre-trained, 0 jaringan AI);
        # `LocalLLMProvider` hanya aktif bila user opt-in `brain.mode = "local_llm"`.
        use_legacy_llm_branch = norm_mode in ("hybrid_llm", "external_llm", "compare")
        provider = from_scratch_provider if use_legacy_llm_branch else brain_registry.get_active_provider()
        merged_vars = {**analysis.extracted_vars, **(extra_vars or {})}
        brain_ans = provider.answer(
            query=effective_query or message,
            context={
                "language": effective_lang_for_retrieval,
                "intent": analysis.intent,
                "extracted_vars": merged_vars,
                "active_sdk_version": detected_sdk_version or "",
                "history": session_mem.get("recent_messages", []),
                "extra_rag": turn_ctx.context_summary,
                "num_ctx": int(hw_inference_profile.get("num_ctx", 2048)),
                "num_predict": int(hw_inference_profile.get("num_predict", 512)),
                "images_base64": raw_images_b64,
            },
            evidence=evidence_list,
        )

        # Kasus 1: ABSTAIN — bukti tidak cukup atau confidence di bawah ambang (jangan pernah mengarang!)
        if brain_ans.abstained:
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
                    "abstained": True,
                    "can_learn": True,
                    "verified_status": "abstained",
                    "confidence": brain_ans.confidence,
                    "answer": f"{brain_ans.text}{hint_sync}",
                    "code": "",
                    "code_language": brain_ans.code_language,
                    "proposed_change": None,
                    "sources": [],
                    "deprecated_warnings": [],
                    "verification": brain_ans.verification,
                    "version_info": {
                        "installed_sdk_version": detected_sdk_version,
                        "compatible": True,
                    },
                    "_provider_mode": brain_ans.provider_mode,
                    "analysis": {
                        "language": analysis.language,
                        "language_confidence": analysis.language_confidence,
                        "language_source": analysis.language_source,
                        "intent": analysis.intent,
                        "intent_confidence": analysis.intent_confidence,
                        "topic": analysis.topic,
                        "extracted_vars": analysis.extracted_vars,
                        "best_score": round(brain_ans.raw_score, 4),
                    },
                }
            )

        # Kasus 2: Jawaban Terverifikasi / Grounded pada bukti terindeks
        primary_ev = evidence_list[0] if evidence_list else None
        version_info: dict[str, Any] = {
            "installed_sdk_version": detected_sdk_version,
            "compatible": not bool(primary_ev and primary_ev.version_stale),
        }
        if primary_ev and primary_ev.min_sdk_version:
            compat = version_tracker.check_version_compatibility(
                primary_ev.language, primary_ev.min_sdk_version
            )
            version_info = {
                "installed_sdk_version": compat["installed_version"],
                "min_sdk_version": primary_ev.min_sdk_version,
                "compatible": compat["compatible"] and not primary_ev.version_stale,
            }

        proposed_change = _build_proposed_change(
            message=message,
            code=brain_ans.code,
            code_language=brain_ans.code_language,
            extracted_vars=analysis.extracted_vars,
            context=effective_context,
            primary_attached=primary_attached,
        )

        return _finalize_and_record(
            {
                "status": "ok",
                "needs_clarification": False,
                "abstained": False,
                "can_learn": False,
                "verified_status": brain_ans.verified_status,
                "confidence": brain_ans.confidence,
                "answer": brain_ans.text,
                "code": brain_ans.code,
                "code_language": brain_ans.code_language,
                "proposed_change": proposed_change,
                "sources": brain_ans.sources,
                "deprecated_warnings": brain_ans.deprecated_warnings,
                "verification": brain_ans.verification,
                "version_info": version_info,
                "_provider_mode": brain_ans.provider_mode,
                "analysis": {
                    "language": analysis.language,
                    "language_confidence": analysis.language_confidence,
                    "language_source": analysis.language_source,
                    "intent": analysis.intent,
                    "intent_confidence": analysis.intent_confidence,
                    "topic": analysis.topic,
                    "extracted_vars": analysis.extracted_vars,
                    "followup_context_used": turn_ctx.is_followup,
                    "best_score": round(brain_ans.raw_score, 4),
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
                "auth_enabled": bool(effective_token),
                "uptime_seconds": round(time.time() - started_at, 2),
                "nlp": {
                    "model_trained": nlp.is_trained,
                    "trained_samples": nlp.trained_sample_count,
                },
                "knowledge_base": {
                    "languages_count": len(kb.get_languages()),
                    "entries_count": len(kb.get_all_entries()),
                    "verified_entries_count": learning_scheduler.count_verified_entries(),
                    "templates_count": len(templates.list_templates()),
                },
                "local_index": stats,
                "accuracy_engine": {
                    "brain_mode": brain_registry.mode,
                    "from_scratch_isolated": brain_registry.check_from_scratch_isolation()["isolated"]
                    if brain_registry.mode == "from_scratch"
                    else False,
                    "pending_candidates": len(learning_db.list_candidates(status="pending", limit=200)),
                },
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
        if scope not in ("media", "sessions", "logs", "recordings", "artifacts", "all_cache"):
            return (
                jsonify(
                    {
                        "status": "error",
                        "error": "Scope tidak valid (gunakan media, sessions, logs, recordings, artifacts, atau all_cache).",
                    }
                ),
                400,
            )
        res = brain.clear_cache(scope=scope, keep_session_id=keep_session)
        return jsonify(res)

    @app.post("/brain/maintenance")
    def brain_run_maintenance() -> Any:
        payload = request.get_json(silent=True) or {}
        keep_session = payload.get("keep_session_id")
        vacuum = bool(payload.get("vacuum", False))
        brain_res = brain.auto_prune(keep_session_id=keep_session)
        web_removed = online_docs.prune_expired_cache()
        db_prune = learning_db.prune_old_records(vacuum=vacuum)
        idx_wal = db.checkpoint_wal(truncate=True)
        return jsonify(
            {
                "status": "ok",
                "brain_prune": brain_res,
                "web_cache_removed": web_removed,
                "learning_db_prune": db_prune,
                "index_db_wal": idx_wal,
            }
        )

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
            hybrid_retriever.rebuild()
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
            verified=True,
            source="Self-Learned Knowledge Base (User Confirmed)",
        )
        hybrid_retriever.rebuild()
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
        hybrid_retriever.rebuild()

        # Hook ke LearningScheduler (Bagian 3.5 & 3.7): tandai entry stale bila versi SDK berubah -> re-index -> eval ulang
        changed_versions = {
            item["language"]: str(item.get("new_version") or item.get("version") or "")
            for item in (report.get("synced_languages") or [])
            if item.get("version_changed") and (item.get("new_version") or item.get("version"))
        }
        if changed_versions:
            all_sdk_vers = {
                lk: str(v.get("version") or "")
                for lk, v in version_tracker.get_stored_versions().items()
                if v.get("version")
            }
            report["learning_sync"] = learning_scheduler.on_sdk_versions_changed(
                changed_versions=changed_versions,
                all_active_sdk_versions=all_sdk_vers,
            )
        return jsonify(report)

    @app.post("/sync/pull-remote")
    def sync_pull_remote() -> Any:
        """Menarik pengetahuan terverifikasi terbaru dari GitHub Actions & merge non-destruktif."""
        payload = request.get_json(silent=True) or {}
        remote = str(payload.get("remote") or "origin").strip()
        branch = str(payload.get("branch") or "main").strip()
        res = remote_syncer.pull_from_github(remote=remote, branch=branch)
        if not res.get("ok"):
            return jsonify({"status": "error", **res}), 502

        reindexed_docs = 0
        retrain_info = None
        if res.get("added_count", 0) > 0 or res.get("updated_count", 0) > 0 or res.get("added_languages"):
            reindexed_docs = hybrid_retriever.rebuild()
            retrain_info = nlp.train()
            learning_db.log_event(
                event_type="remote_knowledge_pulled",
                summary=(
                    f"Sinkronisasi GitHub ({res.get('remote')}): "
                    f"+{res.get('added_count', 0)} entri baru, {res.get('updated_count', 0)} diperbarui."
                ),
                details={"added_ids": res.get("added_ids", [])[:20], "updated_ids": res.get("updated_ids", [])[:20]},
            )

        return jsonify(
            {
                "status": "ok",
                "reindexed_docs": reindexed_docs,
                "retrain": retrain_info,
                **res,
            }
        )

    # ------------------------------------------------------------------
    # Endpoints Accuracy Engine + True Self-Learning Loop (Bagian 6)
    # ------------------------------------------------------------------

    def _active_sdk_map_for_endpoints() -> dict[str, str]:
        return {
            lk: str(v.get("version") or "")
            for lk, v in version_tracker.get_stored_versions().items()
            if v.get("version")
        }

    @app.post("/feedback")
    def submit_feedback_endpoint() -> Any:
        payload = request.get_json(silent=True) or {}
        action = str(payload.get("action") or payload.get("rating") or "").strip().lower()
        interaction_id = payload.get("interaction_id")
        if interaction_id is not None:
            try:
                interaction_id = int(interaction_id)
            except (TypeError, ValueError):
                interaction_id = None
        res = feedback_manager.submit_feedback(
            action=action,
            interaction_id=interaction_id,
            query=str(payload.get("query") or payload.get("question") or ""),
            corrected_answer=str(payload.get("corrected_answer") or payload.get("answer") or ""),
            corrected_code=str(payload.get("corrected_code") or payload.get("code") or ""),
            language=str(payload.get("language") or ""),
            intent=str(payload.get("intent") or ""),
            min_sdk_version=str(payload.get("min_sdk_version") or ""),
            max_sdk_version=str(payload.get("max_sdk_version") or ""),
            auto_promote=bool(payload.get("auto_promote", False)),
            active_sdk_versions=_active_sdk_map_for_endpoints(),
        )
        return jsonify({"status": "ok" if res.get("ok") else "error", **res}), (200 if res.get("ok") else 400)

    @app.route("/eval", methods=["GET", "POST"])
    def eval_endpoint() -> Any:
        if request.method == "GET":
            hist = learning_db.get_eval_history(limit=20)
            latest = hist[0] if hist else None
            return jsonify({"status": "ok", "latest": latest, "history": hist})

        payload = request.get_json(silent=True) or {}
        language_filter = payload.get("language")
        fit_calibrator = bool(payload.get("fit_calibrator", False))
        notes = str(payload.get("notes") or "Evaluation via POST /eval")
        report = learning_scheduler.run_evaluation(
            language_filter=str(language_filter).strip().lower() if language_filter else None,
            active_sdk_versions=_active_sdk_map_for_endpoints(),
            fit_calibrator=fit_calibrator,
            notes=notes,
        )
        return jsonify({"status": "ok" if report.get("ok") else "error", **report}), (200 if report.get("ok") else 500)

    @app.get("/metrics")
    def metrics_endpoint() -> Any:
        hist = learning_db.get_eval_history(limit=25)
        run_if_empty = request.args.get("run_if_empty", "1") != "0"
        latest = hist[0] if hist else None
        if latest is None and run_if_empty:
            report = learning_scheduler.run_evaluation(
                active_sdk_versions=_active_sdk_map_for_endpoints(),
                notes="Initial baseline via GET /metrics",
            )
            hist = learning_db.get_eval_history(limit=25)
            latest = hist[0] if hist else report

        inter_stats = learning_db.get_interaction_stats()
        pending_count = len(learning_db.list_candidates(status="pending", limit=200))
        quarantined_count = len(learning_db.list_candidates(status="quarantined", limit=200))
        stale_count = sum(1 for e in kb.get_all_entries() if e.get("stale"))
        return jsonify(
            {
                "status": "ok",
                "brain_mode": brain_registry.mode,
                "verified_entries_count": learning_scheduler.count_verified_entries(),
                "total_entries_count": len(kb.get_all_entries()),
                "stale_entries_count": stale_count,
                "pending_candidates_count": pending_count,
                "quarantined_candidates_count": quarantined_count,
                "latest_eval": latest,
                "eval_history": hist,
                "interaction_stats": inter_stats,
            }
        )

    @app.post("/promote")
    def promote_endpoint() -> Any:
        payload = request.get_json(silent=True) or {}
        reject = bool(payload.get("reject", False))
        confirm = bool(payload.get("confirm", True))
        allow_duplicate = bool(payload.get("allow_duplicate", False))

        raw_ids = payload.get("candidate_ids")
        if raw_ids is None and payload.get("candidate_id") is not None:
            raw_ids = [payload.get("candidate_id")]
        if not raw_ids or not isinstance(raw_ids, list):
            return jsonify({"status": "error", "error": "Field 'candidate_id' atau 'candidate_ids' wajib diisi."}), 400

        results: list[dict[str, Any]] = []
        sdk_map = _active_sdk_map_for_endpoints()
        for cid_raw in raw_ids:
            try:
                cid = int(cid_raw)
            except (TypeError, ValueError):
                results.append({"ok": False, "candidate_id": cid_raw, "error": "ID kandidat tidak valid."})
                continue
            if reject:
                reason = str(payload.get("reason") or "Ditolak secara eksplisit oleh pengguna.")
                learning_db.update_candidate_status(cid, status="rejected", rejection_reason=reason)
                learning_db.log_event("candidate_rejected", f"Kandidat #{cid} ditolak user: {reason}")
                results.append({"ok": True, "candidate_id": cid, "promoted": False, "status": "rejected"})
            else:
                results.append(
                    self_learner.promote_candidate(
                        candidate_id=cid,
                        confirm=confirm,
                        active_sdk_versions=sdk_map,
                        allow_duplicate=allow_duplicate,
                    )
                )

        if len(results) == 1:
            r0 = results[0]
            return jsonify({"status": "ok" if r0.get("ok") else "rejected", **r0}), (200 if r0.get("ok") else 422)
        all_ok = all(r.get("ok") for r in results)
        return jsonify({"status": "ok" if all_ok else "partial", "results": results}), (200 if all_ok else 207)

    @app.get("/pending")
    def pending_endpoint() -> Any:
        status_filter = request.args.get("status", "pending").strip().lower()
        limit = min(max(int(request.args.get("limit", 50)), 1), 200)
        if status_filter == "all":
            candidates = learning_db.list_candidates(status=None, limit=limit)
        else:
            candidates = learning_db.list_candidates(status=status_filter, limit=limit)
        quarantined = learning_db.list_candidates(status="quarantined", limit=20)
        teach_queue = active_learner.get_teach_queue(limit=15)
        return jsonify(
            {
                "status": "ok",
                "pending": candidates,
                "quarantined": quarantined,
                "active_learning_queue": teach_queue,
                "total_pending": len(candidates),
            }
        )

    @app.route("/brain-mode", methods=["GET", "POST"])
    def brain_mode_endpoint() -> Any:
        recommended_open_weight = [
            {"backend": "ollama", "model": "qwen2.5-coder:1.5b", "ram": "4-8 GB RAM (CPU ramah)"},
            {"backend": "ollama", "model": "qwen2.5-coder:7b", "ram": "12-16 GB RAM / GPU 8 GB"},
            {"backend": "ollama", "model": "deepseek-coder-v2:16b-lite-instruct-q4_0", "ram": "16+ GB RAM"},
            {"backend": "llama_cpp", "model": "qwen2.5-coder-7b-instruct-q4_k_m.gguf", "ram": "8-12 GB RAM (llama-server)"},
        ]
        if request.method == "GET":
            return jsonify(
                {
                    "status": "ok",
                    **brain_registry.get_status(),
                    "recommended_open_weight_models": recommended_open_weight,
                }
            )

        payload = request.get_json(silent=True) or {}
        new_mode = str(payload.get("mode") or "").strip().lower()
        res = brain_registry.set_mode(
            mode=new_mode,
            local_llm_backend=payload.get("backend") or payload.get("local_llm_backend"),
            local_llm_model=payload.get("model") or payload.get("local_llm_model"),
            local_llm_url=payload.get("url") or payload.get("local_llm_url"),
        )
        if not res.get("ok"):
            return jsonify({"status": "error", **res}), 400
        learning_db.log_event(
            event_type="brain_mode_changed",
            summary=f"Brain mode diubah ke '{res['mode']}' (uses_pretrained_model={res['uses_pretrained_model']}).",
            details=res.get("local_llm"),
        )
        return jsonify({"status": "ok", **res, "recommended_open_weight_models": recommended_open_weight})

    @app.get("/learning-report")
    def learning_report_endpoint() -> Any:
        days = min(max(int(request.args.get("days", 7)), 1), 365)
        rep = learning_scheduler.generate_learning_report(days=days)
        return jsonify({"status": "ok", **rep})

    @app.get("/versions")
    def get_versions() -> Any:
        report = version_tracker.get_versions_report()
        return jsonify({"status": "ok", **report})

    @app.get("/pc-index/status")
    def pc_index_status() -> Any:
        return jsonify({"status": "ok", **pc_indexer.get_overview()})

    @app.post("/pc-index/scan")
    def pc_index_scan() -> Any:
        payload = request.get_json(silent=True) or {}
        background = bool(payload.get("background", False))
        extra_ws = payload.get("workspace_path") or payload.get("workspacePath")
        if background:
            started_bg = pc_indexer.start_background_scan(extra_workspace=extra_ws)
            return jsonify({"status": "ok", "started": started_bg, **pc_indexer.get_overview()})
        res = pc_indexer.scan_all(extra_workspace=extra_ws)
        return jsonify({"status": "ok", **res, "overview": pc_indexer.get_overview()})

    @app.get("/pc-index/search")
    def pc_index_search() -> Any:
        q = request.args.get("q", "").strip()
        cat = request.args.get("category", "").strip() or None
        limit = min(max(int(request.args.get("limit", 15)), 1), 50)
        hits = pc_indexer.search(query=q, category=cat, limit=limit)
        return jsonify({"status": "ok", "query": q, "category": cat, "count": len(hits), "results": hits})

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
                        "POST /sync/pull-remote",
                        "GET /pc-index/status",
                        "POST /pc-index/scan",
                        "GET /pc-index/search",
                        "GET /versions",
                        "GET /whatsnew",
                        "POST /feedback",
                        "GET/POST /eval",
                        "GET /metrics",
                        "POST /promote",
                        "GET /pending",
                        "GET/POST /brain-mode",
                        "GET /learning-report",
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
    import threading

    host = os.environ.get("ULA_HOST", "127.0.0.1")
    port = int(os.environ.get("ULA_PORT", "5000"))
    flask_app = create_app()
    ula_ctx = flask_app.extensions["ula"]

    def _startup_maintenance() -> None:
        try:
            ula_ctx["brain"].auto_prune()
            ula_ctx["online_docs"].prune_expired_cache()
            ula_ctx["learning_db"].prune_old_records(vacuum=False)
            ula_ctx["db"].checkpoint_wal(truncate=True)
        except Exception:
            pass

    threading.Thread(target=_startup_maintenance, daemon=True, name="ula-maintenance").start()
    # Mulai pemindaian inkremental data lokal PC di latar belakang (non-blocking, 100% offline & aman)
    ula_ctx["pc_indexer"].start_background_scan()
    try:
        from waitress import serve as waitress_serve

        print(
            f"[Universal Local Coding Assistant] Backend berjalan lokal (Waitress WSGI) di http://{host}:{port}",
            flush=True,
        )
        waitress_serve(flask_app, host=host, port=port, threads=8, channel_timeout=180)
    except ImportError:
        print(
            f"[Universal Local Coding Assistant] Backend berjalan lokal (Flask fallback) di http://{host}:{port}",
            flush=True,
        )
        flask_app.run(host=host, port=port, debug=False, threaded=True)
