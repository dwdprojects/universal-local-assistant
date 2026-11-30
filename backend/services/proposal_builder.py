"""Penyusun proposal perubahan file (Create / Modify) untuk tombol Accept/Reject di VS Code."""

from __future__ import annotations

import re
from typing import Any

from knowledge_base import KnowledgeBase


def build_proposed_change(
    kb: KnowledgeBase,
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
    # Jangan pernah auto-stage perubahan file editor jika user HANYA bertanya penjelasan/teori tanpa minta buat/ubah kode!
    has_write_intent = bool(
        re.search(
            r"\b(buat(?:kan|in)?|bikin(?:kan|in)?|tulis(?:kan)?|ubah|edit|perbaiki|fix|ganti|update|"
            r"refactor|hapus|tambah(?:kan)?|konversi|migrasi|implementasi|create|write|modify|add|change|replace)\b",
            msg_lower,
        )
    )
    is_pure_explain = bool(
        re.search(
            r"\b(jelaskan|jelasin|apa\s+itu|apa\s+fungsi|apa\s+maksud|maksudnya|kenapa|mengapa|"
            r"bagaimana\s+cara\s+kerja|apakah\s+tau|apakah\s+tahu|explain|what\s+is|why|masa\s+)\b",
            msg_lower,
        )
    )
    if is_pure_explain and not has_write_intent:
        return None

    explicit_target = extracted_vars.get("target_file", "").strip()
    if not explicit_target and primary_attached and primary_attached.get("filePath"):
        explicit_target = str(primary_attached["filePath"]).strip()

    wants_create = bool(
        re.search(
            r"\b(?:buat(?:kan|in)?\s+(?:sebuah\s+)?file|bikin(?:kan|in)?\s+(?:sebuah\s+)?file|"
            r"file\s+baru|create\s+(?:a\s+|new\s+)?(?:\w+\s+)?file|new\s+(?:\w+\s+)?file|simpan\s+ke)\b",
            msg_lower,
        )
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
            clean_base = re.sub(r"[^a-zA-Z0-9]", "", base_ident) or "GeneratedCode"
            suggested_name = f"{clean_base[0].upper()}{clean_base[1:]}{ext}"
        else:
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

