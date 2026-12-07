"""Finalisasi respons chat: Web Search enrichment, 2-stage Vision LLM, Local/LAN LLM escalation, & logging."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from file_inspector import format_rag_context as format_file_rag_context
from file_inspector import format_snippet_rag_context
from local_llm_client import is_casual_conversation, pick_fast_cpu_helper_model
from remote_llm_client import probe_local_llm_providers
from services.chat_mention_resolver import LOCAL_IMAGE_OR_FILE_QUESTION_RE
from services.proposal_builder import build_proposed_change
from services.workspace_snapshot import build_workspace_snapshot, search_workspace_context

_AUTO_FAST_INTENTS = frozenset(
    {
        "local_math", "local_utility", "casual_chat", "os_navigation", "system_info",
        "create_files", "create_structure", "browser_recordings", "inspect_file",
        "browser_audit", "local_pc_index", "local_file_not_found", "edit_selection",
        "diagnose_code", "autofix_code", "learning_status", "learn_url", "language_overview",
    }
)
_HYBRID_INSTANT_LOCAL_INTENTS = frozenset(
    {
        "local_math", "local_utility", "casual_chat", "os_navigation", "system_info",
        "create_files", "create_structure", "browser_recordings", "local_pc_index",
        "local_file_not_found", "edit_selection", "diagnose_code", "autofix_code",
        "learning_status", "learn_url",
    }
)
_SKIP_WEB_INTENTS = frozenset(
    {
        "image_analysis", "inspect_file", "local_file_not_found", "local_pc_index",
        "learning_status", "learn_url", "language_overview", "edit_selection", "diagnose_code",
        "autofix_code", "casual_chat", "os_navigation",
        "system_info", "create_files", "create_structure", "browser_audit",
        "browser_recordings", "coding_agent", "local_math", "local_utility",
    }
)


def finalize_and_record(
    ula: dict[str, Any],
    resp_dict: dict[str, Any],
    req_ctx: dict[str, Any],
    error_hit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Menjalankan tahap akhir respons /chat: Web Search opsional, Vision/Ollama/LAN LLM, Interaction Log, & Brain."""
    message: str = req_ctx["message"]
    msg_l: str = req_ctx["msg_l"]
    safe_message_for_memory: str = req_ctx["safe_message_for_memory"]
    effective_query: str = req_ctx["effective_query"]
    sid: str = req_ctx["sid"]
    norm_mode: str = req_ctx["norm_mode"]
    online_docs_enabled: bool = req_ctx["online_docs_enabled"]
    ollama_model: str = req_ctx["ollama_model"]
    ollama_url: str | None = req_ctx["ollama_url"]
    external_llm_url: str = req_ctx["external_llm_url"]
    external_llm_model: str = req_ctx["external_llm_model"]
    external_llm_api_key: str = req_ctx["external_llm_api_key"]
    cache_threshold_mb: float = req_ctx["cache_threshold_mb"]
    req_started: float = req_ctx["req_started"]
    analysis = req_ctx["analysis"]
    session_mem: dict[str, Any] = req_ctx["session_mem"]
    saved_images: list[dict[str, Any]] = req_ctx["saved_images"]
    image_analyses: list[dict[str, Any]] = req_ctx["image_analyses"]
    ocr_chunks: list[str] = req_ctx["ocr_chunks"]
    raw_images_b64: list[str] = req_ctx["raw_images_b64"]
    attached_files: list[dict[str, Any]] = req_ctx["attached_files"]
    primary_attached: dict[str, Any] | None = req_ctx["primary_attached"]
    selected_snippets: list[dict[str, Any]] = req_ctx["selected_snippets"]
    effective_context: dict[str, Any] = req_ctx["effective_context"]
    mentioned_local_tokens: list[str] = req_ctx["mentioned_local_tokens"]

    online_docs = ula["online_docs"]
    version_tracker = ula["version_tracker"]
    hw_inference_profile = ula["hw_inference_profile"]
    image_analyzer = ula["image_analyzer"]
    brain = ula["brain"]
    brain_registry = ula["brain_registry"]
    os_nav = ula["os_nav"]
    pc_indexer = ula["pc_indexer"]
    ollama_client = ula["ollama_client"]
    external_llm_client = ula["external_llm_client"]
    learning_db = ula["learning_db"]
    kb = ula["kb"]

    # 1. Jika flag `online_docs_enabled=True`, jalankan Web Search + Live Page Scraping + cache 24 jam
    online_used = False
    online_md = ""
    web_rag_text = ""
    web_refs: list[dict[str, Any]] = []
    resp_intent_early = resp_dict.get("analysis", {}).get("intent") or ""
    wants_explicit_web = bool(
        re.search(
            r"\b(cari\s+di\s+web|browsing|dokumentasi\s+online|web\s+search|google|"
            r"terbaru|latest|rilis|release|versi\s+terbaru|berita|2025|2026)\b",
            msg_l,
        )
    )
    has_local_file_or_image_focus = bool(
        image_analyses
        or saved_images
        or attached_files
        or mentioned_local_tokens
        or LOCAL_IMAGE_OR_FILE_QUESTION_RE.search(message or "")
    )
    # Smart Auto-Web (gaya Antigravity): jika KB lokal sudah sangat yakin (>= 78%) & user tidak minta info web/terbaru,
    # lewati scraping web agar respons tetap instan (< 50 ms); cari web otomatis saat KB abstain / ragu / info terbaru!
    kb_already_confident = bool(
        not resp_dict.get("abstained")
        and not resp_dict.get("needs_clarification")
        and float(resp_dict.get("confidence") or 0.0) >= 0.78
        and not wants_explicit_web
    )
    skip_web_search = (
        resp_intent_early in _SKIP_WEB_INTENTS
        or kb_already_confident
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

    # 3. AUTO SMART AI (Zero-Dead-End + Conversational Selection Escalation) / OPSI 2 / OPSI 3 / COMPARE
    engine_used = "classic_local"
    resp_intent = resp_dict.get("analysis", {}).get("intent") or ""
    auto_escalate_unknown = bool(
        resp_dict.get("abstained")
        or resp_dict.get("needs_clarification")
        or resp_intent == "explain_selection"
        or online_used
    )
    auto_should_call_llm = (
        norm_mode == "auto"
        and resp_intent not in _AUTO_FAST_INTENTS
        and resp_dict.get("_provider_mode") != "local_llm"
        and (brain_registry.mode == "local_llm" or auto_escalate_unknown)
    )
    hybrid_should_call_llm = (
        norm_mode == "hybrid_llm" and resp_intent not in _HYBRID_INSTANT_LOCAL_INTENTS
    )
    kb_rag_text = str(resp_dict.pop("_kb_rag", "") or "").strip()
    kb_rag_sources = list(resp_dict.pop("_kb_rag_sources", []) or [])

    if norm_mode in ("external_llm", "compare") or hybrid_should_call_llm or auto_should_call_llm:
        rag_parts: list[str] = []
        is_file_inspect = resp_intent == "inspect_file"
        is_image_read = resp_intent == "image_analysis"
        is_cpu_tier = int(hw_inference_profile.get("num_ctx", 2048)) < 4096

        if not is_file_inspect and not is_image_read:
            ws_snap = build_workspace_snapshot(effective_context)
            if ws_snap:
                rag_parts.append(ws_snap)
            if not selected_snippets and not primary_attached:
                ws_hits = search_workspace_context(
                    effective_context,
                    safe_message_for_memory or effective_query,
                    max_hits=3 if is_cpu_tier else 5,
                )
                if ws_hits:
                    rag_parts.append(ws_hits)
            stored_versions = version_tracker.get_stored_versions()
            if stored_versions:
                ver_line = ", ".join(f"{v['tool_name']} {v['version']}" for v in stored_versions.values())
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
        ide_diags = effective_context.get("diagnostics")
        if isinstance(ide_diags, list) and ide_diags:
            diag_lines = [
                f"- {d.get('fileName', 'file')}#L{d.get('line', 1)} [{d.get('severity', 'error')}]: {d.get('message', '')}"
                for d in ide_diags[:8]
                if isinstance(d, dict) and d.get("message")
            ]
            if diag_lines:
                rag_parts.append("Diagnostik Error/Warning Langsung dari VS Code:\n" + "\n".join(diag_lines))
                has_direct_facts = True
        if web_rag_text:
            rag_parts.append(web_rag_text)
            has_direct_facts = True
        elif online_md:
            rag_parts.append(f"Ringkasan Referensi Web:\n{online_md[:600]}")
        if kb_rag_text:
            kb_rag_cap = 2200 if not is_cpu_tier else 1150
            rag_parts.append(kb_rag_text[:kb_rag_cap])
            has_direct_facts = True
        elif not has_direct_facts and resp_dict.get("answer") and not resp_dict.get("needs_clarification"):
            rag_parts.append(f"Referensi KB/SDK Lokal:\n{resp_dict['answer'][:600]}")

        eff_predict = int(hw_inference_profile.get("num_predict", 512))
        wants_code_from_media = bool(
            re.search(r"\b(buat|bikin|kode|code|html|css|flutter|python|ubah|edit|perbaiki)\b", msg_l)
        )
        if is_cpu_tier and (is_file_inspect or (is_image_read and not wants_code_from_media)):
            eff_predict = min(eff_predict, 360)
        elif is_cpu_tier and resp_intent == "explain_selection" and not wants_code_from_media:
            eff_predict = max(eff_predict, 400)

        if norm_mode == "external_llm":
            eff_url = (external_llm_url or "").strip()
            eff_model = (external_llm_model or "").strip()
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
                            str(image_analyses[0].get("file_name") or "gambar") if image_analyses else "gambar"
                        )
                        if image_analyses:
                            image_analyses[0]["vision_description"] = vis_desc
                            image_analyses[0]["vision_model"] = eff_ollama_model

                        filtered_rag = [
                            rp
                            for rp in rag_parts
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
                    # Di laptop CPU-only, pakai model cepat 1.5b (bila terpasang) untuk penjelasan/obrolan singkat
                    # tanpa permintaan coding berat agar respons 2.5x lebih cepat dari 3b!
                    target_ollama_model = eff_ollama_model
                    if (
                        is_cpu_tier
                        and not raw_images_b64
                        and not wants_code_from_media
                        and resp_intent in ("explain_selection", "inspect_file", "general_qa")
                    ):
                        target_ollama_model = pick_fast_cpu_helper_model(
                            eff_ollama_model,
                            ollama_url=ollama_url or ollama_client.base_url,
                        )
                    llm_res = ollama_client.generate(
                        user_message=safe_message_for_memory or effective_query,
                        model=target_ollama_model,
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
            resp_dict["status"] = "ok"
            resp_dict["needs_clarification"] = False
            resp_dict["comparison"] = {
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
        else:
            if llm_res.get("ok"):
                engine_used = (
                    "external_llm"
                    if norm_mode == "external_llm"
                    else ("auto_ollama" if norm_mode == "auto" else "hybrid_ollama")
                )
                used_model_name = llm_res.get("model") or external_llm_model or ollama_model
                resp_dict["status"] = "ok"
                resp_dict["needs_clarification"] = False
                resp_dict["abstained"] = False
                resp_dict["can_learn"] = False
                resp_dict["verified_status"] = "unverified" if not has_direct_facts else resp_dict.get("verified_status", "unverified")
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
                    resp_dict["proposed_change"] = build_proposed_change(
                        kb=kb,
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
                if kb_rag_sources:
                    existing_ev_ids = {s.get("evidence_id") for s in resp_dict["sources"] if s.get("evidence_id")}
                    for ks in kb_rag_sources[:3]:
                        if ks.get("evidence_id") and ks["evidence_id"] not in existing_ev_ids:
                            resp_dict["sources"].append(ks)
                            existing_ev_ids.add(ks["evidence_id"])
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
    resp_dict.setdefault("verified_status", "abstained" if resp_dict.get("abstained") else "verified")
    resp_dict.setdefault("confidence", round(float(resp_dict.get("analysis", {}).get("best_score", 0.95)), 4))
    resp_dict.setdefault("verification", {})

    # Tandai jawaban hasil Web Search / Local LLM agar user bisa menyimpannya 1-klik ke KB offline permanen
    is_llm_or_web_answer = online_used or engine_used in (
        "auto_ollama",
        "hybrid_ollama",
        "external_llm",
        "local_llm_provider",
    )
    resp_dict.setdefault(
        "can_save_to_kb",
        bool(
            is_llm_or_web_answer
            and not resp_dict.get("abstained")
            and not resp_dict.get("needs_clarification")
            and resp_intent not in _AUTO_FAST_INTENTS
            and str(resp_dict.get("answer") or "").strip()
        ),
    )

    # 4. Catat interaksi ke SQLite Interaction Log + ekspor antrean Active Learning bila abstain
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
    if resp_dict.get("abstained"):
        try:
            ula["active_learner"].export_active_topics()
        except Exception:
            pass

    # 5. Catat giliran ke Brain lokal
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

