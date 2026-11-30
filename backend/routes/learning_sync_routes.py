"""Blueprint Self-Learning, Sync Pengetahuan, Evaluasi Akurasi, & Versi SDK."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, request

from learning.dataset_exporter import export_finetune_dataset
from learning.url_learner import learn_from_url
from routes import get_ula

learning_sync_bp = Blueprint("ula_learning_sync", __name__)


def _active_sdk_map(ula: dict[str, Any]) -> dict[str, str]:
    return {
        lk: str(v.get("version") or "")
        for lk, v in ula["version_tracker"].get_stored_versions().items()
        if v.get("version")
    }


@learning_sync_bp.post("/learn")
def learn() -> Any:
    ula = get_ula()
    kb = ula["kb"]
    nlp = ula["nlp"]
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
    ula["hybrid_retriever"].rebuild()
    train_info = nlp.train()

    return (
        jsonify(
            {
                "status": "ok",
                "message": f"Pengetahuan baru berhasil disimpan (ID: {entry['id']}) dan model NLP telah di-retrain.",
                "entry": entry,
                "retrain": train_info,
            }
        ),
        201,
    )


@learning_sync_bp.post("/learn/url")
def learn_url_endpoint() -> Any:
    """Mempelajari halaman dokumentasi publik dari URL lalu menyimpannya permanen ke KB offline."""
    ula = get_ula()
    payload = request.get_json(silent=True) or {}
    url = str(payload.get("url") or "").strip()
    if not url:
        return jsonify({"status": "error", "error": "Field 'url' wajib diisi."}), 400
    res = learn_from_url(
        url=url,
        online_docs=ula["online_docs"],
        kb=ula["kb"],
        retriever=ula["hybrid_retriever"],
        nlp=ula["nlp"],
        language=str(payload.get("language") or ""),
        topic_hint=str(payload.get("topic") or payload.get("topic_hint") or ""),
        user_note=str(payload.get("note") or payload.get("user_note") or ""),
    )
    if not res.get("ok"):
        status_code = 403 if res.get("blocked") else 400
        return jsonify({"status": "error", **res}), status_code
    return jsonify({"status": "ok", **res}), 201


@learning_sync_bp.post("/active-learning/export")
def export_active_learning_endpoint() -> Any:
    """Mengekspor topik abstain/thumbs-down ke `eval/active_learning_topics.json` untuk GitHub Actions Harvester."""
    ula = get_ula()
    payload = request.get_json(silent=True) or {}
    limit = min(max(int(payload.get("limit", 20)), 1), 50)
    res = ula["active_learner"].export_active_topics(limit=limit)
    return jsonify({"status": "ok" if res.get("ok") else "error", **res}), (200 if res.get("ok") else 500)


@learning_sync_bp.post("/learning/export-dataset")
def export_finetune_dataset_endpoint() -> Any:
    """Mengekspor seluruh KB terverifikasi (+ shard bahasa) ke dataset JSONL siap LoRA/GGUF + Ollama Modelfile."""
    ula = get_ula()
    payload = request.get_json(silent=True) or {}
    fmt = str(payload.get("format") or "chatml").strip().lower()
    raw_langs = payload.get("languages")
    langs = [str(x).strip().lower() for x in raw_langs] if isinstance(raw_langs, list) else None
    verified_only = bool(payload.get("verified_only", True))
    out_dir = Path(ula["db"].db_path).parent / "finetune"
    res = export_finetune_dataset(
        kb=ula["kb"],
        templates=ula["templates"],
        output_path=out_dir / f"ula_{fmt}.jsonl",
        fmt=fmt,
        verified_only=verified_only,
        languages=langs,
        write_modelfile=True,
    )
    return jsonify({"status": "ok" if res.get("ok") else "error", **res}), (200 if res.get("ok") else 400)


@learning_sync_bp.post("/sync")
def sync_knowledge() -> Any:
    ula = get_ula()
    payload = request.get_json(silent=True) or {}
    force = bool(payload.get("force", False))
    workspace_path = payload.get("workspacePath") or payload.get("workspace_path")
    custom_sdk_paths = payload.get("custom_sdk_paths") or {}
    version_overrides = payload.get("version_overrides") or {}
    target_languages = payload.get("languages")
    include_packages = bool(payload.get("include_packages", True))

    ula["kb"].load()
    ula["nlp"].train()
    ula["templates"].discover()

    report = ula["version_tracker"].sync(
        force=force,
        workspace_path=workspace_path,
        custom_sdk_paths=custom_sdk_paths,
        version_overrides=version_overrides,
        target_languages=target_languages,
        include_packages=include_packages,
    )
    ula["hybrid_retriever"].rebuild()

    changed_versions = {
        item["language"]: str(item.get("new_version") or item.get("version") or "")
        for item in (report.get("synced_languages") or [])
        if item.get("version_changed") and (item.get("new_version") or item.get("version"))
    }
    if changed_versions:
        report["learning_sync"] = ula["learning_scheduler"].on_sdk_versions_changed(
            changed_versions=changed_versions,
            all_active_sdk_versions=_active_sdk_map(ula),
        )
    return jsonify(report)


@learning_sync_bp.post("/sync/pull-remote")
def sync_pull_remote() -> Any:
    """Menarik pengetahuan terverifikasi terbaru dari GitHub Actions & merge non-destruktif."""
    ula = get_ula()
    payload = request.get_json(silent=True) or {}
    remote = str(payload.get("remote") or "origin").strip()
    branch = str(payload.get("branch") or "main").strip()
    res = ula["remote_syncer"].pull_from_github(remote=remote, branch=branch)
    if not res.get("ok"):
        return jsonify({"status": "error", **res}), 502

    reindexed_docs = 0
    retrain_info = None
    if res.get("added_count", 0) > 0 or res.get("updated_count", 0) > 0 or res.get("added_languages"):
        reindexed_docs = ula["hybrid_retriever"].rebuild()
        retrain_info = ula["nlp"].train()
        ula["learning_db"].log_event(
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


@learning_sync_bp.post("/feedback")
def submit_feedback_endpoint() -> Any:
    ula = get_ula()
    payload = request.get_json(silent=True) or {}
    action = str(payload.get("action") or payload.get("rating") or "").strip().lower()
    interaction_id = payload.get("interaction_id")
    if interaction_id is not None:
        try:
            interaction_id = int(interaction_id)
        except (TypeError, ValueError):
            interaction_id = None
    res = ula["feedback_manager"].submit_feedback(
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
        active_sdk_versions=_active_sdk_map(ula),
    )
    if res.get("ok") and action == "down":
        try:
            ula["active_learner"].export_active_topics()
        except Exception:
            pass
    return jsonify({"status": "ok" if res.get("ok") else "error", **res}), (200 if res.get("ok") else 400)


@learning_sync_bp.route("/eval", methods=["GET", "POST"])
def eval_endpoint() -> Any:
    ula = get_ula()
    if request.method == "GET":
        hist = ula["learning_db"].get_eval_history(limit=20)
        latest = hist[0] if hist else None
        return jsonify({"status": "ok", "latest": latest, "history": hist})

    payload = request.get_json(silent=True) or {}
    language_filter = payload.get("language")
    fit_calibrator = bool(payload.get("fit_calibrator", False))
    notes = str(payload.get("notes") or "Evaluation via POST /eval")
    report = ula["learning_scheduler"].run_evaluation(
        language_filter=str(language_filter).strip().lower() if language_filter else None,
        active_sdk_versions=_active_sdk_map(ula),
        fit_calibrator=fit_calibrator,
        notes=notes,
    )
    return jsonify({"status": "ok" if report.get("ok") else "error", **report}), (200 if report.get("ok") else 500)


@learning_sync_bp.get("/metrics")
def metrics_endpoint() -> Any:
    ula = get_ula()
    learning_db = ula["learning_db"]
    kb = ula["kb"]
    hist = learning_db.get_eval_history(limit=25)
    run_if_empty = request.args.get("run_if_empty", "1") != "0"
    latest = hist[0] if hist else None
    if latest is None and run_if_empty:
        report = ula["learning_scheduler"].run_evaluation(
            active_sdk_versions=_active_sdk_map(ula),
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
            "brain_mode": ula["brain_registry"].mode,
            "verified_entries_count": ula["learning_scheduler"].count_verified_entries(),
            "total_entries_count": len(kb.get_all_entries()),
            "stale_entries_count": stale_count,
            "pending_candidates_count": pending_count,
            "quarantined_candidates_count": quarantined_count,
            "latest_eval": latest,
            "eval_history": hist,
            "interaction_stats": inter_stats,
        }
    )


@learning_sync_bp.post("/promote")
def promote_endpoint() -> Any:
    ula = get_ula()
    learning_db = ula["learning_db"]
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
    sdk_map = _active_sdk_map(ula)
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
                ula["self_learner"].promote_candidate(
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


@learning_sync_bp.get("/pending")
def pending_endpoint() -> Any:
    ula = get_ula()
    learning_db = ula["learning_db"]
    status_filter = request.args.get("status", "pending").strip().lower()
    limit = min(max(int(request.args.get("limit", 50)), 1), 200)
    if status_filter == "all":
        candidates = learning_db.list_candidates(status=None, limit=limit)
    else:
        candidates = learning_db.list_candidates(status=status_filter, limit=limit)
    quarantined = learning_db.list_candidates(status="quarantined", limit=20)
    teach_queue = ula["active_learner"].get_teach_queue(limit=15)
    return jsonify(
        {
            "status": "ok",
            "pending": candidates,
            "quarantined": quarantined,
            "active_learning_queue": teach_queue,
            "total_pending": len(candidates),
        }
    )


@learning_sync_bp.route("/brain-mode", methods=["GET", "POST"])
def brain_mode_endpoint() -> Any:
    ula = get_ula()
    brain_registry = ula["brain_registry"]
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
    ula["learning_db"].log_event(
        event_type="brain_mode_changed",
        summary=f"Brain mode diubah ke '{res['mode']}' (uses_pretrained_model={res['uses_pretrained_model']}).",
        details=res.get("local_llm"),
    )
    return jsonify({"status": "ok", **res, "recommended_open_weight_models": recommended_open_weight})


@learning_sync_bp.get("/learning-report")
def learning_report_endpoint() -> Any:
    days = min(max(int(request.args.get("days", 7)), 1), 365)
    rep = get_ula()["learning_scheduler"].generate_learning_report(days=days)
    return jsonify({"status": "ok", **rep})


@learning_sync_bp.get("/versions")
def get_versions() -> Any:
    report = get_ula()["version_tracker"].get_versions_report()
    return jsonify({"status": "ok", **report})


@learning_sync_bp.get("/whatsnew")
def whats_new() -> Any:
    language = request.args.get("language")
    limit = min(max(int(request.args.get("limit", 30)), 1), 100)
    report = get_ula()["version_tracker"].get_whats_new(language=language, limit=limit)
    return jsonify({"status": "ok", **report})

