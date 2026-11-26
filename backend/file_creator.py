"""Generator Pembuatan 1 atau Banyak File Baru Lokal (Antigravity-Style Staging).

Menangani permintaan seperti:
- "buat file baru disini index.html dan try.json"
- "bikin file baru style.css, script.js, dan data.json"
- "create new file home_page.dart"

Penting:
- Hanya aktif jika user secara eksplisit meminta membuat file baru DAN menyebut
  minimal satu nama file ber-ekstensi (`nama.ext`), sehingga tidak membajak
  pertanyaan seperti "buat fungsi baca file json".
- Mengembalikan daftar `proposed_changes` agar extension VS Code men-stage seluruh
  file sebagai preview `NEW` siap `Accept File` / `Accept All` tanpa menyentuh Web Search.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


_CREATE_FILE_INTENT_RE = re.compile(
    r"\b(?:buat(?:kan)?|bikin(?:kan)?|create|tambah(?:kan)?|generate|tulis(?:kan)?|siapkan)\s+"
    r"(?:(?:sebuah|beberapa|\d+)\s+)?file(?:\s+baru)?\b",
    re.IGNORECASE,
)

# Kata kerja pembuatan langsung tanpa perlu menyebut kata "file" (mis. "coba buat diki.js", "bikin app.py & style.css")
_DIRECT_CREATE_VERB_RE = re.compile(
    r"\b(?:buat(?:kan)?|bikin(?:kan)?|create|tambah(?:kan)?|generate|tulis(?:kan)?|siapkan)\b",
    re.IGNORECASE,
)

# Kata tanya/baca yang menandakan user bertanya teori, bukan minta membuat file di disk
_THEORY_QUESTION_RE = re.compile(
    r"^\s*(?:apa\s+(?:itu|fungsi|bedanya)|bagaimana\s+cara|gimana\s+cara|cara\s+(?:kerja|pakai|menggunakan)|jelaskan|kenapa|mengapa)\b",
    re.IGNORECASE,
)

# Tangkap nama file konkret ber-ekstensi valid (termasuk sub-path relatif seperti lib/app.dart)
_FILENAME_RE = re.compile(
    r"(?<![A-Za-z0-9_@:/-])"
    r"((?:[A-Za-z0-9_-]+/)*[A-Za-z0-9][A-Za-z0-9_.-]*\."
    r"(?:html|htm|json|css|scss|js|jsx|ts|tsx|dart|kt|kts|java|py|go|rs|"
    r"yaml|yml|xml|md|txt|sql|php|sh|env\.example|toml|gradle|swift|rb|c|cpp|h))\b",
    re.IGNORECASE,
)

_EXT_LANG_MAP: dict[str, str] = {
    ".html": "html",
    ".htm": "html",
    ".json": "json",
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
    ".yaml": "yaml",
    ".yml": "yaml",
    ".xml": "xml",
    ".md": "markdown",
    ".txt": "plaintext",
    ".sql": "sql",
    ".php": "php",
    ".sh": "bash",
    ".toml": "toml",
    ".gradle": "groovy",
    ".swift": "swift",
    ".rb": "ruby",
    ".c": "c",
    ".cpp": "cpp",
    ".h": "c",
}


def _to_pascal(name: str) -> str:
    stem = Path(name).stem
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", stem) if p]
    return "".join(p.capitalize() for p in parts) or "App"


def _starter_content(file_name: str, sibling_files: list[str]) -> tuple[str, str]:
    """Menghasilkan isi boilerplate bersih & valid sesuai ekstensi file."""
    ext = Path(file_name).suffix.lower()
    lang = _EXT_LANG_MAP.get(ext, "plaintext")
    stem = Path(file_name).stem
    pascal = _to_pascal(file_name)

    sibling_json = next((f for f in sibling_files if f.lower().endswith(".json")), None)
    sibling_css = next((f for f in sibling_files if f.lower().endswith(".css")), None)
    sibling_js = next((f for f in sibling_files if f.lower().endswith(".js")), None)

    if ext in (".html", ".htm"):
        css_link = f'  <link rel="stylesheet" href="./{sibling_css}" />\n' if sibling_css else ""
        if sibling_js:
            script_tag = f'  <script src="./{sibling_js}"></script>'
        elif sibling_json:
            script_tag = (
                "  <script>\n"
                f"    fetch('./{sibling_json}')\n"
                "      .then((res) => res.json())\n"
                "      .then((data) => {\n"
                "        document.getElementById('output').textContent = JSON.stringify(data, null, 2);\n"
                "      })\n"
                "      .catch((err) => {\n"
                "        document.getElementById('output').textContent = 'Gagal memuat data: ' + err.message;\n"
                "      });\n"
                "  </script>"
            )
        else:
            script_tag = (
                "  <script>\n"
                "    console.log('Halaman siap digunakan.');\n"
                "  </script>"
            )

        body_extra = (
            f'    <pre id="output">Memuat {sibling_json}...</pre>\n'
            if sibling_json
            else "    <p>File HTML5 baru berhasil dibuat.</p>\n"
        )
        code = (
            "<!DOCTYPE html>\n"
            '<html lang="id">\n'
            "<head>\n"
            '  <meta charset="UTF-8" />\n'
            '  <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
            f"  <title>{pascal}</title>\n"
            f"{css_link}"
            "  <style>\n"
            "    body {\n"
            "      font-family: system-ui, -apple-system, sans-serif;\n"
            "      margin: 24px;\n"
            "      background: #f8fafc;\n"
            "      color: #0f172a;\n"
            "    }\n"
            "    .container {\n"
            "      max-width: 720px;\n"
            "      margin: 0 auto;\n"
            "      padding: 20px;\n"
            "      background: #ffffff;\n"
            "      border: 1px solid #e2e8f0;\n"
            "      border-radius: 10px;\n"
            "    }\n"
            "  </style>\n"
            "</head>\n"
            "<body>\n"
            '  <main class="container">\n'
            f"    <h1>{pascal}</h1>\n"
            f"{body_extra}"
            "  </main>\n"
            f"{script_tag}\n"
            "</body>\n"
            "</html>\n"
        )
        return lang, code

    if ext == ".json":
        obj = {
            "name": stem,
            "version": "1.0.0",
            "description": f"Data JSON awal untuk {file_name}",
            "enabled": True,
            "items": [
                {"id": 1, "label": "Contoh item pertama"},
                {"id": 2, "label": "Contoh item kedua"},
            ],
        }
        return lang, json.dumps(obj, indent=2, ensure_ascii=False) + "\n"

    if ext in (".css", ".scss"):
        code = (
            ":root {\n"
            "  --bg: #f8fafc;\n"
            "  --fg: #0f172a;\n"
            "  --accent: #2563eb;\n"
            "}\n\n"
            "* {\n"
            "  box-sizing: border-box;\n"
            "}\n\n"
            "body {\n"
            "  margin: 0;\n"
            "  font-family: system-ui, -apple-system, sans-serif;\n"
            "  background: var(--bg);\n"
            "  color: var(--fg);\n"
            "}\n"
        )
        return lang, code

    if ext in (".js", ".jsx"):
        return lang, f"// {file_name}\nfunction main() {{\n  console.log('{file_name} siap dijalankan.');\n}}\n\nmain();\n"

    if ext in (".ts", ".tsx"):
        return lang, f"// {file_name}\nexport function main(): void {{\n  console.log('{file_name} siap dijalankan.');\n}}\n\nmain();\n"

    if ext == ".dart":
        code = (
            "import 'package:flutter/material.dart';\n\n"
            f"class {pascal} extends StatelessWidget {{\n"
            f"  const {pascal}({{super.key}});\n\n"
            "  @override\n"
            "  Widget build(BuildContext context) {\n"
            "    return Scaffold(\n"
            f"      appBar: AppBar(title: const Text('{pascal}')),\n"
            f"      body: const Center(child: Text('{pascal} siap digunakan')),\n"
            "    );\n"
            "  }\n"
            "}\n"
        )
        return lang, code

    if ext in (".kt", ".kts"):
        code = (
            f"class {pascal} {{\n"
            "    fun run() {\n"
            f'        println("{pascal} siap dijalankan.")\n'
            "    }\n"
            "}\n"
        )
        return lang, code

    if ext == ".py":
        code = (
            f'"""Modul {file_name}."""\n\n'
            "def main() -> None:\n"
            f'    print("{file_name} siap dijalankan.")\n\n\n'
            'if __name__ == "__main__":\n'
            "    main()\n"
        )
        return lang, code

    if ext == ".go":
        code = (
            "package main\n\n"
            'import "fmt"\n\n'
            "func main() {\n"
            f'\tfmt.Println("{file_name} siap dijalankan.")\n'
            "}\n"
        )
        return lang, code

    if ext == ".rs":
        return lang, f'fn main() {{\n    println!("{file_name} siap dijalankan.");\n}}\n'

    if ext in (".yaml", ".yml"):
        return lang, f"name: {stem}\nversion: 1.0.0\nenabled: true\n"

    if ext == ".md":
        return lang, f"# {pascal}\n\nDokumentasi awal untuk `{file_name}`.\n"

    if ext == ".sh":
        return lang, f"#!/usr/bin/env bash\nset -euo pipefail\n\necho \"{file_name} siap dijalankan.\"\n"

    return lang, f"// File baru: {file_name}\n"


def detect_create_files_request(
    message: str,
    target_dir: str | Path | None = None,
    attached_files: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Mendeteksi perintah pembuatan 1 atau lebih file baru beserta boilerplate-nya.

    Mendukung baik phrasing eksplisit ("buat file baru index.html dan try.json")
    maupun phrasing santai tanpa kata 'file' ("coba buat diki.js", "bikin app.py").
    Mengembalikan `None` bila bukan perintah buat file baru yang valid.
    """
    msg = (message or "").strip()
    if not msg:
        return None

    has_explicit_file_intent = bool(_CREATE_FILE_INTENT_RE.search(msg))
    has_direct_verb = bool(_DIRECT_CREATE_VERB_RE.search(msg))
    if not (has_explicit_file_intent or has_direct_verb):
        return None

    # Jangan tangkap pertanyaan teori ("cara buat ...", "apa itu ...") atau fungsi baca file
    if _THEORY_QUESTION_RE.search(msg):
        return None
    if re.search(r"\b(fungsi|function|method|class|widget|contoh)\s+(?:baca|read|parse|kirim|fetch)\b", msg, re.IGNORECASE):
        return None

    # Buang URL web & token @mention agar tidak salah terbaca sebagai nama file baru
    msg_clean = re.sub(r"https?://\S+", " ", msg)
    msg_clean = re.sub(r"@[A-Za-z0-9_./\\-]+", " ", msg_clean)
    attached_names = {
        str(f.get("fileName") or "").strip().lower()
        for f in (attached_files or [])
        if isinstance(f, dict) and f.get("fileName")
    }

    # Ekstrak seluruh nama file konkret ber-ekstensi
    found_names: list[str] = []
    for m in _FILENAME_RE.finditer(msg_clean):
        cand = m.group(1).strip()
        if Path(cand).name.lower() in attached_names:
            continue
        if cand not in found_names:
            found_names.append(cand)

    if not found_names:
        return None

    # Jika tidak ada kata "file", pastikan tidak ada konteks mengedit file existing ("di dalam diki.js", "pada diki.js")
    if not has_explicit_file_intent:
        if re.search(
            r"\b(?:di\s+dalam|di|pada|untuk\s+file|ubah|edit|perbaiki|refactor|hapus|baca|cek)\s+"
            + re.escape(found_names[0]),
            msg_clean,
            re.IGNORECASE,
        ):
            return None

    base_dir = Path(target_dir).expanduser().resolve() if target_dir else None
    proposals: list[dict[str, Any]] = []
    for rel_name in found_names[:8]:
        # Lindungi dari path traversal berbahaya
        safe_rel = rel_name.lstrip("/\\").replace("..", "")
        if not safe_rel:
            continue
        lang, code = _starter_content(safe_rel, found_names)
        full_target = str((base_dir / safe_rel).resolve()) if base_dir else safe_rel
        proposals.append(
            {
                "file_name": safe_rel,
                "target_path": full_target if base_dir else "",
                "language": lang,
                "code": code,
                "action_hint": "create",
                "replace_full": True,
            }
        )

    if not proposals:
        return None

    dir_label = f" di `{base_dir}`" if base_dir else " di folder aktif"
    file_bullets = "\n".join(
        f"- **`{p['file_name']}`** (`{p['language']}`, {len(p['code'].splitlines())} baris)"
        for p in proposals
    )
    answer = (
        f"Saya sudah menyiapkan **{len(proposals)} file baru**{dir_label}:\n"
        f"{file_bullets}\n\n"
        "Preview file sudah dibuka di editor — silakan tinjau lalu klik **Accept File** "
        "(atau **Accept All**) untuk menyimpannya ke disk."
    )

    return {
        "answer": answer,
        "language": proposals[0]["language"],
        "code": proposals[0]["code"],
        "proposals": proposals,
    }

