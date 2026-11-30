"""Dispatcher tool deterministik lokal: Utilitas, Casual Chat, Browser Agent, Coding Agent, Scaffolder, & File Creator."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from accuracy.language_overview import build_language_overview_response, detect_broad_language_overview
from file_creator import detect_create_files_request
from learning.url_learner import detect_learn_url_request, learn_from_url
from local_llm_client import is_casual_conversation
from local_utilities import try_answer_local_utility
from structure_scaffolder import detect_structure_or_folder_request


def try_dispatch_deterministic_tools(
    ula: dict[str, Any],
    ctx: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
    """Mencoba menangani request via tool deterministik lokal; mengembalikan `(resp_dict, error_hit)` atau `None`."""
    message: str = ctx["message"]
    msg_l: str = ctx["msg_l"]
    sid: str = ctx["sid"]
    context: dict[str, Any] = ctx["context"]
    session_mem: dict[str, Any] = ctx["session_mem"]
    saved_images: list[dict[str, Any]] = ctx["saved_images"]
    attached_files: list[dict[str, Any]] = ctx["attached_files"]
    primary_attached: dict[str, Any] | None = ctx["primary_attached"]
    selected_snippets: list[dict[str, Any]] = ctx["selected_snippets"]
    analysis = ctx["analysis"]
    browser_task_pre: dict[str, Any] | None = ctx["browser_task_pre"]
    recordings_query_pre: bool = ctx["recordings_query_pre"]
    agent_task_pre: dict[str, Any] | None = ctx["agent_task_pre"]
    browser_headless: bool = ctx["browser_headless"]

    browser_agent = ula["browser_agent"]
    coding_agent = ula["coding_agent"]
    executor = ula["executor"]

    # 1. Utilitas Deterministik Instan (< 1 ms): Matematika, Persen, Konversi Unit, Waktu Lokal
    if not saved_images and not primary_attached and not selected_snippets:
        util_hit = try_answer_local_utility(message)
        if util_hit is not None:
            return (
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
                },
                None,
            )

    # 2. Percakapan santai / sapaan / cek kemampuan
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
        return (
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
            },
            None,
        )

    # 2b. Belajar langsung dari URL dokumentasi ("pelajari link https://...", "simpan link ... ke kb")
    url_learn_req = detect_learn_url_request(message)
    if url_learn_req is not None:
        lr = learn_from_url(
            url=url_learn_req["url"],
            online_docs=ula["online_docs"],
            kb=ula["kb"],
            retriever=ula["hybrid_retriever"],
            nlp=ula["nlp"],
            user_note=url_learn_req.get("user_note") or "",
        )
        if lr.get("ok"):
            ent = lr["entry"]
            ans_text = (
                f"Berhasil mempelajari dan menyimpan materi dari URL ke **Knowledge Base Offline**!\n\n"
                f"- **Judul / Topik**: {lr['title']}\n"
                f"- **Bahasa**: `{lr['language']}`\n"
                f"- **ID Entri**: `{ent['id']}`\n"
                f"- **Total Dokumen Terindeks**: `{lr['reindexed_docs']}`\n\n"
                f"{ent.get('answer', '')}"
            )
            return (
                {
                    "status": "ok",
                    "needs_clarification": False,
                    "abstained": False,
                    "can_learn": False,
                    "can_save_to_kb": False,
                    "verified_status": "verified",
                    "confidence": 0.96,
                    "answer": ans_text,
                    "code": "",
                    "code_language": "plaintext",
                    "proposed_change": None,
                    "sources": [
                        {
                            "type": "url_learned",
                            "label": f"Disimpan ke KB Offline ({lr['language']}) dari {lr['url']}",
                            "sdk_version": None,
                            "score": 1.0,
                            "verified": True,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": lr["language"],
                        "language_confidence": 0.96,
                        "language_source": "url_learner",
                        "intent": "learn_url",
                        "intent_confidence": 0.98,
                        "topic": "knowledge_ingestion",
                        "extracted_vars": {},
                        "best_score": 1.0,
                    },
                },
                None,
            )
        return (
            {
                "status": "error",
                "needs_clarification": False,
                "abstained": False,
                "can_learn": True,
                "can_save_to_kb": False,
                "answer": f"Gagal mempelajari URL: {lr.get('error', 'Terjadi kesalahan.')}",
                "code": "",
                "code_language": "plaintext",
                "proposed_change": None,
                "sources": [],
                "deprecated_warnings": [],
                "version_info": {"installed_sdk_version": None, "compatible": True},
                "analysis": {
                    "language": analysis.language,
                    "language_confidence": analysis.language_confidence,
                    "language_source": "url_learner",
                    "intent": "learn_url",
                    "intent_confidence": 0.95,
                    "topic": "knowledge_ingestion",
                    "extracted_vars": {},
                    "best_score": 0.0,
                },
            },
            None,
        )

    # 2c. Pertanyaan ringkasan / pengenalan bahasa pemrograman umum ("jelasin tentang go", "apa itu rust")
    if not saved_images and not primary_attached and not selected_snippets:
        overview_hit = detect_broad_language_overview(
            message=message,
            kb=ula["kb"],
            language_detector=ula["nlp"].language_detector,
        )
        if overview_hit is not None:
            lang_key, _matched_lbl = overview_hit
            return (
                build_language_overview_response(
                    lang_key=lang_key,
                    kb=ula["kb"],
                    version_tracker=ula["version_tracker"],
                ),
                None,
            )

    # 3. Browser Agent + Recording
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
        return (
            {
                "status": "ok" if b_report.get("ok") else "error",
                "needs_clarification": False,
                "can_learn": False,
                "answer": browser_agent.format_audit_markdown(b_report),
                "code": "",
                "code_language": "plaintext",
                "proposed_change": None,
                "browser_audit": b_report,
                "agent_steps": b_report.get("steps", []),
                "html_artifact_path": b_report.get("html_artifact_path", ""),
                "_browser_rag": browser_agent.format_rag_context(b_report),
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
            },
            None,
        )

    # 4. Daftar Rekaman Browser via Prompt Alami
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
            latest_audit_stub: dict[str, Any] | None = {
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
        return (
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
            },
            None,
        )

    # 5. Autonomous Multi-Step Coding Agent
    if agent_task_pre is not None and not saved_images:
        ws_dir_candidate = (
            str(context.get("workspacePath") or context.get("workspace_path") or "").strip()
            or (str(Path(str(context.get("filePath"))).parent) if context.get("filePath") else "")
            or session_mem.get("current_dir")
            or str(executor.default_workspace)
        )
        a_report = coding_agent.run(
            goal=agent_task_pre["goal"],
            workspace_path=ws_dir_candidate,
            explicit_cli=agent_task_pre["explicit_cli"],
            wants_cli=agent_task_pre["wants_cli"],
            search_term=agent_task_pre["search_term"],
        )
        a_err_hit = a_report.get("error_diagnosis")
        return (
            {
                "status": "ok" if a_report.get("ok") else "error",
                "needs_clarification": False,
                "can_learn": False,
                "answer": coding_agent.format_report_markdown(a_report),
                "code": (a_err_hit or {}).get("fix_code", ""),
                "code_language": (a_err_hit or {}).get("language", "plaintext"),
                "proposed_change": None,
                "coding_agent_report": a_report,
                "agent_steps": a_report.get("agent_steps", []),
                "html_artifact_path": a_report.get("html_artifact_path", ""),
                "_agent_rag": coding_agent.format_rag_context(a_report),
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
            a_err_hit,
        )

    # 6. Pembuatan Folder Baru & Struktur Folder/File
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
            return (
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
                },
                None,
            )

    # 7. Pembuatan 1 atau Banyak File Baru Lokal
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
            return (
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
                },
                None,
            )

    return None

