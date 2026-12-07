"""Snapshot Ringkas Workspace Aktif untuk Konteks RAG LLM Lokal (Gaya Antigravity).

Menyediakan ringkasan proyek sangat ringkas (< 300 karakter) agar LLM lokal selalu
memahami konteks folder/stack proyek yang sedang dibuka di VS Code (Flutter/Dart,
Next.js/React, FastAPI/Django, Go, Rust, Kotlin/KMP, Laravel, atau folder skrip biasa)
tanpa membebani context window CPU.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from native_bridge import scan_workspace_symbols, search_workspace_code

_CACHE: dict[str, tuple[float, str]] = {}
_CACHE_TTL_SECONDS = 15.0

_IGNORE_ENTRIES = frozenset(
    {
        ".git", ".vscode", ".idea", "node_modules", ".venv", "venv", "__pycache__",
        "build", "dist", ".dart_tool", ".gradle", "target", ".next", "coverage",
    }
)


def _detect_stack_from_dir(root: Path) -> str:
    tags: list[str] = []

    pubspec = root / "pubspec.yaml"
    if pubspec.is_file():
        try:
            txt = pubspec.read_text(encoding="utf-8", errors="ignore")[:3000]
            if "flutter:" in txt:
                deps = [d for d in ("flutter_bloc", "dio", "go_router", "riverpod", "equatable") if d in txt]
                tags.append("Flutter/Dart" + (f" ({', '.join(deps[:3])})" if deps else ""))
            else:
                tags.append("Dart")
        except OSError:
            tags.append("Dart")

    pkg_json = root / "package.json"
    if pkg_json.is_file():
        try:
            pkg = json.loads(pkg_json.read_text(encoding="utf-8", errors="ignore")[:6000])
            all_deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
            hits = [k for k in ("next", "react", "vue", "svelte", "express", "@nestjs/core", "typescript", "tailwindcss") if k in all_deps]
            tags.append("Node/JS" + (f" ({', '.join(hits[:3])})" if hits else ""))
        except Exception:
            tags.append("Node/JS")

    if (root / "go.mod").is_file():
        tags.append("Go")
    if (root / "Cargo.toml").is_file():
        tags.append("Rust")
    if (root / "requirements.txt").is_file() or (root / "pyproject.toml").is_file():
        tags.append("Python")
    if (root / "composer.json").is_file():
        tags.append("PHP")
    if (root / "build.gradle.kts").is_file() or (root / "settings.gradle.kts").is_file():
        tags.append("Kotlin/Gradle")

    return " + ".join(tags[:2]) if tags else "Folder Proyek Umum"


def build_workspace_snapshot(context: dict[str, Any] | None) -> str:
    """Menyusun 1-2 baris konteks proyek aktif (stack, daftar file utama, & tab terbuka)."""
    if not isinstance(context, dict):
        return ""
    ws_raw = str(context.get("workspacePath") or context.get("workspace_path") or "").strip()
    active_name = str(context.get("fileName") or "").strip()
    active_lang = str(context.get("languageId") or "").strip()

    base_summary = ""
    if ws_raw:
        now = time.monotonic()
        cached = _CACHE.get(ws_raw)
        if cached and (now - cached[0]) <= _CACHE_TTL_SECONDS:
            base_summary = cached[1]
        else:
            root = Path(ws_raw)
            if root.is_dir():
                stack = _detect_stack_from_dir(root)
                top_files: list[str] = []
                top_dirs: list[str] = []
                try:
                    for item in sorted(root.iterdir(), key=lambda p: p.name.lower()):
                        if item.name in _IGNORE_ENTRIES or item.name.startswith("."):
                            continue
                        if item.is_dir() and len(top_dirs) < 5:
                            top_dirs.append(f"{item.name}/")
                        elif item.is_file() and len(top_files) < 8:
                            top_files.append(item.name)
                except OSError:
                    pass
                listing = ", ".join((top_dirs[:3] + top_files[:6])[:7])
                syms = scan_workspace_symbols(root, max_files=400, max_symbols=40)
                sym_note = f" | {len(syms)}+ simbol terindeks" if syms else ""
                base_summary = (
                    f"Workspace Aktif: `{root.name}` ({stack})"
                    + (f" | Isi: {listing}" if listing else "")
                    + sym_note
                )
                _CACHE[ws_raw] = (now, base_summary)

    parts: list[str] = []
    if base_summary:
        parts.append(base_summary)
    if active_name:
        parts.append(f"Tab Editor Aktif: `{active_name}`" + (f" ({active_lang})" if active_lang else ""))
    return " | ".join(parts)[:340]


def search_workspace_context(
    context: dict[str, Any] | None,
    query: str,
    *,
    max_hits: int = 4,
) -> str:
    """Mencari definisi simbol/kode relevan lintas file workspace (akselerasi paralel Rust Rayon)."""
    if not isinstance(context, dict) or not (query or "").strip():
        return ""
    ws_raw = str(context.get("workspacePath") or context.get("workspace_path") or "").strip()
    if not ws_raw or not Path(ws_raw).is_dir():
        return ""
    hits = search_workspace_code(ws_raw, query, max_files=1200, max_hits=max_hits)
    if not hits:
        return ""
    lines = ["Referensi Kode Lintas-File Workspace (Rust/Local Search):"]
    for h in hits:
        tag = "[simbol] " if h.get("is_symbol") else ""
        lines.append(f"- `{h['file']}#L{h['line']}` {tag}`{h['snippet'][:110]}`")
    return "\n".join(lines)[:700]

