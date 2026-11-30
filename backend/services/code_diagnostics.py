"""Auditor Statis & Auto-Fixer Kode Lokal 100% Offline (0 LLM, < 10 ms).

Mendeteksi masalah nyata langsung dari potongan kode terpilih (`Ctrl+L`), file `@terlampir`,
serta error/warning langsung dari VS Code (`vscode.languages.getDiagnostics`):
1. Deklarasi fungsi / class / struct duplikat beserta nomor baris pastinya.
2. Statement `import` duplikat dan `import` yang salah posisi (ditulis di bawah class/fungsi).
3. Ketidakseimbangan kurung kurawal `{}` atau `SyntaxError` Python (`ast`).
4. Diagnostik compiler/linter nyata dari VS Code.
5. Auto-fix deterministik 100% offline (`hapus duplikat` / `rapikan` / `perbaiki import`)
   yang menghapus blok duplikat dan mengangkat seluruh `import` unik ke atas file secara bersih.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

_DIAGNOSTIC_QUERY_RE = re.compile(
    r"\b(?:kenapa|mengapa|kok|duplikat|duplicate|dobel|double|kembar|terulang|berulang|"
    r"merah|error|eror|masalah|bug|salah|aneh|berantakan|begini|gini|begitu|gitu|"
    r"rusak|gagal|warning|lint|issue|problem|bentrok|konflik)\b",
    re.IGNORECASE,
)

_CLEANUP_FIX_RE = re.compile(
    r"(?:\b(?:hapus(?:kan)?|buang|bersih(?:kan)?|hilang(?:kan)?|perbaiki|fix|rapikan|rapiin|"
    r"beres(?:in|kan)?|betul(?:in|kan)?|satukan|dedup)\b.*\b(?:duplikat|duplicate|dobel|double|"
    r"kembar|import|error|eror|merah|masalah|kode|file|ini|semua|disini|di\s+sini|atas)\b|"
    r"^\s*(?:tolong\s+|coba\s+|bantu\s+)?(?:rapikan|rapiin|beresin|bereskan|hapus\s+duplikat|"
    r"perbaiki\s+(?:duplikat|import|kode|file|error|ini)?|fix(?:\s+all|\s+this|\s+it)?)\s*[.!?]?\s*$)",
    re.IGNORECASE,
)

_IMPORT_LINE_RE = re.compile(
    r"^\s*(?:import\s+['\"][^'\"]+['\"]\s*;|"
    r"import\s+[\w*{},\s]+from\s+['\"][^'\"]+['\"]\s*;?|"
    r"import\s+[\w.]+(?:\s+as\s+\w+)?\s*;?|"
    r"from\s+[\w.]+\s+import\s+.+|"
    r"use\s+[\w:{}*,\s]+;|"
    r"#include\s+[<\"][^>\"]+[>\"])\s*$"
)

_TOP_HEADER_ALLOWED_RE = re.compile(
    r"^\s*(?:$|//|/\*|\*|#|library\b|package\b|part\b|export\b|'use strict'|\"use strict\")"
)

_TOP_IMPORT_LANGS = {"dart", "java", "kotlin", "go", "javascript", "typescript", "swift"}

_SYMBOL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "class",
        re.compile(
            r"^\s*(?:export\s+)?(?:abstract\s+|sealed\s+|final\s+|base\s+|data\s+|open\s+|public\s+|private\s+|internal\s+)*"
            r"(?:class|enum|mixin|interface|struct|trait)\s+([A-Za-z_][A-Za-z0-9_]*)\b"
        ),
    ),
    ("function", re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")),
    (
        "function",
        re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\("),
    ),
    ("function", re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\(")),
    ("function", re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*[<(]")),
    (
        "function",
        re.compile(
            r"^\s*(?:suspend\s+|private\s+|public\s+|internal\s+|override\s+)*fun\s+(?:<[^>]+>\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\("
        ),
    ),
    (
        "function",
        re.compile(
            r"^\s*(?:static\s+|override\s+|final\s+|async\s+|public\s+|private\s+|protected\s+)*"
            r"(?:[A-Za-z_][A-Za-z0-9_<>, ?\[\]]+)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\("
        ),
    ),
)

_RESERVED_WORDS = {
    "if", "for", "while", "switch", "catch", "return", "throw", "else", "try",
    "new", "const", "final", "var", "let", "await", "yield", "super", "this", "case",
}


def is_diagnostic_question(message: str) -> bool:
    """True bila user menanyakan kenapa/error/duplikat/masalah pada kode."""
    msg = (message or "").strip()
    if not msg:
        return False
    return bool(_DIAGNOSTIC_QUERY_RE.search(msg))


def is_cleanup_fix_request(message: str) -> bool:
    """True bila user meminta membersihkan duplikat / merapikan import / memperbaiki kode."""
    msg = (message or "").strip()
    if not msg:
        return False
    return bool(_CLEANUP_FIX_RE.search(msg))


def _strip_comments_and_strings(line: str) -> str:
    cleaned = re.sub(r"//.*$", "", line)
    cleaned = re.sub(r"'(?:\\.|[^'\\])*'", "''", cleaned)
    cleaned = re.sub(r'"(?:\\.|[^"\\])*"', '""', cleaned)
    return cleaned


def _match_symbol_decl(line: str) -> tuple[str, str] | None:
    stripped = line.strip()
    if not stripped or stripped.startswith(("//", "#", "*", "/*", "return ", "throw ", "if ", "for ", "while ")):
        return None
    for kind, pat in _SYMBOL_PATTERNS:
        m = pat.match(line)
        if not m:
            continue
        name = m.group(1)
        if name.lower() in _RESERVED_WORDS:
            continue
        # Hindari mencocokkan assignment seperti `final x = readJsonFile();`
        before = line[: m.start(1)]
        if "=" in before and not re.match(r"^\s*(?:class|function|def|func|fn|fun)\b", stripped):
            continue
        return kind, name
    return None


def _find_brace_block_end(lines: list[str], start_idx: int) -> int:
    depth = 0
    seen_open = False
    for i in range(start_idx, len(lines)):
        cleaned = _strip_comments_and_strings(lines[i])
        for ch in cleaned:
            if ch == "{":
                depth += 1
                seen_open = True
            elif ch == "}":
                depth -= 1
        if seen_open and depth <= 0:
            return i
        if not seen_open and i == start_idx and re.search(r"=>.*;\s*$", cleaned):
            return i
    return start_idx


def _find_python_block_end(lines: list[str], start_idx: int) -> int:
    base_indent = len(lines[start_idx]) - len(lines[start_idx].lstrip(" \t"))
    end_idx = start_idx
    for i in range(start_idx + 1, len(lines)):
        raw = lines[i]
        if not raw.strip():
            continue
        indent = len(raw) - len(raw.lstrip(" \t"))
        if indent <= base_indent:
            break
        end_idx = i
    return end_idx


def _load_full_text_if_available(file_path: str, attached_files: list[dict[str, Any]] | None = None) -> str | None:
    fp = (file_path or "").strip()
    if attached_files and fp:
        for af in attached_files:
            if str(af.get("filePath") or "").strip() == fp and isinstance(af.get("content"), str):
                return af["content"]
    if fp:
        p = Path(fp)
        try:
            if p.exists() and p.is_file() and p.stat().st_size <= 300_000:
                return p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            pass
    return None


def audit_code_issues(
    code: str,
    language: str,
    *,
    start_line: int = 1,
    file_name: str = "",
    file_path: str = "",
    full_file_content: str | None = None,
    ide_diagnostics: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Memindai kode secara deterministik untuk duplikat simbol, import salah posisi, & error IDE."""
    lang = (language or "").strip().lower()
    norm_snippet = (code or "").replace("\r\n", "\n")
    sn_lines = norm_snippet.splitlines()
    end_line = start_line + max(0, len(sn_lines) - 1)

    scan_text = (full_file_content or "").replace("\r\n", "\n") if full_file_content else norm_snippet
    scan_offset = 1 if full_file_content else max(1, int(start_line or 1))
    lines = scan_text.splitlines()

    # 1. Deteksi import duplikat & import salah posisi
    import_occurrences: dict[str, list[int]] = {}
    misplaced_imports: list[dict[str, Any]] = []
    seen_non_import_code = bool(not full_file_content and start_line > 5)
    for idx, line in enumerate(lines):
        ln_no = scan_offset + idx
        if _IMPORT_LINE_RE.match(line):
            stmt = line.strip()
            import_occurrences.setdefault(stmt, []).append(ln_no)
            if lang in _TOP_IMPORT_LANGS and seen_non_import_code:
                misplaced_imports.append({"statement": stmt, "line": ln_no})
            continue
        if not _TOP_HEADER_ALLOWED_RE.match(line):
            seen_non_import_code = True

    duplicate_imports = [
        {"statement": stmt, "lines": lns}
        for stmt, lns in import_occurrences.items()
        if len(lns) >= 2
    ]

    # 2. Deteksi deklarasi simbol (fungsi / class) duplikat di level top-level
    symbol_occurrences: dict[str, dict[str, Any]] = {}
    if lang == "python":
        try:
            tree = ast.parse(scan_text)
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    kind = "class" if isinstance(node, ast.ClassDef) else "function"
                    entry = symbol_occurrences.setdefault(node.name, {"name": node.name, "kind": kind, "lines": []})
                    entry["lines"].append(scan_offset + node.lineno - 1)
        except SyntaxError:
            pass

    if not symbol_occurrences:
        brace_depth = 0
        for idx, line in enumerate(lines):
            ln_no = scan_offset + idx
            if brace_depth == 0:
                decl = _match_symbol_decl(line)
                if decl:
                    kind, name = decl
                    entry = symbol_occurrences.setdefault(name, {"name": name, "kind": kind, "lines": []})
                    entry["lines"].append(ln_no)
            cleaned = _strip_comments_and_strings(line)
            brace_depth = max(0, brace_depth + cleaned.count("{") - cleaned.count("}"))

    duplicate_symbols = [
        info for info in symbol_occurrences.values() if len(info["lines"]) >= 2
    ]

    # 3. Cek error sintaks Python atau ketidakseimbangan kurung kurawal
    syntax_issues: list[str] = []
    if lang == "python":
        try:
            ast.parse(scan_text)
        except SyntaxError as exc:
            err_ln = scan_offset + (exc.lineno or 1) - 1
            syntax_issues.append(f"Baris **L{err_ln}**: `SyntaxError` — {exc.msg}")
    elif lang in ("dart", "javascript", "typescript", "java", "kotlin", "go", "rust", "php", "css", "scss", "c", "cpp", "csharp"):
        opens = 0
        closes = 0
        for line in lines:
            cleaned = _strip_comments_and_strings(line)
            opens += cleaned.count("{")
            closes += cleaned.count("}")
        if opens != closes:
            diff = abs(opens - closes)
            kind_txt = "kekurangan `}` penutup" if opens > closes else "kelebihan `}` penutup"
            syntax_issues.append(f"Kurung kurawal tidak seimbang ({kind_txt} sebanyak `{diff}`).")

    # 4. Saring diagnostik asli dari VS Code IDE (vscode.languages.getDiagnostics)
    matched_ide: list[dict[str, Any]] = []
    if ide_diagnostics:
        fp_norm = (file_path or "").strip()
        fn_low = (file_name or "").strip().lower()
        for d in ide_diagnostics:
            if not isinstance(d, dict):
                continue
            d_fp = str(d.get("filePath") or "").strip()
            d_fn = str(d.get("fileName") or "").strip().lower()
            if (fp_norm and d_fp == fp_norm) or (fn_low and d_fn == fn_low):
                matched_ide.append(
                    {
                        "line": int(d.get("line") or 1),
                        "severity": str(d.get("severity") or "error"),
                        "message": str(d.get("message") or "").strip(),
                        "source": str(d.get("source") or "").strip(),
                    }
                )
        # Prioritaskan error di dalam rentang pilihan user
        in_range = [d for d in matched_ide if start_line <= d["line"] <= end_line]
        out_range = [d for d in matched_ide if not (start_line <= d["line"] <= end_line)]
        matched_ide = (in_range + out_range)[:8]

    has_issues = bool(duplicate_symbols or duplicate_imports or misplaced_imports or syntax_issues or matched_ide)
    can_auto_fix = bool(duplicate_symbols or duplicate_imports or misplaced_imports)

    return {
        "has_issues": has_issues,
        "can_auto_fix": can_auto_fix,
        "duplicate_symbols": duplicate_symbols,
        "duplicate_imports": duplicate_imports,
        "misplaced_imports": misplaced_imports,
        "syntax_issues": syntax_issues,
        "ide_errors": matched_ide,
        "language": lang,
    }


def format_audit_markdown(
    audit: dict[str, Any],
    ref_label: str,
    *,
    include_fix_hint: bool = True,
) -> str:
    """Merangkai penjelasan masalah kode dengan nomor baris pasti bergaya Antigravity."""
    lines_out: list[str] = []
    lang = audit.get("language") or "code"

    dup_syms = audit.get("duplicate_symbols") or []
    dup_imps = audit.get("duplicate_imports") or []
    mis_imps = audit.get("misplaced_imports") or []
    syn_errs = audit.get("syntax_issues") or []
    ide_errs = audit.get("ide_errors") or []

    if dup_syms:
        lines_out.append("**1. Deklarasi Fungsi / Class Duplikat:**")
        for sym in dup_syms[:6]:
            ln_tags = ", ".join(f"**L{ln}**" for ln in sym["lines"])
            lines_out.append(
                f"- {sym['kind'].capitalize()} **`{sym['name']}`** dideklarasikan **{len(sym['lines'])} kali** "
                f"(di baris {ln_tags}) — menyebabkan error *duplicate definition*."
            )

    if dup_imps or mis_imps:
        idx_lbl = "2." if dup_syms else "1."
        lines_out.append(f"**{idx_lbl} Statement `import` Duplikat / Salah Posisi:**")
        for imp in dup_imps[:6]:
            ln_tags = ", ".join(f"**L{ln}**" for ln in imp["lines"])
            lines_out.append(f"- `{imp['statement']}` ditulis berulang di baris {ln_tags}.")
        if mis_imps:
            bad_lines = ", ".join(f"**L{m['line']}**" for m in mis_imps[:8])
            lines_out.append(
                f"- Terdapat **{len(mis_imps)} baris `import`** di posisi salah ({bad_lines}), yaitu di bawah deklarasi kode sebelumnya. "
                f"Pada **`{lang}`**, semua `import` **wajib berada di bagian paling atas file** — inilah penyebab garis merah pada editor."
            )

    if syn_errs:
        lines_out.append("**Masalah Sintaks Statis:**")
        for err in syn_errs[:4]:
            lines_out.append(f"- {err}")

    if ide_errs:
        lines_out.append("**Error / Warning Langsung dari Analyzer VS Code:**")
        for d in ide_errs[:6]:
            src = f" ({d['source']})" if d.get("source") else ""
            lines_out.append(f"- **L{d['line']}** [`{d['severity']}`{src}]: {d['message']}")

    if not lines_out:
        return ""

    header = f"**Diagnosis Masalah pada `{ref_label}`** (`{lang}`):"
    parts = [header, "\n".join(lines_out)]

    if dup_syms or mis_imps:
        parts.append(
            "**Penyebabnya:** Potongan kode beserta `import`-nya sebelumnya ditempel berulang kali ke bagian bawah file "
            "(bukan diganti *in-place* di baris aslinya)."
        )

    if include_fix_hint and audit.get("can_auto_fix"):
        parts.append(
            "**Perbaikan Instan (100% Lokal):** Ketik **`hapus duplikat`** atau **`rapikan`** di chat ini "
            "untuk menghapus fungsi duplikat dan memindahkan semua `import` unik ke atas file secara otomatis (dengan preview Diff + Accept/Reject)."
        )

    return "\n\n".join(parts)


def auto_fix_duplicates_and_imports(full_content: str, language: str) -> dict[str, Any] | None:
    """Menghapus blok simbol duplikat & mengangkat semua `import` unik ke paling atas file secara deterministik."""
    lang = (language or "").strip().lower()
    norm = (full_content or "").replace("\r\n", "\n")
    if not norm.strip():
        return None

    lines = norm.splitlines()
    collected_imports: list[str] = []
    seen_imports: set[str] = set()
    removed_import_lines = 0

    # Langkah 1: Kumpulkan seluruh `import` unik & bersihkan dari posisi tersebar
    no_import_lines: list[str] = []
    if lang in _TOP_IMPORT_LANGS or lang == "python":
        for idx, line in enumerate(lines):
            if _IMPORT_LINE_RE.match(line):
                stmt = line.strip()
                if stmt not in seen_imports:
                    seen_imports.add(stmt)
                    collected_imports.append(stmt)
                else:
                    removed_import_lines += 1
                # Jika berada di bawah baris kode sebelumnya, catat juga sebagai import yang dipindahkan
                if idx > 0 and any(not _TOP_HEADER_ALLOWED_RE.match(prev) and not _IMPORT_LINE_RE.match(prev) for prev in lines[:idx]):
                    removed_import_lines += 1
                continue
            no_import_lines.append(line)
    else:
        no_import_lines = list(lines)

    # Langkah 2: Hapus blok deklarasi top-level yang duplikat (pertahankan definisi pertama)
    seen_symbols: set[str] = set()
    removed_symbols: list[str] = []
    cleaned_lines: list[str] = []
    brace_depth = 0
    i = 0
    while i < len(no_import_lines):
        line = no_import_lines[i]
        if brace_depth == 0:
            decl = _match_symbol_decl(line)
            if decl:
                _, sym_name = decl
                if sym_name in seen_symbols:
                    end_idx = (
                        _find_python_block_end(no_import_lines, i)
                        if lang == "python"
                        else _find_brace_block_end(no_import_lines, i)
                    )
                    removed_symbols.append(sym_name)
                    i = end_idx + 1
                    continue
                seen_symbols.add(sym_name)
        cleaned_lines.append(line)
        cleaned_scan = _strip_comments_and_strings(line)
        brace_depth = max(0, brace_depth + cleaned_scan.count("{") - cleaned_scan.count("}"))
        i += 1

    # Langkah 3: Susun ulang header (package/library/komentar pembuka) + blok import bersih + body
    header_lines: list[str] = []
    body_start = 0
    while body_start < len(cleaned_lines):
        ln = cleaned_lines[body_start]
        if _TOP_HEADER_ALLOWED_RE.match(ln):
            header_lines.append(ln)
            body_start += 1
            continue
        break
    while header_lines and not header_lines[-1].strip():
        header_lines.pop()

    body_lines = cleaned_lines[body_start:]
    while body_lines and not body_lines[0].strip():
        body_lines.pop(0)

    final_parts: list[str] = []
    if header_lines:
        final_parts.extend(header_lines)
        final_parts.append("")
    if collected_imports:
        final_parts.extend(collected_imports)
        final_parts.append("")
    final_parts.extend(body_lines)

    # Rapikan baris kosong berlebih (>= 3 baris kosong berurutan -> maksimal 1)
    compacted: list[str] = []
    blank_run = 0
    for ln in final_parts:
        if not ln.strip():
            blank_run += 1
            if blank_run <= 1:
                compacted.append("")
        else:
            blank_run = 0
            compacted.append(ln)

    fixed_code = "\n".join(compacted).rstrip() + "\n"
    if fixed_code == (norm.rstrip() + "\n"):
        return None

    actions: list[str] = []
    if removed_symbols:
        uniq_rm = list(dict.fromkeys(removed_symbols))
        actions.append(
            f"menghapus **{len(removed_symbols)} blok duplikat** ({', '.join(f'`{s}`' for s in uniq_rm)})"
        )
    if collected_imports and removed_import_lines > 0:
        actions.append(
            f"merapikan & mengangkat **{len(collected_imports)} `import` unik** ke bagian paling atas file"
        )
    summary = "Berhasil " + " serta ".join(actions) + "." if actions else "Berhasil merapikan struktur file."

    return {
        "fixed_code": fixed_code,
        "removed_symbols": removed_symbols,
        "hoisted_imports": collected_imports,
        "summary": summary,
    }


def build_local_code_diagnostic_or_fix(
    message: str,
    *,
    selected_snippets: list[dict[str, Any]],
    attached_files: list[dict[str, Any]],
    ide_diagnostics: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Entry point terpadu untuk handler Classic Local (diagnosis masalah & auto-fix duplikat/import)."""
    wants_fix = is_cleanup_fix_request(message)
    wants_diag = is_diagnostic_question(message)

    target_file_name = ""
    target_file_path = ""
    target_lang = "plaintext"
    target_code = ""
    start_line = 1
    ref_label = ""
    full_content: str | None = None

    if selected_snippets:
        sn = selected_snippets[0]
        target_file_name = str(sn.get("fileName") or "file")
        target_file_path = str(sn.get("filePath") or "")
        target_lang = str(sn.get("languageId") or Path(target_file_name).suffix.lstrip(".") or "plaintext").lower()
        target_code = str(sn.get("content") or "")
        start_line = int(sn.get("startLine") or 1)
        end_line = int(sn.get("endLine") or start_line)
        ref_label = f"{target_file_name}#L{start_line}-{end_line}" if end_line > start_line else f"{target_file_name}#L{start_line}"
        candidate_full = _load_full_text_if_available(target_file_path, attached_files)
        # Pastikan isi file di disk tidak tertinggal dari buffer editor VS Code yang belum di-save
        if candidate_full is not None:
            norm_cand = candidate_full.replace("\r\n", "\n")
            norm_snip = target_code.replace("\r\n", "\n").strip()
            if not norm_snip or norm_snip in norm_cand:
                full_content = candidate_full
    elif attached_files:
        af = attached_files[0]
        target_file_name = str(af.get("fileName") or "file")
        target_file_path = str(af.get("filePath") or "")
        target_lang = str(af.get("languageId") or Path(target_file_name).suffix.lstrip(".") or "plaintext").lower()
        target_code = str(af.get("content") or "")
        start_line = 1
        ref_label = target_file_name
        full_content = target_code
    else:
        return None

    audit = audit_code_issues(
        target_code,
        target_lang,
        start_line=start_line,
        file_name=target_file_name,
        file_path=target_file_path,
        full_file_content=full_content,
        ide_diagnostics=ide_diagnostics,
    )

    # A. Mode Auto-Fix Deterministik ("hapus duplikat" / "rapikan" / "perbaiki import")
    if wants_fix and audit["can_auto_fix"]:
        source_to_fix = full_content if full_content is not None else target_code
        fixed = auto_fix_duplicates_and_imports(source_to_fix, target_lang)
        if fixed is not None:
            return {
                "mode": "autofix",
                "language": target_lang,
                "ref_label": ref_label,
                "file_name": target_file_name,
                "file_path": target_file_path,
                "replace_full": full_content is not None,
                "code": fixed["fixed_code"],
                "answer": (
                    f"**Auto-Fix Lokal (`{target_file_name}`):** {fixed['summary']}\n\n"
                    "- Klik **Accept** pada pratinjau diff di editor untuk menyimpan hasil bersih, atau **Reject** untuk membatalkan."
                ),
                "audit": audit,
            }

    # B. Mode Diagnosis ("kenapa banyak duplikat", "kenapa begini", "kenapa merah", dll.)
    if wants_diag and audit["has_issues"]:
        diag_md = format_audit_markdown(audit, ref_label, include_fix_hint=True)
        return {
            "mode": "diagnose",
            "language": target_lang,
            "ref_label": ref_label,
            "file_name": target_file_name,
            "file_path": target_file_path,
            "replace_full": False,
            "code": "",
            "answer": diag_md,
            "audit": audit,
        }

    # C. Jika user bertanya "kenapa begini / ada masalah apa" namun tidak ada error statis yang terdeteksi
    if wants_diag and not audit["has_issues"]:
        return {
            "mode": "diagnose_clean",
            "language": target_lang,
            "ref_label": ref_label,
            "file_name": target_file_name,
            "file_path": target_file_path,
            "replace_full": False,
            "code": "",
            "answer": (
                f"Saya sudah memeriksa **`{ref_label}`** (`{target_lang}`): tidak terdeteksi fungsi/class duplikat, "
                "`import` salah posisi, ketidakseimbangan `{ }`, maupun error merah dari analyzer VS Code pada bagian ini."
            ),
            "audit": audit,
        }

    return None
