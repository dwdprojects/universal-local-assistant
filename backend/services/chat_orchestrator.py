"""Orkestrator utama pipeline `/chat` untuk Universal Local Coding Assistant (thin coordinator)."""

from __future__ import annotations

import time
from typing import Any

from browser_agent import detect_recordings_query, extract_browser_task, redact_credentials
from coding_agent import detect_agent_task
from services.chat_file_handlers import try_handle_file_snippet_error_media
from services.chat_llm_finalizer import finalize_and_record
from services.chat_local_handlers import (
    ingest_uploaded_images,
    try_handle_learning_status_query,
    try_handle_memory_query,
    try_handle_os_and_pc_query,
)
from services.chat_mention_resolver import resolve_attached_and_mentions
from services.chat_tool_dispatchers import try_dispatch_deterministic_tools
from services.proposal_builder import build_proposed_change


class ChatOrchestrator:
    """Mengorkestrasi alur chat dari handler deterministik lokal hingga Accuracy Engine & Local LLM."""

    def __init__(self, ula: dict[str, Any]) -> None:
        self.ula = ula

    def build_response(
        self,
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
        ula = self.ula
        req_started = time.monotonic()
        norm_mode = (
            engine_mode
            if engine_mode in ("auto", "classic", "hybrid_llm", "external_llm", "compare")
            else "classic"
        )
        brain = ula["brain"]
        nlp = ula["nlp"]
        kb = ula["kb"]
        db = ula["db"]
        version_tracker = ula["version_tracker"]
        context_resolver = ula["context_resolver"]
        hybrid_retriever = ula["hybrid_retriever"]
        brain_registry = ula["brain_registry"]
        from_scratch_provider = ula["from_scratch_provider"]
        hw_inference_profile = ula["hw_inference_profile"]

        sid = brain.sanitize_session_id(session_id)
        session_mem = brain.get_session_memory_summary(sid)
        safe_message_for_memory = redact_credentials(message)
        msg_l = (message or "").lower()

        # 1. Simpan & analisis gambar unggahan lokal (dengan Vision Cache < 5 ms bila dikenal)
        saved_images, image_analyses, ocr_chunks, raw_images_b64 = ingest_uploaded_images(
            ula=ula,
            sid=sid,
            images=images,
        )

        # 2a. Pertanyaan memori konteks sesi (`brain`)
        mem_resp = try_handle_memory_query(
            ula=ula,
            sid=sid,
            message=message,
            session_mem=session_mem,
            saved_images=saved_images,
            cache_threshold_mb=cache_threshold_mb,
        )
        if mem_resp is not None:
            return mem_resp

        # 2a-bis. Pertanyaan hasil/riwayat belajar mandiri AI
        learn_status_resp = try_handle_learning_status_query(
            ula=ula,
            sid=sid,
            message=message,
            safe_message_for_memory=safe_message_for_memory,
            saved_images=saved_images,
            cache_threshold_mb=cache_threshold_mb,
            norm_mode=norm_mode,
            online_docs_enabled=online_docs_enabled,
            ollama_model=ollama_model,
            req_started=req_started,
        )
        if learn_status_resp is not None:
            return learn_status_resp

        # 2b-2c. Navigasi OS, cek spek laptop, & Local PC Indexer (SQLite FTS5)
        browser_task_pre = extract_browser_task(message)
        recordings_query_pre = detect_recordings_query(message)
        agent_task_pre = detect_agent_task(message)
        os_pc_resp = try_handle_os_and_pc_query(
            ula=ula,
            sid=sid,
            message=message,
            context=context,
            session_mem=session_mem,
            saved_images=saved_images,
            cache_threshold_mb=cache_threshold_mb,
            norm_mode=norm_mode,
            online_docs_enabled=online_docs_enabled,
            ollama_model=ollama_model,
            ollama_url=ollama_url,
            req_started=req_started,
            browser_task_pre=browser_task_pre,
            recordings_query_pre=recordings_query_pre,
            agent_task_pre=agent_task_pre,
        )
        if os_pc_resp is not None:
            return os_pc_resp

        # 3. Resolve lampiran file, @file/@image lokal, potongan terpilih (Ctrl+L), & fallback memori Brain
        m_ctx = resolve_attached_and_mentions(
            ula=ula,
            message=message,
            context=context,
            session_mem=session_mem,
            saved_images=saved_images,
            image_analyses=image_analyses,
            ocr_chunks=ocr_chunks,
            raw_images_b64=raw_images_b64,
        )
        effective_query = f"{message}\n{' '.join(ocr_chunks)}".strip() if ocr_chunks else message
        analysis = nlp.analyze(
            text=effective_query or "analisis gambar",
            context=m_ctx["effective_context"],
            override_language=override_language,
        )
        if analysis.language == "unknown" and session_mem["last_language"]:
            analysis.language = session_mem["last_language"]
            analysis.language_source = "brain_memory"
            analysis.language_confidence = 0.72

        req_ctx: dict[str, Any] = {
            "message": message,
            "msg_l": msg_l,
            "safe_message_for_memory": safe_message_for_memory,
            "effective_query": effective_query,
            "sid": sid,
            "context": context,
            "norm_mode": norm_mode,
            "online_docs_enabled": online_docs_enabled,
            "ollama_model": ollama_model,
            "ollama_url": ollama_url,
            "browser_headless": browser_headless,
            "external_llm_url": external_llm_url,
            "external_llm_model": external_llm_model,
            "external_llm_api_key": external_llm_api_key,
            "cache_threshold_mb": cache_threshold_mb,
            "req_started": req_started,
            "analysis": analysis,
            "session_mem": session_mem,
            "saved_images": saved_images,
            "image_analyses": image_analyses,
            "ocr_chunks": ocr_chunks,
            "raw_images_b64": raw_images_b64,
            "browser_task_pre": browser_task_pre,
            "recordings_query_pre": recordings_query_pre,
            "agent_task_pre": agent_task_pre,
            **m_ctx,
        }

        # 4. Tool deterministik lokal (Utilitas, Casual Chat, Browser/Coding Agent, Scaffolder, File Creator)
        tool_hit = try_dispatch_deterministic_tools(ula=ula, ctx=req_ctx)
        if tool_hit is not None:
            resp_dict, err_hit = tool_hit
            return finalize_and_record(ula=ula, resp_dict=resp_dict, req_ctx=req_ctx, error_hit=err_hit)

        # 5. Handler potongan Ctrl+L, Error Analyzer, @mention hilang, inspeksi/edit file, HTML5, & gambar
        file_hit = try_handle_file_snippet_error_media(ula=ula, ctx=req_ctx)
        if file_hit is not None:
            resp_dict, err_hit = file_hit
            return finalize_and_record(ula=ula, resp_dict=resp_dict, req_ctx=req_ctx, error_hit=err_hit)

        # 6. Jalur Utama Accuracy Engine: Multi-Turn Context -> Hybrid Retrieval -> Grounding/Abstain -> Verification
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
            language_source=analysis.language_source,
        )

        # Siapkan konteks RAG dari bukti KB/SDK teratas (termasuk hasil belajar GitHub Actions)
        # agar tetap dikirim ke Ollama pada mode Auto AI / Hybrid walau Classic abstain!
        kb_rag_blocks: list[str] = []
        kb_rag_sources: list[dict[str, Any]] = []
        for ev_idx, ev in enumerate(evidence_list[:3], start=1):
            if ev.score < 0.14:
                continue
            ver_tag = f" [SDK v{ev.sdk_version}]" if ev.sdk_version else ""
            block_lines = [
                f"[KB-{ev_idx}] {ev.source_label}{ver_tag} (bahasa={ev.language}, skor={ev.score:.2f}):",
                (ev.answer or "").strip()[:460],
            ]
            ev_code = (ev.code_snippet or "").strip()
            if not ev_code and ev.code_template:
                try:
                    ev_code = ula["templates"].render(ev.code_template, analysis.extracted_vars).strip()
                except Exception:
                    ev_code = ""
            if ev_code:
                block_lines.append(f"Contoh kode terverifikasi:\n```{ev.language}\n{ev_code[:600]}\n```")
            kb_rag_blocks.append("\n".join(block_lines))
            kb_rag_sources.append(
                {
                    "type": ev.source_type,
                    "evidence_id": ev.evidence_id,
                    "label": ev.source_label + (f" [SDK {ev.sdk_version}]" if ev.sdk_version and ev.sdk_version not in ev.source_label else ""),
                    "sdk_version": ev.sdk_version or None,
                    "score": round(ev.score, 4),
                    "verified": ev.verified,
                }
            )
        kb_rag_text = (
            "REFERENSI KNOWLEDGE BASE & SDK TERVERIFIKASI (hasil belajar lokal & GitHub Actions — gunakan bila relevan):\n\n"
            + "\n\n".join(kb_rag_blocks)
            if kb_rag_blocks
            else ""
        )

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

        if brain_ans.abstained:
            index_stats = db.get_stats()
            hint_parts: list[str] = []
            if norm_mode == "classic" and not online_docs_enabled:
                hint_parts.append(
                    "Tip: Ubah mode **`Classic` → `Auto` / `Ollama`** untuk menjawab topik apa pun secara offline "
                    "dengan LLM lokal, aktifkan **`Web Search`**, atau ketik `pelajari link https://...` untuk "
                    "menyimpan dokumentasi baru ke KB offline."
                )
            if index_stats["symbols_count"] == 0:
                hint_parts.append(
                    "Indeks SDK lokal Anda masih kosong — jalankan **Universal Assistant: Sync Knowledge** agar "
                    "asisten dapat mencari API langsung dari SDK di komputer Anda."
                )
            hint_sync = ("\n\n" + "\n\n".join(hint_parts)) if hint_parts else ""
            return finalize_and_record(
                ula=ula,
                req_ctx=req_ctx,
                resp_dict={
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
                    "version_info": {"installed_sdk_version": detected_sdk_version, "compatible": True},
                    "_provider_mode": brain_ans.provider_mode,
                    "_kb_rag": kb_rag_text,
                    "_kb_rag_sources": kb_rag_sources,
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
                },
            )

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

        proposed_change = build_proposed_change(
            kb=kb,
            message=message,
            code=brain_ans.code,
            code_language=brain_ans.code_language,
            extracted_vars=analysis.extracted_vars,
            context=req_ctx["effective_context"],
            primary_attached=req_ctx["primary_attached"],
        )

        return finalize_and_record(
            ula=ula,
            req_ctx=req_ctx,
            resp_dict={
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
                "_kb_rag": kb_rag_text,
                "_kb_rag_sources": kb_rag_sources,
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
            },
        )
