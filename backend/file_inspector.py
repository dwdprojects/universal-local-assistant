"""Inspektor File Kode Lokal Deterministik (100% Python, 0% Halusinasi).

Menghitung metrik pasti (total baris, baris kode aktif, baris komentar, baris kosong,
ukuran file) serta mengekstrak struktur kode (HTML/CSS/JS, Dart/Flutter, Kotlin,
Python, JavaScript/TypeScript, Go, Rust) untuk:
1. Menjawab langsung pertanyaan inspeksi file pada Opsi 1 (Classic Local) dalam < 5 ms.
2. Memberikan fakta pasti + nomor baris (`1 | ...`) ke konteks RAG Opsi 2 (Ollama)
   agar model LLM kecil (1.5B/3B) tidak pernah salah hitung baris atau berhalusinasi.
"""

from __future__ import annotations

import ast
import re
import textwrap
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
    r"\b(cek|periksa|baca|lihat|jelaskan|jelasin|explain|ringkas(?:an)?|summary|isi\s+file|"
    r"isinya\s+apa|apa\s+isi(?:nya)?|ini\s+(?:file|kode|codingan)\s+apa|(?:file|kode)\s+(?:ini\s+)?apa|"
    r"tentang\s+apa|fungsi(?:nya)?\s+apa|buat\s+apa|untuk\s+apa|"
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
    max_chars: int = 1600,
    compact_only: bool = False,
) -> str:
    """Menyusun konteks file bernomor baris + fakta metrik pasti untuk Ollama RAG.

    - Jika `compact_only=True` (mis. pertanyaan hitung baris/statistik), hanya kirim fakta metrik
      & struktur (~300 karakter) agar evaluasi prompt CPU-only selesai dalam 2-5 detik tanpa timeout.
    - Jika `compact_only=False`, sertakan juga isi file bernomor baris (`1 | ...`).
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

    if compact_only:
        return "\n".join(header_parts)

    numbered_all = [f"{idx + 1} | {line}" for idx, line in enumerate(lines)]
    joined = "\n".join(numbered_all)
    if len(joined) > max_chars and len(numbered_all) > 24:
        head = "\n".join(numbered_all[:16])
        tail = "\n".join(numbered_all[-10:])
        joined = f"{head}\n... ({len(numbered_all) - 26} baris di tengah diringkas; total tetap {m['total_lines']} baris) ...\n{tail}"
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


def _ast_call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _ast_call_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return "fungsi"


def _explain_python_ast(snippet_text: str) -> list[str]:
    """Menganalisis potongan kode Python secara deterministik menggunakan modul `ast` bawaan."""
    dedented = textwrap.dedent(snippet_text).strip()
    if not dedented:
        return []
    try:
        tree = ast.parse(dedented)
    except SyntaxError:
        return []

    notes: list[str] = []
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in stmt.args.args]
            kind = "fungsi async" if isinstance(stmt, ast.AsyncFunctionDef) else "fungsi"
            arg_str = ", ".join(f"`{a}`" for a in args) if args else "tanpa parameter"
            notes.append(f"Mendefinisikan {kind} **`{stmt.name}()`** ({arg_str}).")
        elif isinstance(stmt, ast.ClassDef):
            notes.append(f"Mendefinisikan class **`{stmt.name}`**.")
        elif isinstance(stmt, ast.Assign):
            targets = ", ".join(f"`{ast.unparse(t)}`" for t in stmt.targets)
            if isinstance(stmt.value, ast.Call):
                cname = _ast_call_name(stmt.value.func)
                kw_names = [kw.arg for kw in stmt.value.keywords if kw.arg]
                kw_part = (
                    f" dengan parameter bernama: {', '.join(f'`{k}`' for k in kw_names[:8])}"
                    if kw_names
                    else ""
                )
                notes.append(f"Memanggil **`{cname}()`**{kw_part}, lalu menyimpan hasilnya ke variabel {targets}.")
            else:
                notes.append(f"Mengisi nilai variabel {targets}.")
        elif isinstance(stmt, ast.Return):
            if stmt.value is None:
                notes.append("Mengakhiri fungsi (`return`).")
            elif isinstance(stmt.value, ast.Call):
                cname = _ast_call_name(stmt.value.func)
                val_preview = ast.unparse(stmt.value)[:90]
                notes.append(f"Mengembalikan hasil pemanggilan **`{cname}()`** (`return {val_preview}`).")
            else:
                notes.append(f"Mengembalikan nilai `{ast.unparse(stmt.value)[:90]}`.")
        elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            cname = _ast_call_name(stmt.value.func)
            notes.append(f"Menjalankan pemanggilan **`{cname}()`**.")
        elif isinstance(stmt, ast.If):
            cond = ast.unparse(stmt.test)[:80]
            notes.append(f"Percabangan kondisional `if {cond}`.")
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            notes.append(f"Perulangan `for {ast.unparse(stmt.target)} in {ast.unparse(stmt.iter)[:60]}`.")
        elif isinstance(stmt, ast.Try):
            notes.append("Blok penanganan error `try / except`.")
        elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
            notes.append(f"Mengimpor modul: `{ast.unparse(stmt)[:90]}`.")
    return notes[:12]


_CSS_PROP_EXPLANATIONS: dict[str, str] = {
    "max-width": "membatasi lebar maksimum elemen menjadi `{val}` agar tampilan tetap proporsional di layar lebar",
    "min-width": "menetapkan lebar minimum elemen `{val}`",
    "width": "mengatur lebar elemen menjadi `{val}`",
    "height": "mengatur tinggi elemen menjadi `{val}`",
    "max-height": "membatasi tinggi maksimum elemen menjadi `{val}`",
    "min-height": "menetapkan tinggi minimum elemen `{val}`",
    "margin": "memberi jarak luar (margin) `{val}`" ,
    "padding": "memberi ruang bantalan di dalam elemen (padding) `{val}`",
    "background": "mengatur latar belakang elemen menjadi `{val}`",
    "background-color": "mengatur warna latar belakang menjadi `{val}`",
    "color": "mengatur warna teks menjadi `{val}`",
    "border": "menambahkan garis tepi `{val}` di sekeliling elemen",
    "border-radius": "membulatkan sudut elemen sebesar `{val}`",
    "box-shadow": "menambahkan efek bayangan (`{val}`) agar elemen terlihat terangkat",
    "display": "mengatur mode tata letak (`display: {val}`)",
    "flex-direction": "mengatur arah susunan flex (`{val}`)",
    "justify-content": "mengatur perataan isi pada sumbu utama (`{val}`)",
    "align-items": "mengatur perataan isi pada sumbu silang (`{val}`)",
    "gap": "memberi jarak antar item di dalam flex/grid sebesar `{val}`",
    "font-size": "mengatur ukuran huruf menjadi `{val}`",
    "font-weight": "mengatur ketebalan huruf (`{val}`)",
    "font-family": "menentukan jenis font (`{val}`)",
    "text-align": "mengatur perataan teks (`{val}`)",
    "line-height": "mengatur jarak antar baris teks (`{val}`)",
    "cursor": "mengubah bentuk kursor saat diarahkan (`{val}`)",
    "position": "mengatur metode posisi elemen (`{val}`)",
    "overflow": "mengatur perilaku konten bila melebihi batas kotak (`{val}`)",
    "transition": "memberi animasi transisi halus (`{val}`)",
    "opacity": "mengatur tingkat transparansi elemen (`{val}`)",
    "z-index": "mengatur urutan tumpukan lapisan (layer) `{val}`",
}


def _explain_css_rules(css_text: str) -> list[str]:
    """Menjelaskan blok aturan CSS (selector + fungsi tiap properti) dalam Bahasa Indonesia."""
    notes: list[str] = []
    # Tangkap pasangan selector { declarations }
    rule_matches = list(re.finditer(r"([.#@a-zA-Z0-9_:*,\s>+~-]{1,60})\{([^{}]*)\}", css_text, re.DOTALL))
    if not rule_matches:
        # Mungkin user memblok properti CSS tanpa kurung kurawal luar
        prop_pairs = re.findall(r"([a-z-]+)\s*:\s*([^;}\n]+)", css_text, re.IGNORECASE)
        for prop, val in prop_pairs[:10]:
            p_low = prop.strip().lower()
            v_clean = val.strip()
            tpl = _CSS_PROP_EXPLANATIONS.get(p_low)
            if tpl:
                extra = " (nilai `auto` otomatis menengahkan elemen secara horizontal)" if p_low == "margin" and "auto" in v_clean.lower() else ""
                notes.append(f"`{p_low}: {v_clean}` → {tpl.format(val=v_clean)}{extra}.")
            else:
                notes.append(f"`{p_low}: {v_clean}` → mengatur properti CSS `{p_low}` bernilai `{v_clean}`.")
        return notes

    for rm in rule_matches[:4]:
        sel = re.sub(r"\s+", " ", rm.group(1)).strip()
        body = rm.group(2)
        notes.append(f"**Blok styling `{sel}`** — mengatur tampilan visual untuk elemen yang memakai selector `{sel}`:")
        prop_pairs = re.findall(r"([a-z-]+)\s*:\s*([^;}\n]+)", body, re.IGNORECASE)
        for prop, val in prop_pairs[:12]:
            p_low = prop.strip().lower()
            v_clean = val.strip()
            tpl = _CSS_PROP_EXPLANATIONS.get(p_low)
            if tpl:
                extra = " (`auto` menengahkan elemen secara horizontal)" if p_low == "margin" and "auto" in v_clean.lower() else ""
                notes.append(f"  - `{p_low}: {v_clean}` → {tpl.format(val=v_clean)}{extra}.")
            else:
                notes.append(f"  - `{p_low}: {v_clean}` → mengatur properti `{p_low}` ke `{v_clean}`.")
    return notes


def _explain_dart_flutter_snippet(snippet_text: str) -> list[str]:
    """Penjelasan mendalam lokal untuk potongan kode Dart / Flutter termasuk BLoC & Cubit."""
    notes: list[str] = []

    # 1. Deteksi Cubit / BLoC / State class
    cubit_m = re.search(r"class\s+(\w+)\s+extends\s+Cubit<([^>]+)>", snippet_text)
    if cubit_m:
        notes.append(
            f"Mendefinisikan **`{cubit_m.group(1)}`** sebagai **Cubit** (`flutter_bloc`) yang mengelola state bertipe **`{cubit_m.group(2)}`** — memanggil method secara langsung lalu memancarkan state baru lewat `emit(...)`."
        )

    bloc_m = re.search(r"class\s+(\w+)\s+extends\s+Bloc<([^,>]+),\s*([^>]+)>", snippet_text)
    if bloc_m:
        notes.append(
            f"Mendefinisikan **`{bloc_m.group(1)}`** sebagai **BLoC** yang menerima event **`{bloc_m.group(2).strip()}`** dan menghasilkan state **`{bloc_m.group(3).strip()}`**."
        )

    on_events = re.findall(r"\bon<(\w+)>\s*\(", snippet_text)
    if on_events:
        notes.append(
            "Mendaftarkan handler event BLoC (`on<Event>`): "
            + ", ".join(f"`{ev}`" for ev in dict.fromkeys(on_events))
            + "."
        )

    # 2. Deteksi emit() & copyWith() & isClosed
    emits = re.findall(r"\bemit\s*\(([^;]{1,120})\)", snippet_text, re.DOTALL)
    if emits:
        previews = [re.sub(r"\s+", " ", e).strip()[:70] for e in emits[:4]]
        notes.append(
            f"Memanggil **`emit(...)`** ({len(emits)}x) untuk memancarkan state baru ke UI (`BlocBuilder`/`BlocListener` otomatis bereaksi): "
            + "; ".join(f"`emit({p})`" for p in previews)
            + "."
        )
        if "await " in snippet_text and "isClosed" not in snippet_text:
            notes.append(
                "**Catatan Keamanan Cubit/BLoC:** Ada `emit(...)` bersama `await` tanpa cek `if (isClosed) return;` — bila halaman ditutup sebelum `await` selesai, `flutter_bloc` dapat melempar error `Cannot emit new states after calling close`."
            )

    if "copyWith(" in snippet_text:
        notes.append(
            "Menggunakan **`copyWith(...)`** untuk membuat salinan state baru secara **immutable** (hanya mengganti field tertentu sambil mempertahankan field state lainnya)."
        )

    # 3. Deteksi Widget BLoC/Cubit & context.read/watch/select
    for widget_name, desc in (
        ("BlocProvider", "menyediakan/menginjeksi instance Cubit/BLoC ke widget tree di bawahnya"),
        ("MultiBlocProvider", "menginjeksi beberapa Cubit/BLoC sekaligus ke widget tree"),
        ("BlocBuilder", "membangun ulang (rebuild) UI otomatis setiap kali state Cubit/BLoC berubah"),
        ("BlocListener", "menjalankan efek samping sekali (SnackBar, navigasi, dialog) saat state berubah tanpa me-rebuild UI"),
        ("BlocConsumer", "menggabungkan `listener` (efek samping) dan `builder` (rebuild UI) dalam satu widget"),
        ("BlocSelector", "memantau hanya 1 properti spesifik dari state agar rebuild UI lebih hemat"),
    ):
        m_w = re.search(rf"\b{widget_name}(?:<([^>]+)>)?\s*\(", snippet_text)
        if m_w:
            generics = f"<{m_w.group(1)}>" if m_w.group(1) else ""
            notes.append(f"Menggunakan **`{widget_name}{generics}`** untuk {desc}.")

    read_m = re.findall(r"context\.read<([^>]+)>\(\)(?:\.(\w+))?", snippet_text)
    if read_m:
        items = [f"`context.read<{t}>()" + (f".{m}()`" if m else "`") for t, m in read_m[:4]]
        notes.append(
            "Memanggil " + ", ".join(items) + " — mengambil instance Cubit/BLoC **tanpa** mendengarkan rebuild (tepat dipakai di dalam `onPressed`/callback)."
        )

    watch_m = re.findall(r"context\.(watch|select)<([^>]+)>\(", snippet_text)
    if watch_m:
        items = [f"`context.{fn}<{t}>(...)`" for fn, t in watch_m[:4]]
        notes.append(
            "Memantau perubahan state secara reaktif lewat " + ", ".join(items) + " (otomatis memicu rebuild `build()` saat nilai berubah)."
        )

    # 4. State class (Equatable / sealed / freezed)
    state_cls = re.search(r"(sealed|abstract|final)?\s*class\s+(\w+State\w*|\w+)\s+extends\s+Equatable", snippet_text)
    if state_cls:
        notes.append(
            f"Mendefinisikan state **`{state_cls.group(2)}`** dengan **`Equatable`** (membandingkan isi `props` agar UI tidak rebuild sia-sia bila nilai state sama)."
        )
    elif re.search(r"\bsealed\s+class\s+(\w+)", snippet_text):
        sc = re.search(r"\bsealed\s+class\s+(\w+)", snippet_text)
        if sc:
            notes.append(
                f"Mendefinisikan **`sealed class {sc.group(1)}`** (Dart 3) sehingga `switch` pada semua turunan state dijamin exhaustive oleh compiler."
            )

    # 5. Widget Flutter & Lifecycle umum
    w_cls = re.search(r"class\s+(\w+)\s+extends\s+(StatelessWidget|StatefulWidget|State<\w+>)", snippet_text)
    if w_cls:
        notes.append(f"Mendefinisikan komponen UI Flutter **`{w_cls.group(1)}`** (`{w_cls.group(2)}`).")

    if re.search(r"\bsetState\s*\(", snippet_text):
        notes.append("Memanggil **`setState()`** untuk memperbarui state lokal `StatefulWidget` dan memicu rebuild UI.")
    if re.search(r"\b(?:Future|async|await)\b", snippet_text):
        notes.append("Menjalankan operasi **asynchronous** (`Future`/`async`/`await`, mis. panggil UseCase, Repository, atau HTTP API).")
    if re.search(r"\.fold\s*\(", snippet_text):
        notes.append("Memakai pola **`fold(failure, data)`** (functional error handling ala `dartz`/`fpdart`) untuk memisahkan cabang gagal (`Left`) dan sukses (`Right`).")
    if re.search(r"\btry\s*\{", snippet_text) and re.search(r"\bcatch\b", snippet_text):
        notes.append("Memiliki blok **`try / catch`** untuk menangkap exception agar aplikasi tidak crash.")

    # Fungsi/method Dart yang didefinisikan di potongan
    methods = re.findall(r"(?:Future<[^>]+>|void|Widget|Stream<[^>]+>|bool|String|int)\s+([a-zA-Z_]\w*)\s*\(([^)]*)\)", snippet_text)
    if methods:
        m_list = [f"`{name}({params.strip()[:35]})`" for name, params in methods[:6] if name != "build"]
        if m_list:
            notes.append("Method yang didefinisikan: " + ", ".join(m_list) + ".")

    return notes


def _explain_kotlin_snippet(snippet_text: str) -> list[str]:
    """Penjelasan mendalam lokal untuk potongan kode Kotlin / Android / Jetpack Compose."""
    notes: list[str] = []
    if "@Composable" in snippet_text:
        comps = re.findall(r"@Composable\s+(?:private\s+)?fun\s+(\w+)", snippet_text)
        notes.append(
            "Komponen UI **Jetpack Compose** (`@Composable`)"
            + (": " + ", ".join(f"`{c}()`" for c in comps[:4]) if comps else "")
            + "."
        )
    if "remember" in snippet_text or "mutableStateOf" in snippet_text:
        notes.append("Menyimpan state reaktif UI Compose dengan `remember` / `mutableStateOf` (otomatis recomposition saat nilai berubah).")
    if "StateFlow" in snippet_text or "MutableStateFlow" in snippet_text:
        notes.append("Mengelola state reaktif aliran data menggunakan **`StateFlow` / `MutableStateFlow`** (Kotlin Coroutines).")
    if "viewModelScope" in snippet_text or "suspend fun" in snippet_text or "Dispatchers." in snippet_text:
        notes.append("Menjalankan pekerjaan asynchronous menggunakan **Kotlin Coroutines** (`suspend` / `viewModelScope` / `Dispatchers`).")
    if "MethodChannel" in snippet_text:
        notes.append("Menjembatani komunikasi native Android Kotlin dengan Flutter melalui **`MethodChannel`**.")
    return notes


def _explain_generic_snippet(snippet_text: str, lang: str) -> list[str]:
    """Penjelasan struktural lintas bahasa (CSS, HTML, Dart/Flutter/Cubit, Kotlin, JS/TS, Go, Rust, JSON)."""
    notes: list[str] = []
    if lang == "dart":
        dart_notes = _explain_dart_flutter_snippet(snippet_text)
        if dart_notes:
            return dart_notes

    if lang == "kotlin":
        kt_notes = _explain_kotlin_snippet(snippet_text)
        if kt_notes:
            return kt_notes

    if lang in ("css", "scss"):
        return _explain_css_rules(snippet_text)

    if lang == "json":
        keys = re.findall(r'"([^"]+)"\s*:', snippet_text)
        if keys:
            uniq = list(dict.fromkeys(keys))[:10]
            notes.append("Objek JSON dengan key utama: " + ", ".join(f"`{k}`" for k in uniq) + ".")
        return notes

    if lang in ("html", "htm"):
        tags = list(dict.fromkeys(t.lower() for t in re.findall(r"<([a-zA-Z][a-zA-Z0-9]*)\b", snippet_text)))[:10]
        if tags:
            notes.append("Elemen HTML yang dipilih: " + ", ".join(f"`<{t}>`" for t in tags) + ".")
        # Jika potongan adalah blok CSS di dalam file .html (seperti `.card { ... }` di <style>)
        if not tags and ("{" in snippet_text or re.search(r"[a-z-]+\s*:\s*[^;]+;", snippet_text)):
            css_notes = _explain_css_rules(snippet_text)
            if css_notes:
                notes.extend(css_notes)
                return notes
        elif "<style" in snippet_text.lower() or "{" in snippet_text:
            css_notes = _explain_css_rules(snippet_text)
            if css_notes:
                notes.extend(css_notes)
        if "<script" in snippet_text.lower() or "addEventListener" in snippet_text or "fetch(" in snippet_text:
            if "fetch(" in snippet_text:
                notes.append("Mengambil data secara asynchronous menggunakan **`fetch(...)`** (HTTP/file lokal).")
            if "addEventListener" in snippet_text:
                notes.append("Menambahkan **event listener** JavaScript untuk merespons interaksi pengguna (mis. klik tombol).")
            else:
                notes.append("Mengandung logika JavaScript / manipulasi DOM.")
        return notes

    defs = re.findall(r"\b(?:class|struct|interface|enum|fun|func|fn|function|def|Widget)\s+([A-Za-z_]\w*)", snippet_text)
    if defs:
        notes.append("Deklarasi/simbol yang didefinisikan: " + ", ".join(f"`{d}`" for d in list(dict.fromkeys(defs))[:8]) + ".")

    calls = re.findall(r"\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?)\s*\(", snippet_text)
    ignore_kw = {"if", "for", "while", "switch", "catch", "return", "when", "sizeof", "typeof"}
    uniq_calls = [c for c in dict.fromkeys(calls) if c.lower() not in ignore_kw][:8]
    if uniq_calls:
        notes.append("Fungsi / method yang dipanggil: " + ", ".join(f"`{c}()`" for c in uniq_calls) + ".")

    if re.search(r"\b(async|await|Future|suspend|Coroutine|Promise|then)\b", snippet_text):
        notes.append("Menggunakan alur **asynchronous** (`async`/`await`/`Future`/`Promise`).")
    if re.search(r"\b(try|catch|except|throw|finally)\b", snippet_text):
        notes.append("Memiliki blok penanganan error (`try`/`catch`).")
    if re.search(r"\breturn\b", snippet_text):
        notes.append("Mengembalikan nilai keluaran (`return`).")

    return notes


def format_snippet_ref(snippet: dict[str, Any]) -> str:
    """Memformat label referensi mirip Antigravity: `server.py#L2000-2008`."""
    fname = str(snippet.get("fileName") or "file")
    s_line = int(snippet.get("startLine") or 1)
    e_line = int(snippet.get("endLine") or s_line)
    return f"{fname}#L{s_line}-{e_line}" if e_line > s_line else f"{fname}#L{s_line}"


def format_snippet_rag_context(
    snippets: list[dict[str, Any]],
    max_chars: int = 1600,
) -> str:
    """Menyusun potongan kode terpilih bernomor baris asli + konteks sekitar untuk Ollama RAG."""
    blocks: list[str] = []
    for sn in snippets[:3]:
        ref = format_snippet_ref(sn)
        lang = _detect_lang_from_name(str(sn.get("fileName") or ""), str(sn.get("languageId") or ""))
        s_line = int(sn.get("startLine") or 1)
        raw_code = str(sn.get("content") or "").replace("\r\n", "\n")
        numbered = "\n".join(
            f"{s_line + i} | {ln}" for i, ln in enumerate(raw_code.splitlines())
        )
        block = f"POTONGAN KODE TERPILIH USER (`{ref}`, bahasa: {lang}):\n{numbered}"

        # Tambahkan konteks fungsi/header 5 baris di atas bila file lokal dapat dibaca
        fpath = str(sn.get("filePath") or "").strip()
        if fpath and s_line > 1:
            p = Path(fpath)
            if p.exists() and p.is_file() and p.stat().st_size <= 300_000:
                try:
                    all_lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
                    ctx_start = max(1, s_line - 6)
                    ctx_before = "\n".join(
                        f"{ln_no} | {all_lines[ln_no - 1]}"
                        for ln_no in range(ctx_start, min(s_line, len(all_lines) + 1))
                        if all_lines[ln_no - 1].strip()
                    )
                    if ctx_before:
                        block = f"KONTEKS BARIS SEBELUMNYA (`{sn.get('fileName')}`):\n{ctx_before}\n\n{block}"
                except OSError:
                    pass
        blocks.append(block)

    return "\n\n---\n\n".join(blocks)[:max_chars]


def analyze_selected_snippets(
    message: str,
    snippets: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Menganalisis 1 atau beberapa potongan kode terpilih user untuk Opsi 1 (Classic Local)."""
    if not snippets:
        return None

    primary = snippets[0]
    fname = str(primary.get("fileName") or "file")
    lang = _detect_lang_from_name(fname, str(primary.get("languageId") or ""))
    sections: list[str] = []

    for sn in snippets[:3]:
        ref = format_snippet_ref(sn)
        sn_lang = _detect_lang_from_name(str(sn.get("fileName") or ""), str(sn.get("languageId") or ""))
        sn_code = str(sn.get("content") or "").replace("\r\n", "\n").strip("\n")
        sn_lines = sn_code.splitlines()
        s_line = int(sn.get("startLine") or 1)
        e_line = int(sn.get("endLine") or (s_line + max(0, len(sn_lines) - 1)))

        notes = _explain_python_ast(sn_code) if sn_lang == "python" else []
        if not notes:
            notes = _explain_generic_snippet(sn_code, sn_lang)

        header = f"**Analisis Potongan Kode `{ref}`** (`{sn_lang}`, {len(sn_lines)} baris: L{s_line}–L{e_line}):"
        if notes:
            bullet_md = "\n".join(n if n.lstrip().startswith("- ") else f"- {n}" for n in notes)
        else:
            bullet_md = f"- Potongan `{len(sn_lines)}` baris kode pada `{ref}` telah dibaca."

        sections.append(f"{header}\n{bullet_md}")

    # Jika user menanyakan jumlah baris di potongan tersebut
    if re.search(r"\b(berapa\s+(?:baris|line)|jumlah\s+(?:baris|line))\b", message or "", re.IGNORECASE):
        total_sel = sum(len(str(s.get("content") or "").splitlines()) for s in snippets)
        sections.insert(0, f"Total potongan kode yang dipilih: **{total_sel} baris** dari {len(snippets)} pilihan.")

    sections.append(
        "*Tip: Aktifkan mode **`Ollama`** atau **`Compare`** bila ingin penjelasan mendalam, refactor otomatis, atau diskusi lanjutan tentang potongan kode ini.*"
    )

    return {
        "answer": "\n\n".join(sections),
        "language": lang,
        "refs": [format_snippet_ref(s) for s in snippets[:3]],
    }


