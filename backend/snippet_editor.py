"""Deterministic Local Snippet & File Direct Editor (100% offline, 0 LLM).

Menangani perintah edit langsung pada potongan kode terpilih (`Ctrl+L`, mis. `index.html#L28-31`)
maupun file terlampir (`@file`) secara deterministik dan aman:
- `ubah / ganti / replace <LAMA> menjadi / jadi / ke / with <BARU>` (exact, case-insensitive,
  serta toleransi typo ringan lewat `rapidfuzz`, mis. `Memuat try.josn...` -> `Memuat try.json...`).
- `hapus / buang / delete <TARGET>`.
- `ubah judul / h1 / h2 / p / tombol / warna / background / padding ... menjadi <BARU>`.
- Menyisipkan (splice) hasil edit tepat ke rentang baris `startLine..endLine` pada file asli di disk
  tanpa merusak baris lain, sehingga VS Code langsung menampilkan Diff + Accept / Reject.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz


_EXT_LANG_MAP: dict[str, str] = {
    ".html": "html", ".htm": "html", ".css": "css", ".js": "javascript",
    ".mjs": "javascript", ".jsx": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".py": "python", ".dart": "dart", ".go": "go", ".rs": "rust",
    ".kt": "kotlin", ".java": "java", ".json": "json", ".yaml": "yaml",
    ".yml": "yaml", ".md": "markdown", ".php": "php", ".swift": "swift",
}


def _infer_lang(file_name: str, language_id: str = "") -> str:
    lid = (language_id or "").strip().lower()
    if lid and lid not in ("plaintext", "unknown"):
        return lid
    ext = Path(file_name or "").suffix.lower()
    return _EXT_LANG_MAP.get(ext, "plaintext")


_EDIT_CMD_RE = re.compile(
    r"\b(?:ubah(?:kan)?|rubah|ganti(?:kan)?|replace|rename|hapus(?:kan)?|buang|delete|remove|"
    r"tambah(?:kan)?|sisip(?:kan)?|insert|append|perbaiki|edit|update|modifikasi|refactor)\b",
    re.IGNORECASE,
)

_EXPLAIN_ONLY_RE = re.compile(
    r"\b(?:apa\s+(?:fungsi|maksud|arti|gunanya)|berfungsi\s+untuk\s+apa|jelas(?:in|kan)|"
    r"explain|kenapa|mengapa|maksudnya|untuk\s+apa)\b",
    re.IGNORECASE,
)

# Pola utama: ubah/ganti/replace <OLD> menjadi/jadi/ke/with/to <NEW>
_REPLACE_CMD_RE = re.compile(
    r"^\s*(?:tolong\s+|coba\s+|bantu\s+)?(?:ubah(?:kan)?|rubah|ganti(?:kan)?|replace|rename|tukar)\s+"
    r"(?:(?:teks|tulisan|kata|kalimat|string|nilai|value|text|isi)\s+)?"
    r"(.+?)\s+"
    r"(?:menjadi|jadi|ke|dengan|with|to|=>|->)\s*:?\s*"
    r"(.+?)\s*$",
    re.IGNORECASE | re.DOTALL,
)

# Pola hapus: hapus/buang/delete/remove <TARGET>
_DELETE_CMD_RE = re.compile(
    r"^\s*(?:tolong\s+|coba\s+|bantu\s+)?(?:hapus(?:kan)?|buang|delete|remove)\s+"
    r"(?:(?:teks|tulisan|kata|baris|kalimat|tag|elemen)\s+)?"
    r"(.+?)\s*$",
    re.IGNORECASE,
)

# Pola ubah tag HTML / properti CSS spesifik: "ubah h1 menjadi Dashboard", "ganti background jadi #0f172a"
_TARGET_PROP_CMD_RE = re.compile(
    r"^\s*(?:tolong\s+|coba\s+|bantu\s+)?(?:ubah(?:kan)?|rubah|ganti(?:kan)?|set)\s+"
    r"(?:(?:teks|tulisan|isi|warna|nilai)\s+)?"
    r"(h1|h2|h3|h4|p|title|button|tombol|judul|pre|span|a|color|warna|background|background-color|font-size|padding|margin|border-radius|width|max-width)\s+"
    r"(?:menjadi|jadi|ke|dengan|to|:)\s*:?\s*(.+?)\s*$",
    re.IGNORECASE,
)

_SENSITIVE_NAMES = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519"}
_SENSITIVE_EXTS = {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"}


def is_edit_selection_request(message: str) -> bool:
    """True bila pesan user meminta perubahan/edit kode, bukan sekadar penjelasan."""
    msg = (message or "").strip()
    if not msg:
        return False
    if _EXPLAIN_ONLY_RE.search(msg) and not _REPLACE_CMD_RE.match(msg) and not _DELETE_CMD_RE.match(msg):
        return False
    return bool(_EDIT_CMD_RE.search(msg))


def _strip_outer_quotes(text: str) -> str:
    val = (text or "").strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"', "`"):
        return val[1:-1]
    return val


def _clean_mention_tokens(message: str) -> str:
    """Hapus prefix `@namafile` agar regex `ubah X menjadi Y` tetap bersih."""
    cleaned = re.sub(r"(?:^|\s)@[a-zA-Z0-9_./-]+\b", " ", message or "")
    cleaned = re.sub(r"\b(?:di|pada|dalam)\s+(?:file\s+)?[a-zA-Z0-9_.-]+\.[a-zA-Z0-9]{1,6}\b", " ", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


def _find_best_fuzzy_span(content: str, needle: str, min_ratio: float = 76.0) -> tuple[int, int, str, float] | None:
    """Mencari rentang (start, end, matched_text, score) paling mirip di dalam `content` untuk toleransi typo."""
    needle_clean = needle.strip()
    if len(needle_clean) < 3:
        return None
    needle_low = needle_clean.lower()

    candidates: list[tuple[int, int, str]] = []

    # 1. Teks di dalam tag HTML: >...<
    for m in re.finditer(r">([^<>\r\n]{2,200})<", content):
        raw_inner = m.group(1)
        stripped = raw_inner.strip()
        if stripped:
            offset = raw_inner.find(stripped)
            candidates.append((m.start(1) + offset, m.start(1) + offset + len(stripped), stripped))

    # 2. String literal dalam tanda kutip ("...", '...', `...`)
    for m in re.finditer(r'(["\'`])([^\r\n"\'`]{2,200})\1', content):
        candidates.append((m.start(2), m.end(2), m.group(2)))

    # 3. Tiap baris non-kosong & sliding token windows seukuran needle
    needle_words = needle_clean.split()
    n_words = max(1, len(needle_words))
    pos = 0
    for line in content.splitlines(keepends=True):
        raw_line = line.rstrip("\r\n")
        stripped = raw_line.strip()
        if stripped:
            lead = raw_line.find(stripped)
            candidates.append((pos + lead, pos + lead + len(stripped), stripped))
            # Sliding window kata pada baris tersebut
            word_matches = list(re.finditer(r"\S+", raw_line))
            for i in range(len(word_matches)):
                for win in range(max(1, n_words - 1), min(len(word_matches) - i, n_words + 2) + 1):
                    s_idx = word_matches[i].start()
                    e_idx = word_matches[i + win - 1].end()
                    seg = raw_line[s_idx:e_idx]
                    candidates.append((pos + s_idx, pos + e_idx, seg))
        pos += len(line)

    best: tuple[int, int, str, float] | None = None
    seen_spans: set[tuple[int, int]] = set()
    for start, end, text in candidates:
        if (start, end) in seen_spans:
            continue
        seen_spans.add((start, end))
        # Hindari mencocokkan blok jauh lebih panjang atau jauh lebih pendek dari needle
        len_ratio = len(text) / max(1, len(needle_clean))
        if len_ratio < 0.55 or len_ratio > 1.75:
            continue
        score = float(fuzz.ratio(needle_low, text.lower()))
        if score >= min_ratio:
            if best is None or score > best[3] or (score == best[3] and abs(len(text) - len(needle_clean)) < abs(len(best[2]) - len(needle_clean))):
                best = (start, end, text, score)
    return best


def _apply_edit_to_text(message: str, snippet_text: str) -> dict[str, Any] | None:
    """Menerapkan perintah edit deterministik pada `snippet_text` dan mengembalikan detail hasil."""
    cleaned_msg = _clean_mention_tokens(message)

    # 1. Cek pola spesifik tag HTML / properti CSS (mis. "ubah h1 menjadi Halo", "ganti background jadi #111")
    m_prop = _TARGET_PROP_CMD_RE.match(cleaned_msg)
    if m_prop:
        target_key = m_prop.group(1).lower()
        new_val = _strip_outer_quotes(m_prop.group(2))
        tag_alias = {"judul": "h1", "tombol": "button"}.get(target_key, target_key)
        css_alias = {"warna": "color"}.get(target_key, target_key)

        if tag_alias in ("h1", "h2", "h3", "h4", "p", "title", "button", "pre", "span", "a"):
            pat = re.compile(rf"(<{tag_alias}\b[^>]*>)([\s\S]*?)(</{tag_alias}>)", re.IGNORECASE)
            m_tag = pat.search(snippet_text)
            if m_tag:
                old_inner = m_tag.group(2).strip()
                updated = pat.sub(rf"\g<1>{new_val}\g<3>", snippet_text, count=1)
                return {
                    "updated_snippet": updated,
                    "old_text": old_inner,
                    "new_text": new_val,
                    "match_mode": f"html_tag:<{tag_alias}>",
                    "similarity": 100.0,
                    "summary": f"Mengubah isi tag `<{tag_alias}>` dari `{old_inner}` menjadi `{new_val}`.",
                }
        if css_alias in ("color", "background", "background-color", "font-size", "padding", "margin", "border-radius", "width", "max-width"):
            pat_css = re.compile(rf"(\b{re.escape(css_alias)}\s*:\s*)([^;}}\r\n]+)", re.IGNORECASE)
            m_css = pat_css.search(snippet_text)
            if m_css:
                old_v = m_css.group(2).strip()
                updated = pat_css.sub(rf"\g<1>{new_val}", snippet_text, count=1)
                return {
                    "updated_snippet": updated,
                    "old_text": old_v,
                    "new_text": new_val,
                    "match_mode": f"css_prop:{css_alias}",
                    "similarity": 100.0,
                    "summary": f"Mengubah properti CSS `{css_alias}` dari `{old_v}` menjadi `{new_val}`.",
                }

    # 2. Pola umum replace: "ubah <OLD> menjadi : <NEW>"
    m_rep = _REPLACE_CMD_RE.match(cleaned_msg)
    if m_rep:
        old_raw = _strip_outer_quotes(m_rep.group(1)).rstrip(":").strip()
        new_raw = _strip_outer_quotes(m_rep.group(2))
        if old_raw and new_raw is not None:
            # Tier 1: Exact match
            if old_raw in snippet_text:
                updated = snippet_text.replace(old_raw, new_raw, 1)
                return {
                    "updated_snippet": updated,
                    "old_text": old_raw,
                    "new_text": new_raw,
                    "match_mode": "exact",
                    "similarity": 100.0,
                    "summary": f"Mengubah `{old_raw}` menjadi `{new_raw}`.",
                }
            # Tier 2: Case-insensitive match
            ci_match = re.search(re.escape(old_raw), snippet_text, re.IGNORECASE)
            if ci_match:
                actual_old = ci_match.group(0)
                updated = snippet_text[: ci_match.start()] + new_raw + snippet_text[ci_match.end() :]
                return {
                    "updated_snippet": updated,
                    "old_text": actual_old,
                    "new_text": new_raw,
                    "match_mode": "case_insensitive",
                    "similarity": 99.0,
                    "summary": f"Mengubah `{actual_old}` menjadi `{new_raw}`.",
                }
            # Tier 3: Fuzzy match (toleransi typo seperti `try.josn...` -> `try.json...`)
            fuzzy_hit = _find_best_fuzzy_span(snippet_text, old_raw, min_ratio=75.0)
            if fuzzy_hit is not None:
                s_idx, e_idx, matched_str, sim = fuzzy_hit
                updated = snippet_text[:s_idx] + new_raw + snippet_text[e_idx:]
                return {
                    "updated_snippet": updated,
                    "old_text": matched_str,
                    "new_text": new_raw,
                    "match_mode": "fuzzy",
                    "similarity": round(sim, 1),
                    "summary": (
                        f"Mengubah `{matched_str}` *(dicocokkan dari `{old_raw}`, kemiripan {sim:.0f}%)* "
                        f"menjadi `{new_raw}`."
                    ),
                }

    # 3. Pola hapus: "hapus <TARGET>"
    m_del = _DELETE_CMD_RE.match(cleaned_msg)
    if m_del:
        target = _strip_outer_quotes(m_del.group(1))
        if target:
            if target in snippet_text:
                updated = snippet_text.replace(target, "", 1)
                return {
                    "updated_snippet": updated,
                    "old_text": target,
                    "new_text": "",
                    "match_mode": "exact_delete",
                    "similarity": 100.0,
                    "summary": f"Menghapus `{target}` dari potongan kode terpilih.",
                }
            fuzzy_del = _find_best_fuzzy_span(snippet_text, target, min_ratio=80.0)
            if fuzzy_del is not None:
                s_idx, e_idx, matched_str, sim = fuzzy_del
                updated = snippet_text[:s_idx] + snippet_text[e_idx:]
                return {
                    "updated_snippet": updated,
                    "old_text": matched_str,
                    "new_text": "",
                    "match_mode": "fuzzy_delete",
                    "similarity": round(sim, 1),
                    "summary": f"Menghapus `{matched_str}` *(kemiripan {sim:.0f}%)* dari potongan kode terpilih.",
                }

    return None


def _is_safe_file_path(file_path: Path) -> bool:
    name_low = file_path.name.lower()
    if name_low in _SENSITIVE_NAMES or name_low.startswith(".env."):
        return False
    if file_path.suffix.lower() in _SENSITIVE_EXTS:
        return False
    return file_path.exists() and file_path.is_file() and file_path.stat().st_size <= 500_000


def splice_snippet_into_file(
    file_path_str: str,
    start_line: int,
    end_line: int,
    original_snippet: str,
    updated_snippet: str,
) -> tuple[str, bool]:
    """Menyisipkan `updated_snippet` tepat ke baris `start_line..end_line` file asli.

    Mengembalikan `(full_file_content, spliced_into_full_file)`.
    """
    if not file_path_str:
        return updated_snippet, False
    fp = Path(file_path_str)
    if not _is_safe_file_path(fp):
        return updated_snippet, False
    try:
        full_text = fp.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return updated_snippet, False

    line_ending = "\r\n" if "\r\n" in full_text else "\n"
    has_trailing_nl = full_text.endswith(("\n", "\r\n"))
    lines = full_text.splitlines()
    if not lines:
        return updated_snippet, False

    s_idx = max(0, min(start_line - 1, len(lines) - 1))
    e_idx = max(s_idx + 1, min(end_line, len(lines)))

    # Verifikasi kecocokan rentang baris terhadap original_snippet; jika exact substring ada di rentang tsb, splice langsung!
    slice_text = "\n".join(lines[s_idx:e_idx])
    orig_norm = original_snippet.replace("\r\n", "\n")
    upd_norm = updated_snippet.replace("\r\n", "\n")

    if orig_norm.strip() and orig_norm.strip() in slice_text:
        new_slice = slice_text.replace(orig_norm, upd_norm, 1) if orig_norm in slice_text else slice_text.replace(orig_norm.strip(), upd_norm.strip(), 1)
        new_lines = lines[:s_idx] + new_slice.split("\n") + lines[e_idx:]
        rebuilt = line_ending.join(new_lines) + (line_ending if has_trailing_nl else "")
        return rebuilt, True

    # Fallback aman: cek apakah original_snippet muncul persis satu kali di file (mis. baris sempat bergeser)
    full_norm = full_text.replace("\r\n", "\n")
    if orig_norm.strip() and full_norm.count(orig_norm) == 1:
        replaced_full = full_norm.replace(orig_norm, upd_norm, 1)
        if line_ending == "\r\n":
            replaced_full = replaced_full.replace("\n", "\r\n")
        return replaced_full, True

    return updated_snippet, False


def try_edit_selected_snippets(
    message: str,
    selected_snippets: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Mencoba menerapkan edit deterministik langsung pada potongan kode `Ctrl+L` yang dipilih user."""
    if not selected_snippets or not is_edit_selection_request(message):
        return None

    target_sn = selected_snippets[0]
    raw_content = str(target_sn.get("content") or "")
    if not raw_content.strip():
        return None

    file_name = str(target_sn.get("fileName") or "file")
    file_path = str(target_sn.get("filePath") or "")
    start_line = int(target_sn.get("startLine") or 1)
    end_line = int(target_sn.get("endLine") or start_line)
    lang = _infer_lang(file_name, str(target_sn.get("languageId") or ""))
    ref_tag = f"{file_name}#L{start_line}" + (f"-{end_line}" if end_line > start_line else "")

    edit_res = _apply_edit_to_text(message, raw_content)
    if edit_res is None:
        return None

    updated_snippet = edit_res["updated_snippet"]
    full_code, spliced = splice_snippet_into_file(
        file_path_str=file_path,
        start_line=start_line,
        end_line=end_line,
        original_snippet=raw_content,
        updated_snippet=updated_snippet,
    )

    answer = (
        f"**Edit Langsung Disiapkan untuk `{ref_tag}`:**\n"
        f"- {edit_res['summary']}\n"
        f"- {'Perubahan sudah ditempatkan tepat pada baris terpilih tanpa mengubah bagian lain file.' if spliced else 'Preview potongan kode hasil edit siap ditinjau.'} "
        f"Silakan periksa **Diff** di editor lalu klik **Accept** untuk menyimpan atau **Reject** untuk membatalkan."
    )

    return {
        "ok": True,
        "answer": answer,
        "code": full_code,
        "updated_snippet": updated_snippet,
        "language": lang,
        "ref_tag": ref_tag,
        "file_name": file_name,
        "file_path": file_path,
        "spliced_full_file": spliced,
        "match_mode": edit_res["match_mode"],
        "similarity": edit_res["similarity"],
    }


def try_edit_file_content(
    message: str,
    file_name: str,
    file_path: str,
    content: str,
    language_id: str = "",
) -> dict[str, Any] | None:
    """Mencoba menerapkan edit deterministik langsung pada file terlampir (`@file`) atau file aktif."""
    if not content or not is_edit_selection_request(message):
        return None
    edit_res = _apply_edit_to_text(message, content)
    if edit_res is None:
        return None

    lang = _infer_lang(file_name, language_id)
    answer = (
        f"**Edit Langsung Disiapkan untuk `{file_name}`:**\n"
        f"- {edit_res['summary']}\n"
        f"- Silakan tinjau **Diff** di editor lalu klik **Accept** untuk menyimpan permanen."
    )
    return {
        "ok": True,
        "answer": answer,
        "code": edit_res["updated_snippet"],
        "language": lang,
        "file_name": file_name,
        "file_path": file_path,
        "match_mode": edit_res["match_mode"],
        "similarity": edit_res["similarity"],
    }
