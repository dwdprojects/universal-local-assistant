"""Blueprint inti: /health, /chat, /execute, /languages, /templates, /generate, /providers, /system."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, request
from jinja2 import TemplateNotFound

from native_bridge import get_native_engine_info, scan_workspace_symbols, search_workspace_code
from remote_llm_client import probe_local_llm_providers
from routes import get_ula

core_bp = Blueprint("ula_core", __name__)


@core_bp.get("/health")
def health() -> Any:
    ula = get_ula()
    stats = ula["db"].get_stats()
    threshold = float(request.args.get("threshold_mb", 200.0))
    brain_stats = ula["brain"].get_cache_stats(threshold_mb=threshold)
    nlp = ula["nlp"]
    kb = ula["kb"]
    brain_registry = ula["brain_registry"]
    return jsonify(
        {
            "status": "OK",
            "service": "Universal Local Coding Assistant",
            "offline_mode": True,
            "external_ai_calls": False,
            "auth_enabled": bool(ula.get("auth_enabled", False)),
            "uptime_seconds": round(time.time() - float(ula.get("started_at", time.time())), 2),
            "nlp": {
                "model_trained": nlp.is_trained,
                "trained_samples": nlp.trained_sample_count,
            },
            "knowledge_base": {
                "languages_count": len(kb.get_languages()),
                "entries_count": len(kb.get_all_entries()),
                "verified_entries_count": ula["learning_scheduler"].count_verified_entries(),
                "templates_count": len(ula["templates"].list_templates()),
            },
            "local_index": stats,
            "accuracy_engine": {
                "brain_mode": brain_registry.mode,
                "from_scratch_isolated": brain_registry.check_from_scratch_isolation()["isolated"]
                if brain_registry.mode == "from_scratch"
                else False,
                "pending_candidates": len(ula["learning_db"].list_candidates(status="pending", limit=200)),
            },
            "brain": {
                "brain_dir": brain_stats["brain_dir"],
                "sessions_count": brain_stats["sessions_count"],
                "media_files_count": brain_stats["media_files_count"],
                "cache_mb": brain_stats["cache_mb"],
                "exceeds_threshold": brain_stats["exceeds_threshold"],
                "ocr_available": ula["image_analyzer"].is_ocr_available(),
            },
            "browser_agent": ula["browser_agent"].get_capabilities(),
            "native_engine": get_native_engine_info(),
        }
    )


@core_bp.post("/workspace/search")
def workspace_search() -> Any:
    """Pencarian kode & simbol lintas file workspace berkecepatan native Rust (fallback Python)."""
    payload = request.get_json(silent=True) or {}
    ws_path = str(payload.get("workspace_path") or payload.get("workspacePath") or "").strip()
    query = str(payload.get("query") or "").strip()
    max_hits = max(1, min(int(payload.get("max_hits") or 10), 30))
    if not ws_path or not Path(ws_path).is_dir():
        return jsonify({"status": "error", "error": "Folder workspace tidak ditemukan."}), 400
    t0 = time.perf_counter()
    if query:
        hits = search_workspace_code(ws_path, query, max_hits=max_hits)
        return jsonify(
            {
                "status": "ok",
                "mode": "code_search",
                "engine": get_native_engine_info()["backend"],
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "hits": hits,
            }
        )
    symbols = scan_workspace_symbols(ws_path, max_symbols=max(10, min(int(payload.get("max_symbols") or 80), 300)))
    return jsonify(
        {
            "status": "ok",
            "mode": "symbols",
            "engine": get_native_engine_info()["backend"],
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "symbols": symbols,
        }
    )


@core_bp.post("/chat")
def chat() -> Any:
    ula = get_ula()
    nlp = ula["nlp"]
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

    result = ula["chat_orchestrator"].build_response(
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


@core_bp.get("/providers/local")
def local_providers_endpoint() -> Any:
    ollama_url = str(request.args.get("ollama_url") or "http://127.0.0.1:11434")
    custom_url = str(request.args.get("custom_url") or "")
    providers = probe_local_llm_providers(ollama_url=ollama_url, custom_base_url=custom_url)
    return jsonify({"status": "ok", "providers": providers})


@core_bp.get("/system/specs")
def system_specs_endpoint() -> Any:
    ula = get_ula()
    ollama_url = request.args.get("ollama_url")
    report = ula["sys_profiler"].get_full_report(ollama_url=ollama_url)
    return jsonify({"status": "ok", **report})


@core_bp.post("/execute")
def execute() -> Any:
    ula = get_ula()
    executor = ula["executor"]
    nlp = ula["nlp"]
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
    return (
        jsonify(
            {
                "status": "ok" if exec_res.success else "blocked" if not exec_res.allowed else "error",
                **exec_res.to_dict(),
            }
        ),
        http_status,
    )


@core_bp.get("/languages")
def list_languages() -> Any:
    ula = get_ula()
    kb = ula["kb"]
    templates = ula["templates"]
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


@core_bp.get("/templates")
def list_templates_endpoint() -> Any:
    ula = get_ula()
    language = request.args.get("language")
    items = ula["templates"].list_templates(language=language)
    return jsonify({"status": "ok", "templates": items, "total": len(items)})


@core_bp.post("/generate")
def generate_snippet() -> Any:
    ula = get_ula()
    payload = request.get_json(silent=True) or {}
    tmpl_name = str(payload.get("template", "")).strip()
    language = payload.get("language")
    variables = payload.get("variables") or {}
    if not tmpl_name:
        return jsonify({"status": "error", "error": "Field 'template' wajib diisi."}), 400
    try:
        rendered = ula["templates"].render(tmpl_name, variables=variables, language=language)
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

