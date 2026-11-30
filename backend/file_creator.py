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
    r"\b(?:buat(?:kan|in)?|bikin(?:kan|in)?|create|tambah(?:kan)?|generate|tulis(?:kan)?|siapkan)\s+"
    r"(?:(?:sebuah|satu|beberapa|\d+|a|an|new)\s+)?file(?:\s+baru)?\b",
    re.IGNORECASE,
)

# Pemetaan bahasa/tipe file ketika user menulis "buatkan file dart" / "bikin file python baru" tanpa ekstensi .ext
_LANG_DEFAULT_FILE_MAP: dict[str, tuple[str, str]] = {
    "dart": ("main", ".dart"),
    "flutter": ("app_screen", ".dart"),
    "python": ("main", ".py"),
    "py": ("main", ".py"),
    "javascript": ("app", ".js"),
    "js": ("app", ".js"),
    "typescript": ("app", ".ts"),
    "ts": ("app", ".ts"),
    "html": ("index", ".html"),
    "html5": ("index", ".html"),
    "css": ("style", ".css"),
    "scss": ("style", ".scss"),
    "json": ("data", ".json"),
    "go": ("main", ".go"),
    "golang": ("main", ".go"),
    "rust": ("main", ".rs"),
    "rs": ("main", ".rs"),
    "kotlin": ("Main", ".kt"),
    "kt": ("Main", ".kt"),
    "java": ("Main", ".java"),
    "php": ("index", ".php"),
    "swift": ("main", ".swift"),
    "ruby": ("main", ".rb"),
    "sql": ("schema", ".sql"),
    "bash": ("script", ".sh"),
    "shell": ("script", ".sh"),
    "sh": ("script", ".sh"),
    "yaml": ("config", ".yaml"),
    "yml": ("config", ".yaml"),
    "markdown": ("README", ".md"),
    "md": ("README", ".md"),
    "txt": ("notes", ".txt"),
}

_COMPLEX_LOGIC_HINT_RE = re.compile(
    r"\b(untuk\s+(?:baca|membaca|menghitung|hitung|kirim|fetch|login|crud|api|server|parse|scrape)|"
    r"rest\s+api|crud|methodchannel|cubit|bloc|riverpod|fastapi|django|express|nestjs|laravel|"
    r"one\s+piece|gambar|validasi|middleware|database|sqlite|postgres|coroutine|goroutine)\b",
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


def _is_flutter_workspace(target_dir: Path | None) -> bool:
    if target_dir is None:
        return False
    pubspec = target_dir / "pubspec.yaml"
    if not pubspec.is_file():
        return False
    try:
        return "flutter:" in pubspec.read_text(encoding="utf-8", errors="ignore")[:2000]
    except OSError:
        return False


def _pick_unique_filename(base_stem: str, ext: str, target_dir: Path | None) -> str:
    """Memilih nama file baru yang belum ada di disk agar tidak menimpa atau menyisipkan ke file lama."""
    candidate = f"{base_stem}{ext}"
    if target_dir is None or not (target_dir / candidate).exists():
        return candidate
    for idx in range(2, 100):
        numbered = f"{base_stem}_{idx}{ext}"
        if not (target_dir / numbered).exists():
            return numbered
    return f"{base_stem}_new{ext}"


def _starter_content(
    file_name: str,
    sibling_files: list[str],
    prefer_flutter: bool = False,
) -> tuple[str, str]:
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
        is_ui_name = any(tok in stem.lower() for tok in ("page", "screen", "view", "widget"))
        if prefer_flutter or is_ui_name:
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
        code = (
            f"// {file_name}\n"
            "void main() {\n"
            f"  final message = '{file_name} siap dijalankan.';\n"
            "  print(message);\n"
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

    base_dir = Path(target_dir).expanduser().resolve() if target_dir else None

    # Jika user menulis "buatkan file dart" / "bikin file baru python" / "buatkan file dart bernama profil"
    # tanpa ekstensi .ext -> tentukan nama file baru yang bersih & tidak bentrok dengan file yang sudah ada!
    prefer_flutter = bool(re.search(r"\bflutter\b", msg_clean, re.IGNORECASE)) or _is_flutter_workspace(base_dir)
    if not found_names and has_explicit_file_intent and not _COMPLEX_LOGIC_HINT_RE.search(msg_clean):
        lang_pat = "|".join(sorted(_LANG_DEFAULT_FILE_MAP.keys(), key=len, reverse=True))
        m_lang_after = re.search(
            rf"\bfile(?:\s+baru)?\s+(?:bahasa\s+)?({lang_pat})\b",
            msg_clean,
            re.IGNORECASE,
        )
        m_lang_before = re.search(
            rf"\b({lang_pat})\s+file\b",
            msg_clean,
            re.IGNORECASE,
        )
        m_lang = m_lang_after or m_lang_before
        if m_lang:
            lang_tok = m_lang.group(1).lower()
            default_stem, ext = _LANG_DEFAULT_FILE_MAP[lang_tok]
            if lang_tok == "flutter":
                prefer_flutter = True
            # Cek apakah user menyebut nama custom tanpa ekstensi (mis. "buatkan file dart bernama profil")
            m_named = re.search(
                r"\b(?:bernama|namanya|nama|called|named)\s+([A-Za-z][A-Za-z0-9_-]{1,40})\b",
                msg_clean,
                re.IGNORECASE,
            )
            chosen_stem = m_named.group(1) if m_named else default_stem
            found_names.append(_pick_unique_filename(chosen_stem, ext, base_dir))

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

    proposals: list[dict[str, Any]] = []
    for rel_name in found_names[:8]:
        # Lindungi dari path traversal berbahaya
        safe_rel = rel_name.lstrip("/\\").replace("..", "")
        if not safe_rel:
            continue
        lang, code = _starter_content(safe_rel, found_names, prefer_flutter=prefer_flutter)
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

