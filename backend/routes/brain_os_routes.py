"""Blueprint memori sesi Brain, navigasi OS lintas platform, dan Local PC Index."""

from __future__ import annotations

from typing import Any

from flask import Blueprint, jsonify, request

from routes import get_ula

brain_os_bp = Blueprint("ula_brain_os", __name__)


@brain_os_bp.get("/brain/stats")
def brain_stats_endpoint() -> Any:
    ula = get_ula()
    threshold = float(request.args.get("threshold_mb", 200.0))
    stats = ula["brain"].get_cache_stats(threshold_mb=threshold)
    return jsonify(
        {
            "status": "ok",
            "ocr_available": ula["image_analyzer"].is_ocr_available(),
            **stats,
        }
    )


@brain_os_bp.get("/brain/sessions")
def brain_list_sessions() -> Any:
    return jsonify({"status": "ok", "sessions": get_ula()["brain"].list_sessions()})


@brain_os_bp.get("/brain/sessions/<session_id>")
def brain_get_session(session_id: str) -> Any:
    return jsonify({"status": "ok", "session": get_ula()["brain"].load_session(session_id)})


@brain_os_bp.delete("/brain/sessions/<session_id>")
def brain_delete_session(session_id: str) -> Any:
    deleted = get_ula()["brain"].delete_session(session_id)
    return jsonify({"status": "ok" if deleted else "not_found", "deleted": deleted})


@brain_os_bp.post("/brain/clear")
def brain_clear_cache() -> Any:
    ula = get_ula()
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
    res = ula["brain"].clear_cache(scope=scope, keep_session_id=keep_session)
    return jsonify(res)


@brain_os_bp.post("/brain/maintenance")
def brain_run_maintenance() -> Any:
    ula = get_ula()
    payload = request.get_json(silent=True) or {}
    keep_session = payload.get("keep_session_id")
    vacuum = bool(payload.get("vacuum", False))
    brain_res = ula["brain"].auto_prune(keep_session_id=keep_session)
    web_removed = ula["online_docs"].prune_expired_cache()
    db_prune = ula["learning_db"].prune_old_records(vacuum=vacuum)
    idx_wal = ula["db"].checkpoint_wal(truncate=True)
    return jsonify(
        {
            "status": "ok",
            "brain_prune": brain_res,
            "web_cache_removed": web_removed,
            "learning_db_prune": db_prune,
            "index_db_wal": idx_wal,
        }
    )


@brain_os_bp.post("/brain/record-accept")
def brain_record_accept() -> Any:
    ula = get_ula()
    payload = request.get_json(silent=True) or {}
    session_id = str(payload.get("session_id") or "default")
    file_path = str(payload.get("file_path") or "").strip()
    mode = str(payload.get("mode") or "modify")
    if not file_path:
        return jsonify({"status": "error", "error": "file_path wajib diisi."}), 400
    updated = ula["brain"].record_accepted_file(session_id, file_path, mode)
    return jsonify({"status": "ok", "accepted_count": len(updated.get("accepted_files", []))})


@brain_os_bp.get("/os/info")
def os_info_endpoint() -> Any:
    ula = get_ula()
    sid = request.args.get("session_id", "default")
    mem = ula["brain"].get_session_memory_summary(sid)
    return jsonify({"status": "ok", "current_dir": mem.get("current_dir"), **ula["os_nav"].get_os_info()})


@brain_os_bp.post("/os/browse")
def os_browse_endpoint() -> Any:
    ula = get_ula()
    brain = ula["brain"]
    os_nav = ula["os_nav"]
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
        scan_res = ula["sdk_scanner"].scan_workspace(resolved, max_files=60)
        ula["doc_indexer"].index_directory(
            resolved,
            language=(info.get("current_project") or {}).get("language", "general"),
            source_name=f"RefProject:{resolved.name}",
        )
        ula["doc_indexer"].rebuild_search_index()
        ula["hybrid_retriever"].rebuild()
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


@brain_os_bp.post("/os/read")
def os_read_endpoint() -> Any:
    ula = get_ula()
    payload = request.get_json(silent=True) or {}
    raw_path = str(payload.get("path") or "").strip()
    sid = str(payload.get("session_id") or "default")
    ws_path = payload.get("workspacePath") or payload.get("workspace_path")
    mem = ula["brain"].get_session_memory_summary(sid)
    resolved = ula["os_nav"].resolve_path(raw_path, current_dir=mem.get("current_dir"), workspace_path=ws_path)
    if not resolved:
        return jsonify({"status": "error", "error": f"File '{raw_path}' tidak ditemukan."}), 404
    res = ula["os_nav"].read_file_safe(resolved)
    return jsonify({"status": "ok" if res.get("ok") else "error", **res}), (200 if res.get("ok") else 400)


@brain_os_bp.get("/pc-index/status")
def pc_index_status() -> Any:
    return jsonify({"status": "ok", **get_ula()["pc_indexer"].get_overview()})


@brain_os_bp.post("/pc-index/scan")
def pc_index_scan() -> Any:
    pc_indexer = get_ula()["pc_indexer"]
    payload = request.get_json(silent=True) or {}
    background = bool(payload.get("background", False))
    extra_ws = payload.get("workspace_path") or payload.get("workspacePath")
    if background:
        started_bg = pc_indexer.start_background_scan(extra_workspace=extra_ws)
        return jsonify({"status": "ok", "started": started_bg, **pc_indexer.get_overview()})
    res = pc_indexer.scan_all(extra_workspace=extra_ws)
    return jsonify({"status": "ok", **res, "overview": pc_indexer.get_overview()})


@brain_os_bp.get("/pc-index/search")
def pc_index_search() -> Any:
    pc_indexer = get_ula()["pc_indexer"]
    q = request.args.get("q", "").strip()
    cat = request.args.get("category", "").strip() or None
    limit = min(max(int(request.args.get("limit", 15)), 1), 50)
    hits = pc_indexer.search(query=q, category=cat, limit=limit)
    return jsonify({"status": "ok", "query": q, "category": cat, "count": len(hits), "results": hits})

