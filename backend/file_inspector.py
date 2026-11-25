"""Inspektor File Kode Lokal Deterministik (100% Python, 0% Halusinasi).

Menghitung metrik pasti (total baris, baris kode aktif, baris komentar, baris kosong,
ukuran file) serta mengekstrak struktur kode (HTML/CSS/JS, Dart/Flutter, Kotlin,
Python, JavaScript/TypeScript, Go, Rust) untuk:
1. Menjawab langsung pertanyaan inspeksi file pada Opsi 1 (Classic Local) dalam < 5 ms.
2. Memberikan fakta pasti + nomor baris (`1 | ...`) ke konteks RAG Opsi 2 (Ollama)
   agar model LLM kecil (1.5B/3B) tidak pernah salah hitung baris atau berhalusinasi.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


_EDIT_INTENT_RE = re.compile(
    r"\b(ubah|ganti|edit|modifikasi|perbaiki|fix|tambah(?:kan)?|hapus|buang|"
    r"refactor|rapikan|bikin(?:kan)?|buat(?:kan)?|convert|konversi|dark\s*mode|light\s*mode|"
    r"warnanya|ganti\s+warna|ubah\s+warna|jadikan)\b",
    re.IGNORECASE,
)

_LINE_COUNT_RE = re.compile(
    r"\b(berapa\s+(?:banyak\s+)?(?:line|baris)|jumlah\s+(?:line|baris)|"
    r"total\s+(?:line|baris)|ada\s+berapa\s+(?:line|baris)|panjang\s+file|"
    r"ukuran\s+file|berapa\s+karakter|statistik\s+file|line\s+code|baris\s+kode)\b",
    re.IGNORECASE,
)

_INSPECT_INTENT_RE = re.compile(
    r"\b(cek|periksa|baca|lihat|jelaskan|explain|ringkas(?:an)?|summary|isi\s+file|"
    r"struktur|ada\s+(?:fungsi|function|class|kelas|widget|tag|selector|method|variabel)\s+apa|"
    r"review|analisa|analisis|audit|baris\s+(?:ke\s*)?\d+|line\s+\d+)\b",
    re.IGNORECASE,
)

_LINE_RANGE_RE = re.compile(
    r"\b(?:baris|line)\s*(?:ke\s*)?(\d+)(?:\s*(?:-|sampai|hingga|to|s/d)\s*(\d+))?\b",
    re.IGNORECASE,
)


def _detect_lang_from_name(file_name: str, language: str = "") -> str:
    if language and language not in ("unknown", "plaintext"):
        return language.lower()
    ext = Path(file_name).suffix.lower()
    return {
        ".html": "html",
        ".htm": "html",
        ".css": "css",
        ".scss": "scss",
        ".js": "javascript",
        ".jsx": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".dart": "dart",
        ".kt": "kotlin",
        ".kts": "kotlin",
        ".java": "java",
        ".py": "python",
        ".go": "go",
        ".rs": "rust",
        ".json": "json",
        ".yaml": "yaml",
        ".yml": "yaml",
        ".xml": "xml",
        ".sql": "sql",
        ".php": "php",
        ".sh": "bash",
    }.get(ext, "plaintext")


def compute_file_metrics(
    content: str,
    file_name: str,
    file_path: str = "",
    language: str = "",
) -> dict[str, Any]:
    """Menghitung metrik pasti dan struktur kode dari sebuah file teks/kode."""
    norm = content.replace("\r\n", "\n").replace("\r", "\n")
    lines = norm.splitlines()
    # Jumlah baris persis seperti nomor baris di gutter editor VS Code
    editor_lines = len(norm.split("\n")) if norm else 0
    total_lines = len(lines)
    blank_lines = sum(1 for ln in lines if not ln.strip())

    lang = _detect_lang_from_name(file_name, language)
    comment_prefixes = ("#",) if lang in ("python", "yaml", "bash") else ("//", "/*", "*", "<!--")
    comment_lines = sum(
        1 for ln in lines if ln.strip() and ln.strip().startswith(comment_prefixes)
    )
    code_lines = max(0, total_lines - blank_lines - comment_lines)
    size_bytes = len(content.encode("utf-8", errors="ignore"))

    structure: dict[str, Any] = {
        "symbols": [],
        "sections": [],
        "imports": [],
    }

    if lang == "html":
        title_m = re.search(r"<title[^>]*>(.*?)</title>", norm, re.IGNORECASE | re.DOTALL)
        if title_m:
            structure["sections"].append(f"Title: `{title_m.group(1).strip()}`")

        style_m = re.search(r"<style[^>]*>(.*?)</style>", norm, re.IGNORECASE | re.DOTALL)
        if style_m:
            s_start = norm[: style_m.start()].count("\n") + 1
            s_end = norm[: style_m.end()].count("\n") + 1
            selectors = re.findall(r"(?:^|\n)\s*([.#]?[a-zA-Z][\w\s,>.:#-]{0,40})\s*\{", style_m.group(1))
            clean_sel = [s.strip() for s in selectors if s.strip() and not s.strip().startswith("@")][:8]
            sel_txt = f" (selector: {', '.join(f'`{s}`' for s in clean_sel)})" if clean_sel else ""
            structure["sections"].append(f"Blok `<style>` di baris {s_start}-{s_end}{sel_txt}")

        body_m = re.search(r"<body[^>]*>(.*?)</body>", norm, re.IGNORECASE | re.DOTALL)
        if body_m:
            b_start = norm[: body_m.start()].count("\n") + 1
            b_end = norm[: body_m.end()].count("\n") + 1
            tags = sorted({t.lower() for t in re.findall(r"<([a-zA-Z][a-zA-Z0-9]*)\b", body_m.group(1)) if t.lower() != "script"})
            structure["sections"].append(
                f"Blok `<body>` di baris {b_start}-{b_end} (elemen: {', '.join(f'`<{t}>`' for t in tags[:10])})"
            )

        script_m = re.search(r"<script[^>]*>(.*?)</script>", norm, re.IGNORECASE | re.DOTALL)
        if script_m:
            j_start = norm[: script_m.start()].count("\n") + 1
            j_end = norm[: script_m.end()].count("\n") + 1
            js_funcs = re.findall(r"\bfunction\s+([A-Za-z_]\w*)", script_m.group(1))
            has_listener = "addEventListener" in script_m.group(1)
            extra = []
            if js_funcs:
                extra.append("fungsi: " + ", ".join(f"`{f}()`" for f in js_funcs[:6]))
            if has_listener:
                extra.append("event listener klik/DOM")
            extra_txt = f" ({'; '.join(extra)})" if extra else ""
            structure["sections"].append(f"Blok `<script>` di baris {j_start}-{j_end}{extra_txt}")
    elif lang == "dart":
        classes = re.findall(r"^\s*(?:abstract\s+)?class\s+([A-Za-z_]\w*)", norm, re.MULTILINE)
        funcs = re.findall(r"^\s*(?:Future<[^>]+>|void|Widget|String|int|double|bool)\s+([a-z_]\w*)\s*\(", norm, re.MULTILINE)
        imports = re.findall(r"^\s*import\s+['\"]([^'\"]+)['\"]", norm, re.MULTILINE)
        structure["symbols"] = [f"class {c}" for c in classes[:12]] + [f"{f}()" for f in funcs[:12]]
        structure["imports"] = imports[:10]
    elif lang in ("kotlin", "java"):
        classes = re.findall(r"\b(?:data\s+|sealed\s+|open\s+)?(?:class|object|interface)\s+([A-Za-z_]\w*)", norm)
        funcs = re.findall(r"\bfun\s+([A-Za-z_]\w*)\s*\(", norm)
        composables = re.findall(r"@Composable\s+(?:private\s+)?fun\s+([A-Za-z_]\w*)", norm)
        structure["symbols"] = (
            [f"@Composable {c}()" for c in composables[:8]]
            + [f"class {c}" for c in classes[:10]]
            + [f"fun {f}()" for f in funcs[:10] if f not in composables]
        )
    elif lang == "python":
        classes = re.findall(r"^\s*class\s+([A-Za-z_]\w*)", norm, re.MULTILINE)
        defs = re.findall(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(", norm, re.MULTILINE)
        structure["symbols"] = [f"class {c}" for c in classes[:10]] + [f"def {d}()" for d in defs[:14]]
    elif lang in ("javascript", "typescript"):
        classes = re.findall(r"\bclass\s+([A-Za-z_]\w*)", norm)
        funcs = re.findall(r"\bfunction\s+([A-Za-z_]\w*)\s*\(", norm)
        arrows = re.findall(r"\b(?:const|let)\s+([A-Za-z_]\w*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>", norm)
        structure["symbols"] = (
            [f"class {c}" for c in classes[:8]]
            + [f"function {f}()" for f in funcs[:10]]
            + [f"const {a} =>" for a in arrows[:8]]
        )
    elif lang == "go":
        funcs = re.findall(r"^\s*func\s+(?:\([^)]+\)\s*)?([A-Za-z_]\w*)\s*\(", norm, re.MULTILINE)
        structs = re.findall(r"^\s*type\s+([A-Za-z_]\w*)\s+(?:struct|interface)", norm, re.MULTILINE)
        structure["symbols"] = [f"type {s}" for s in structs[:10]] + [f"func {f}()" for f in funcs[:14]]
    elif lang == "rust":
        structs = re.findall(r"^\s*(?:pub\s+)?(?:struct|enum|trait)\s+([A-Za-z_]\w*)", norm, re.MULTILINE)
        fns = re.findall(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)", norm, re.MULTILINE)
        structure["symbols"] = [f"type {s}" for s in structs[:10]] + [f"fn {f}()" for f in fns[:14]]

    return {
        "file_name": file_name,
        "file_path": file_path,
        "language": lang,
        "total_lines": total_lines,
        "editor_lines": editor_lines,
        "code_lines": code_lines,
        "comment_lines": comment_lines,
        "blank_lines": blank_lines,
        "char_count": len(norm),
        "size_bytes": size_bytes,
        "structure": structure,
        "lines": lines,
    }


def format_rag_context(
    content: str,
    file_name: str,
    file_path: str = "",
    language: str = "",
    max_chars: int = 2400,
) -> str:
    """Menyusun konteks file bernomor baris + fakta metrik pasti untuk Ollama RAG.

    Dengan fakta metrik dihitung langsung oleh Python dan setiap baris diberi nomor (`1 | ...`),
    model LLM lokal sekecil 1.5B pun menjawab jumlah baris & isi baris dengan akurat 100%.
    """
    m = compute_file_metrics(content, file_name, file_path, language)
    lines = m["lines"]
    header_parts = [
        f"FAKTA PASTI FILE `{m['file_name']}` (dihitung langsung oleh Python — WAJIB pakai angka ini):",
        f"- Total baris: {m['total_lines']} baris (nomor baris editor: {m['editor_lines']}, baris kode aktif: {m['code_lines']}, komentar: {m['comment_lines']}, kosong: {m['blank_lines']})",
        f"- Bahasa: {m['language']} | Ukuran: {m['size_bytes']} byte ({m['char_count']} karakter)",
    ]
    if m["structure"]["sections"]:
        header_parts.append("- Bagian file: " + " ; ".join(m["structure"]["sections"]))
    if m["structure"]["symbols"]:
        header_parts.append("- Simbol/Fungsi: " + ", ".join(m["structure"]["symbols"][:12]))

    numbered_all = [f"{idx + 1} | {line}" for idx, line in enumerate(lines)]
    joined = "\n".join(numbered_all)
    if len(joined) > max_chars and len(numbered_all) > 30:
        head = "\n".join(numbered_all[:25])
        tail = "\n".join(numbered_all[-15:])
        joined = f"{head}\n... ({len(numbered_all) - 40} baris di tengah diringkas; total tetap {m['total_lines']} baris) ...\n{tail}"
    elif len(joined) > max_chars:
        joined = joined[:max_chars] + f"\n... (dipotong; total file tetap {m['total_lines']} baris)"

    return "\n".join(header_parts) + f"\n\nIsi file `{m['file_name']}` (bernomor baris):\n{joined}"


def answer_file_question(
    message: str,
    content: str,
    file_name: str,
    file_path: str = "",
    language: str = "",
) -> dict[str, Any] | None:
    """Menjawab pertanyaan inspeksi file secara deterministik untuk Opsi 1 (Classic Local).

    Mengembalikan `None` jika user justru meminta perubahan/edit file agar diteruskan ke pipeline edit.
    """
    msg = (message or "").strip()
    if not msg:
        return None

    wants_count = bool(_LINE_COUNT_RE.search(msg))
    range_match = _LINE_RANGE_RE.search(msg)
    wants_inspect = bool(_INSPECT_INTENT_RE.search(msg))
    wants_edit = bool(_EDIT_INTENT_RE.search(msg))

    # Jika user meminta edit/modifikasi (dan bukan sekadar hitung baris/cek baris tertentu), serahkan ke jalur edit
    if wants_edit and not wants_count and not range_match:
        return None
    if not (wants_count or range_match or wants_inspect):
        return None

    m = compute_file_metrics(content, file_name, file_path, language)
    lines = m["lines"]
    trailing_note = (
        f" (di editor tampil sampai baris **{m['editor_lines']}** karena ada baris kosong di akhir file)"
        if m["editor_lines"] > m["total_lines"]
        else ""
    )

    parts: list[str] = []

    if wants_count:
        parts.append(
            f"File **`{m['file_name']}`** memiliki total **{m['total_lines']} baris**{trailing_note}:"
        )
        parts.append(
            f"- **Total baris**: `{m['total_lines']}` baris\n"
            f"- **Baris kode aktif**: `{m['code_lines']}` baris\n"
            f"- **Baris komentar**: `{m['comment_lines']}` baris\n"
            f"- **Baris kosong**: `{m['blank_lines']}` baris\n"
            f"- **Ukuran**: `{m['size_bytes']}` byte (`{m['char_count']}` karakter) | Bahasa: `{m['language']}`"
        )
    else:
        parts.append(
            f"**Hasil Inspeksi File `{m['file_name']}`** "
            f"(`{m['language']}`, **{m['total_lines']} baris** total, `{m['code_lines']}` baris kode aktif, `{m['size_bytes']}` byte):"
        )

    # Jika user menanyakan baris tertentu (mis. "baris 10 sampai 20" atau "line 15")
    if range_match and lines:
        start_ln = max(1, min(int(range_match.group(1)), len(lines)))
        end_ln = (
            max(start_ln, min(int(range_match.group(2)), len(lines)))
            if range_match.group(2)
            else min(start_ln + 5, len(lines))
        )
        snippet_lines = [f"{i} | {lines[i - 1]}" for i in range(start_ln, end_ln + 1)]
        parts.append(
            f"**Isi baris {start_ln}–{end_ln}:**\n```{m['language']}\n"
            + "\n".join(snippet_lines)
            + "\n```"
        )

    if m["structure"]["sections"]:
        parts.append(
            "**Struktur yang terdeteksi:**\n"
            + "\n".join(f"- {s}" for s in m["structure"]["sections"])
        )
    elif m["structure"]["symbols"]:
        parts.append(
            "**Class / Fungsi yang terdeteksi:**\n"
            + "\n".join(f"- `{sym}`" for sym in m["structure"]["symbols"][:15])
        )

    return {
        "answer": "\n\n".join(parts),
        "language": m["language"],
        "metrics": {
            "total_lines": m["total_lines"],
            "editor_lines": m["editor_lines"],
            "code_lines": m["code_lines"],
            "blank_lines": m["blank_lines"],
            "size_bytes": m["size_bytes"],
        },
    }

