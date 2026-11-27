"""Resolver file/gambar lokal (`@file`, `@image`, drag-drop, & memori Brain) secara aman dan offline."""

from __future__ import annotations

import base64
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
IMAGE_MIME_BY_EXT: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}
LOCAL_MENTION_RE = re.compile(
    r"(?:^|(?<=\s))@([~a-zA-Z0-9_./\\-]+\.[a-zA-Z0-9]{1,8})(?=$|[\s,?!:;)\]\"'])"
)
LOCAL_IMAGE_OR_FILE_QUESTION_RE = re.compile(
    r"\b(ini\s+(?:gambar|foto|file|berkas)(?:\s+apa)?|"
    r"(?:gambar|foto|file|berkas)\s+ini(?:\s+apa)?|"
    r"(?:gambar|foto)\s+apa(?:\s+ini)?|"
    r"isi\s+(?:gambar|foto|file)\s+ini|"
    r"file\s+apa\s+ini)\b",
    re.IGNORECASE,
)
SKIP_MENTION_DIRS = frozenset(
    {
        ".git", "node_modules", ".venv", "venv", "__pycache__",
        ".dart_tool", "build", "dist", "out", "target", ".gradle", ".idea", ".vscode",
    }
)


def resolve_attached_and_mentions(
    ula: dict[str, Any],
    message: str,
    context: dict[str, Any],
    session_mem: dict[str, Any],
    saved_images: list[dict[str, Any]],
    image_analyses: list[dict[str, Any]],
    ocr_chunks: list[str],
    raw_images_b64: list[str],
) -> dict[str, Any]:
    """Menyelesaikan file terlampir, `@file`/`@image` lokal, & fallback memori sesi Brain."""
    os_nav = ula["os_nav"]
    pc_indexer = ula["pc_indexer"]
    image_analyzer = ula["image_analyzer"]
    nlp = ula["nlp"]
    msg_l = (message or "").lower()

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
                mime = IMAGE_MIME_BY_EXT.get(img_path.suffix.lower(), "image/jpeg")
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
        hit = os_nav.resolve_path(
            cand,
            current_dir=cur_dir_ctx or None,
            workspace_path=ws_root_str or None,
        )
        if hit and hit.exists() and hit.is_file():
            return hit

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
                    dirs[:] = sorted(d for d in dirs if d not in SKIP_MENTION_DIRS and not d.startswith("."))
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

        for idx_hit in pc_indexer.search(cand_base, limit=5):
            hp = Path(idx_hit["path"])
            if hp.exists() and hp.is_file() and hp.name.lower() == cand_base:
                return hp.resolve()
        return None

    for af in raw_attached_files:
        if not isinstance(af, dict):
            continue
        af_path_str = str(af.get("filePath") or "").strip()
        af_name = str(af.get("fileName") or af_path_str)
        af_ext = Path(af_name).suffix.lower()
        if af_ext in IMAGE_EXTENSIONS and af_path_str:
            p_img = Path(af_path_str)
            if p_img.exists() and p_img.is_file():
                _attach_local_image_path(p_img)
                continue
        attached_files.append(af)

    mentioned_local_tokens = LOCAL_MENTION_RE.findall(message or "")
    unresolved_local_mentions: list[str] = []
    known_attached_names = (
        {str(f.get("fileName") or "").lower() for f in attached_files if isinstance(f, dict)}
        | {str(a.get("file_name") or "").lower() for a in image_analyses if isinstance(a, dict)}
        | {str(a.get("original_file_name") or "").lower() for a in image_analyses if isinstance(a, dict)}
        | {str(s.get("file_name") or "").lower() for s in saved_images if isinstance(s, dict)}
    )
    for tok in mentioned_local_tokens[:4]:
        tok_base = Path(tok).name.lower()
        if tok_base in known_attached_names:
            continue
        resolved_mention = _resolve_local_mention_path(tok)
        if resolved_mention and resolved_mention.is_file():
            if resolved_mention.suffix.lower() in IMAGE_EXTENSIONS:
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
        s
        for s in (context.get("selectedSnippets") or [])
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

    return {
        "attached_files": attached_files,
        "primary_attached": primary_attached,
        "selected_snippets": selected_snippets,
        "effective_context": effective_context,
        "mentioned_local_tokens": mentioned_local_tokens,
        "unresolved_local_mentions": unresolved_local_mentions,
        "active_parent_dir": active_parent_dir,
        "ws_root_str": ws_root_str,
        "cur_dir_ctx": cur_dir_ctx,
    }

