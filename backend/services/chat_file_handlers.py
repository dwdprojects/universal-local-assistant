"""Handler lokal untuk potongan terpilih (Ctrl+L), Mobile Error Analyzer, file terlampir, HTML5, & gambar lokal."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from file_inspector import analyze_selected_snippets, answer_file_question
from services.code_diagnostics import (
    audit_code_issues,
    build_local_code_diagnostic_or_fix,
    format_audit_markdown,
    is_cleanup_fix_request,
    is_diagnostic_question,
)
from services.html_transformer import transform_attached_html
from services.proposal_builder import build_proposed_change
from snippet_editor import (
    is_edit_selection_request,
    try_edit_file_content,
    try_edit_selected_snippets,
)


def try_handle_file_snippet_error_media(
    ula: dict[str, Any],
    ctx: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
    """Menangani potongan Ctrl+L, Error Analyzer, @mention hilang, inspeksi/edit file, HTML5, & gambar lokal."""
    message: str = ctx["message"]
    msg_l: str = ctx["msg_l"]
    effective_query: str = ctx["effective_query"]
    context: dict[str, Any] = ctx["context"]
    effective_context: dict[str, Any] = ctx["effective_context"]
    attached_files: list[dict[str, Any]] = ctx["attached_files"]
    primary_attached: dict[str, Any] | None = ctx["primary_attached"]
    selected_snippets: list[dict[str, Any]] = ctx["selected_snippets"]
    image_analyses: list[dict[str, Any]] = ctx["image_analyses"]
    unresolved_local_mentions: list[str] = ctx["unresolved_local_mentions"]
    active_parent_dir: str = ctx["active_parent_dir"]
    ws_root_str: str = ctx["ws_root_str"]
    cur_dir_ctx: str = ctx["cur_dir_ctx"]
    analysis = ctx["analysis"]

    kb = ula["kb"]
    os_nav = ula["os_nav"]
    error_analyzer = ula["error_analyzer"]
    code_verifier = ula["code_verifier"]

    # 1. Edit / Analisis Potongan Kode Terpilih (Ctrl+L)
    if selected_snippets:
        direct_edit = try_edit_selected_snippets(message, selected_snippets)
        if direct_edit is not None:
            edit_lang = direct_edit["language"]
            code_check = code_verifier.verify(direct_edit["code"], edit_lang)
            ver_status = "unverified" if code_check.status == "failed" else "verified"
            return (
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
                },
                None,
            )

        # 1b. Auditor & Auto-Fixer Lokal Deterministik (duplikat fungsi/class, salah posisi import, error VS Code)
        ide_diags = context.get("diagnostics") if isinstance(context.get("diagnostics"), list) else None
        diag_res = build_local_code_diagnostic_or_fix(
            message,
            selected_snippets=selected_snippets,
            attached_files=attached_files,
            ide_diagnostics=ide_diags,
        )
        if diag_res is not None and diag_res["mode"] == "autofix":
            fix_lang = diag_res["language"]
            code_check = code_verifier.verify(diag_res["code"], fix_lang)
            ver_status = "unverified" if code_check.status == "failed" else "verified"
            return (
                {
                    "status": "ok",
                    "needs_clarification": False,
                    "abstained": False,
                    "can_learn": False,
                    "verified_status": ver_status,
                    "confidence": 0.99,
                    "answer": diag_res["answer"],
                    "code": diag_res["code"],
                    "code_language": fix_lang,
                    "verification": {"code": code_check.to_dict()},
                    "proposed_change": {
                        "suggested_file_name": diag_res["file_name"],
                        "explicit_target_file": diag_res["file_path"] or None,
                        "action_hint": "modify",
                        "replace_full": bool(diag_res["replace_full"]),
                        "language": fix_lang,
                        "active_file_path": diag_res["file_path"] or None,
                    },
                    "sources": [
                        {
                            "type": "code_diagnostics",
                            "label": f"Sumber: Local Code Auto-Fixer ({diag_res['ref_label']})",
                            "sdk_version": None,
                            "score": 1.0,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": fix_lang,
                        "language_confidence": 0.99,
                        "language_source": "selected_snippet",
                        "intent": "autofix_code",
                        "intent_confidence": 0.99,
                        "topic": "code_autofix",
                        "extracted_vars": analysis.extracted_vars,
                        "best_score": 1.0,
                    },
                },
                None,
            )
        if diag_res is not None and diag_res["mode"] == "diagnose":
            diag_lang = diag_res["language"]
            return (
                {
                    "status": "ok",
                    "needs_clarification": False,
                    "abstained": False,
                    "can_learn": False,
                    "verified_status": "verified",
                    "confidence": 0.99,
                    "answer": diag_res["answer"],
                    "code": "",
                    "code_language": diag_lang,
                    "proposed_change": None,
                    "sources": [
                        {
                            "type": "code_diagnostics",
                            "label": f"Sumber: Local Static & IDE Diagnostics ({diag_res['ref_label']})",
                            "sdk_version": None,
                            "score": 1.0,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": diag_lang,
                        "language_confidence": 0.99,
                        "language_source": "selected_snippet",
                        "intent": "diagnose_code",
                        "intent_confidence": 0.99,
                        "topic": "code_diagnostics",
                        "extracted_vars": analysis.extracted_vars,
                        "best_score": 1.0,
                    },
                },
                None,
            )

        if is_edit_selection_request(message):
            first_sn = selected_snippets[0]
            sn_lang = str(first_sn.get("languageId") or analysis.language or "plaintext")
            sn_name = str(first_sn.get("fileName") or "file")
            sn_s = int(first_sn.get("startLine") or 1)
            sn_e = int(first_sn.get("endLine") or sn_s)
            ref_lbl = f"{sn_name}#L{sn_s}" + (f"-{sn_e}" if sn_e > sn_s else "")
            return (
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
                },
                None,
            )

        # Tangkap keluhan / koreksi percakapan alami atas aksi sebelumnya (mis. "masa buat disini", "kok disini", "bukan itu")
        # agar di mode Classic tidak malah mencetak "Analisis Potongan Kode" yang tidak nyambung!
        if re.search(
            r"\b(masa\s+|kok\s+(?:buat|bikin|taruh|disini|di\s+sini|gitu|begini)|"
            r"(?:bukan|jangan)\s+(?:disini|di\s+sini|itu|begini|begitu)|salah\s+(?:tempat|file)|"
            r"maksudku|maksud\s+saya)\b",
            msg_l,
        ) and not re.search(r"\b(jelaskan|jelasin|apa\s+maksudnya|maksudnya\s+apa)\b", msg_l):
            first_sn = selected_snippets[0]
            sn_name = str(first_sn.get("fileName") or "file")
            sn_s = int(first_sn.get("startLine") or 1)
            sn_e = int(first_sn.get("endLine") or sn_s)
            ref_lbl = f"{sn_name}#L{sn_s}" + (f"-{sn_e}" if sn_e > sn_s else "")
            return (
                {
                    "status": "ok",
                    "needs_clarification": False,
                    "abstained": False,
                    "can_learn": False,
                    "verified_status": "verified",
                    "confidence": 0.9,
                    "answer": (
                        f"Maaf, saya mengerti Anda menyoroti bagian **`{ref_lbl}`** yang tidak seharusnya berada di file tersebut.\n\n"
                        "- Anda bisa membatalkannya langsung lewat tombol **Reject** atau **`Ctrl+Z`** pada file tersebut.\n"
                        "- Untuk membuat file baru terpisah, cukup ketik misalnya `buatkan file dart` atau `buatkan file dart bernama app`.\n"
                        "- Untuk percakapan lanjutan yang lebih bebas dan nyambung, ubah mode **`Classic` → `Auto AI`** di pojok kiri bawah."
                    ),
                    "code": "",
                    "code_language": str(first_sn.get("languageId") or "plaintext"),
                    "proposed_change": None,
                    "sources": [
                        {
                            "type": "selected_snippet",
                            "label": f"Konteks Potongan Terpilih ({ref_lbl})",
                            "sdk_version": None,
                            "score": 0.9,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": str(first_sn.get("languageId") or analysis.language or "general"),
                        "language_confidence": 0.95,
                        "language_source": "selected_snippet",
                        "intent": "explain_selection",
                        "intent_confidence": 0.95,
                        "topic": "conversational_correction",
                        "extracted_vars": analysis.extracted_vars,
                        "best_score": 0.9,
                    },
                },
                None,
            )

        sel_text_all = "\n".join(str(s.get("content") or "") for s in selected_snippets)
        sel_err = error_analyzer.analyze_text(f"{message}\n{sel_text_all}")
        sel_analysis = analyze_selected_snippets(message, selected_snippets)
        if sel_analysis is not None:
            sel_lang = sel_analysis["language"]
            refs_lbl = ", ".join(sel_analysis["refs"])
            combined_ans = sel_analysis["answer"]
            # Jika user bertanya "kenapa begini" tapi tidak ditemukan bug statis, awali dengan konfirmasi bersih
            if diag_res is not None and diag_res["mode"] == "diagnose_clean":
                combined_ans = f"{diag_res['answer']}\n\n{combined_ans}"
            else:
                # Bahkan saat sekadar minta penjelasan, tetap sorot masalah nyata bila ada duplikat / salah posisi import!
                first_sn = selected_snippets[0]
                sn_audit = audit_code_issues(
                    str(first_sn.get("content") or ""),
                    sel_lang,
                    start_line=int(first_sn.get("startLine") or 1),
                    file_name=str(first_sn.get("fileName") or ""),
                    file_path=str(first_sn.get("filePath") or ""),
                    ide_diagnostics=ide_diags,
                )
                if sn_audit["has_issues"]:
                    audit_md = format_audit_markdown(sn_audit, refs_lbl, include_fix_hint=True)
                    if audit_md:
                        combined_ans = f"{audit_md}\n\n---\n\n{combined_ans}"
            fix_code = ""
            if sel_err is not None:
                combined_ans = f"{combined_ans}\n\n---\n\n{sel_err['answer']}"
                fix_code = sel_err["fix_code"]
            return (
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
                sel_err,
            )

    # 2. Mobile Error Analyzer (Flutter/Dart 3.x & Kotlin/Android)
    error_diagnosis = error_analyzer.analyze_text(effective_query or message)
    if error_diagnosis is not None:
        err_lang = error_diagnosis["language"]
        return (
            {
                "status": "ok",
                "needs_clarification": False,
                "can_learn": False,
                "answer": error_diagnosis["answer"],
                "code": error_diagnosis["fix_code"],
                "code_language": err_lang,
                "proposed_change": build_proposed_change(
                    kb=kb,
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
            error_diagnosis,
        )

    # 3. Unresolved @mention lokal (jawab jujur lokal, jangan bocor ke Web Search)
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
        return (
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
            },
            None,
        )

    # 4. Metadata file biner lokal (non-gambar)
    if primary_attached and isinstance(primary_attached.get("binary_metadata"), dict):
        bm = primary_attached["binary_metadata"]
        bin_ans = (
            f"**Informasi File Lokal (`{primary_attached.get('fileName')}`):**\n"
            f"- **Lokasi**: `{primary_attached.get('filePath')}`\n"
            f"- **Ekstensi**: `{bm.get('extension')}` | **Ukuran**: `{bm.get('size_kb')} KB` (`{bm.get('size_bytes')}` byte)\n"
            f"- **Terakhir Diubah**: `{bm.get('modified_at')}`\n"
            f"- **Catatan**: {bm.get('note')}"
        )
        return (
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
            },
            None,
        )

    # 5. Muat file aktif jika user bertanya tentang "file ini" / meminta edit langsung / diagnosis duplikat/error
    if (
        not primary_attached
        and context.get("filePath")
        and (
            is_edit_selection_request(message)
            or is_cleanup_fix_request(message)
            or (
                is_diagnostic_question(message)
                and re.search(
                    r"\b(file\s+ini|kode\s+ini|codingan\s+ini|duplikat|dobel|merah|error|eror|begini|gini|import)\b",
                    msg_l,
                )
            )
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
            ctx["primary_attached"] = primary_attached

    # 5b. Auditor & Auto-Fixer untuk file `@terlampir` / file aktif (meski user tidak blok Ctrl+L)
    if primary_attached and isinstance(primary_attached.get("content"), str):
        file_ide_diags = context.get("diagnostics") if isinstance(context.get("diagnostics"), list) else None
        file_diag = build_local_code_diagnostic_or_fix(
            message,
            selected_snippets=[],
            attached_files=[primary_attached],
            ide_diagnostics=file_ide_diags,
        )
        if file_diag is not None and file_diag["mode"] == "autofix":
            fix_lang = file_diag["language"]
            code_check = code_verifier.verify(file_diag["code"], fix_lang)
            ver_status = "unverified" if code_check.status == "failed" else "verified"
            return (
                {
                    "status": "ok",
                    "needs_clarification": False,
                    "abstained": False,
                    "can_learn": False,
                    "verified_status": ver_status,
                    "confidence": 0.99,
                    "answer": file_diag["answer"],
                    "code": file_diag["code"],
                    "code_language": fix_lang,
                    "verification": {"code": code_check.to_dict()},
                    "proposed_change": {
                        "suggested_file_name": file_diag["file_name"],
                        "explicit_target_file": file_diag["file_path"] or None,
                        "action_hint": "modify",
                        "replace_full": True,
                        "language": fix_lang,
                        "active_file_path": file_diag["file_path"] or None,
                    },
                    "sources": [
                        {
                            "type": "code_diagnostics",
                            "label": f"Sumber: Local Code Auto-Fixer ({file_diag['ref_label']})",
                            "sdk_version": None,
                            "score": 1.0,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": fix_lang,
                        "language_confidence": 0.99,
                        "language_source": "attached_file",
                        "intent": "autofix_code",
                        "intent_confidence": 0.99,
                        "topic": "code_autofix",
                        "extracted_vars": analysis.extracted_vars,
                        "best_score": 1.0,
                    },
                },
                None,
            )
        if file_diag is not None and file_diag["mode"] == "diagnose":
            diag_lang = file_diag["language"]
            return (
                {
                    "status": "ok",
                    "needs_clarification": False,
                    "abstained": False,
                    "can_learn": False,
                    "verified_status": "verified",
                    "confidence": 0.99,
                    "answer": file_diag["answer"],
                    "code": "",
                    "code_language": diag_lang,
                    "proposed_change": None,
                    "sources": [
                        {
                            "type": "code_diagnostics",
                            "label": f"Sumber: Local Static & IDE Diagnostics ({file_diag['ref_label']})",
                            "sdk_version": None,
                            "score": 1.0,
                        }
                    ],
                    "deprecated_warnings": [],
                    "version_info": {"installed_sdk_version": None, "compatible": True},
                    "analysis": {
                        "language": diag_lang,
                        "language_confidence": 0.99,
                        "language_source": "attached_file",
                        "intent": "diagnose_code",
                        "intent_confidence": 0.99,
                        "topic": "code_diagnostics",
                        "extracted_vars": analysis.extracted_vars,
                        "best_score": 1.0,
                    },
                },
                None,
            )

    # 6. Inspeksi file lokal deterministik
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
            return (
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
                },
                None,
            )

    # 7. Edit langsung deterministik pada file terlampir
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
            return (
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
                },
                None,
            )

    # 8. Transformasi HTML5 lokal untuk file `.html` terlampir
    if (
        primary_attached
        and str(primary_attached.get("fileName", "")).lower().endswith((".html", ".htm"))
        and isinstance(primary_attached.get("content"), str)
    ):
        transformed = transform_attached_html(
            message=message,
            file_name=str(primary_attached.get("fileName")),
            original_content=primary_attached.get("content", ""),
        )
        if transformed:
            exp_text, new_html = transformed
            return (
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
                },
                None,
            )

    # 9. Analisis gambar lokal terlampir
    if image_analyses and (
        not message.strip()
        or re.search(
            r"\b(analisis|analisa|baca|jelasin|jelaskan|lihat|cek|ss|screenshot|gambar|foto|image|pic|"
            r"warna|tema|ui|isi\s+gambar|ada\s+apa|apa\s+ini|ini\s+apa|deskripsikan|describe|explain|what)\b",
            msg_l,
        )
    ):
        return (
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
            },
            None,
        )

    # 10. Tanya isi gambar tanpa gambar terlampir
    if not image_analyses and re.search(
        r"\b(ini\s+(?:gambar|foto)\s+apa|(?:gambar|foto)\s+(?:ini\s+)?apa|isi\s+(?:gambar|foto)\s+ini)\b",
        msg_l,
    ):
        return (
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
            },
            None,
        )

    return None

