"""Backend HTTP Server (Flask + Waitress WSGI) untuk Universal Local Coding Assistant.

File ini berperan sebagai **composition root** tipis (~215 baris):
- Menginisialisasi komponen inti lokal (KB, NLP, SQLite, Brain, Local PC Indexer, Agents, Accuracy Engine).
- Mengaktifkan CORS lokal dan proteksi token `X-ULA-Token` (opsional via env `ULA_API_TOKEN`).
- Mendaftarkan seluruh Flask Blueprint dari `backend/routes/` dan orkestrator `backend/services/`.
- Menjalankan Waitress WSGI (lintas OS) dengan fallback Flask dev server dan startup maintenance.
"""

from __future__ import annotations

import atexit
import hmac
import os
import threading
import time
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request
from flask_cors import CORS

from accuracy import ConfidenceCalibrator, EvidenceGrounder, HybridRetriever
from accuracy.context_resolver import ConversationContextResolver
from brain import BrainProviderRegistry, FromScratchProvider
from brain_manager import BrainManager
from browser_agent import LocalBrowserAgent
from coding_agent import AutonomousCodingAgent
from db_manager import IndexDatabase
from doc_indexer import DocIndexer
from error_analyzer import MobileErrorAnalyzer
from eval import EvaluationRunner, RegressionGate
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
from local_llm_client import LocalOllamaClient
from local_pc_indexer import LocalPCIndexer
from nlp_engine import NLPEngine
from online_docs import OnlineDocsFetcher
from os_navigator import OSNavigator
from package_scanner import PackageScanner
from remote_llm_client import OpenAICompatibleLLMClient
from routes import register_all_blueprints
from sdk_scanner import SDKScanner
from services import ChatOrchestrator
from system_profiler import SystemProfiler
from task_executor import TaskExecutor
from template_engine import TemplateEngine
from verification import CodeVerifier, FactVerifier
from version_tracker import VersionTracker

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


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

    # CORS dibatasi hanya untuk origin VS Code webview dan localhost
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
    active_topics_export = (
        effective_data_dir / "active_learning_topics.json"
        if db_path
        else (BASE_DIR / "eval" / "active_learning_topics.json")
    )
    active_learner = ActiveLearner(learning_db, topics_export_path=active_topics_export)
    learning_scheduler = LearningScheduler(
        kb=kb,
        log_db=learning_db,
        learner=self_learner,
        eval_runner=eval_runner,
        active_learner=active_learner,
    )

    ula_ctx: dict[str, Any] = {
        "base_dir": BASE_DIR,
        "started_at": started_at,
        "auth_enabled": bool(effective_token),
        "hw_inference_profile": hw_inference_profile,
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
    ula_ctx["chat_orchestrator"] = ChatOrchestrator(ula_ctx)
    app.extensions["ula"] = ula_ctx

    atexit.register(doc_indexer.stop_watching)
    register_all_blueprints(app)
    return app


if __name__ == "__main__":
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
