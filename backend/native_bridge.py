"""Jembatan Native Rust (`ula_rust_core`) dengan Automatic Pure-Python Fallback.

Pola Best Practice Progressive Native Extension:
- Jika modul native `ula_rust_core` (kompilasi PyO3 + Maturin dari `backend/rust_core/`) terpasang
  di virtualenv, operasi berat (BM25 inverted index, scan simbol proyek, & pencarian kode lintas-file)
  otomatis berjalan di native Rust multi-core (`rayon`, lepas GIL Python).
- Jika belum di-compile (mis. lingkungan tanpa `rustc`), seluruh fungsi tetap berjalan 100% identik
  menggunakan fallback murni Python tanpa error import.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

try:
    import ula_rust_core as _rust_mod
except ImportError:
    _rust_mod = None


_SKIP_DIRS = frozenset(
    {
        ".git", ".hg", ".svn", ".vscode", ".idea", "node_modules", ".venv", "venv",
        "__pycache__", "build", "dist", "out", "target", ".dart_tool", ".gradle",
        ".next", ".nuxt", "coverage", "Pods",
    }
)
_SENSITIVE_NAMES = frozenset(
    {
        ".env", ".env.local", ".env.production", ".env.development",
        "id_rsa", "id_ed25519", "credentials.json", "secrets.json",
    }
)
_SENSITIVE_EXTS = frozenset({".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"})
_EXT_TO_LANG: dict[str, str] = {
    ".dart": "dart", ".py": "python", ".rs": "rust", ".go": "go",
    ".ts": "typescript", ".tsx": "typescript", ".js": "javascript", ".jsx": "javascript",
    ".mjs": "javascript", ".cjs": "javascript", ".kt": "kotlin", ".kts": "kotlin",
    ".java": "java", ".php": "php", ".swift": "swift", ".rb": "ruby",
    ".cs": "csharp", ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".hpp": "cpp",
    ".c": "c", ".h": "c", ".sql": "sql", ".sh": "bash", ".bash": "bash",
    ".html": "html", ".htm": "html", ".css": "css", ".scss": "css",
    ".vue": "vue", ".svelte": "svelte",
}
_PY_SYMBOL_RE = re.compile(
    r"^\s*(?:export\s+|default\s+|public\s+|private\s+|protected\s+|internal\s+|pub(?:\(crate\))?\s+|"
    r"abstract\s+|sealed\s+|final\s+|open\s+|data\s+|async\s+|suspend\s+|static\s+|override\s+|const\s+)*"
    r"(class|struct|enum|interface|trait|mixin|def|fn|fun|function|func)\s+"
    r"(?:\([^)]*\)\s*)?([A-Za-z_][A-Za-z0-9_]+)"
)
_SEARCH_STOPWORDS = frozenset(
    {
        "cara", "apa", "yang", "dan", "untuk", "dari", "pada", "file", "kode", "code",
        "the", "with", "how", "what", "dimana", "mana", "ada",
    }
)


def is_rust_enabled() -> bool:
    """True jika ekstensi native Rust `ula_rust_core` aktif dan siap dipakai."""
    return _rust_mod is not None


def get_native_engine_info() -> dict[str, Any]:
    """Metadata runtime untuk observabilitas `/health` dan diagnostik performa."""
    if _rust_mod is not None:
        try:
            info = dict(_rust_mod.engine_info())
            info["rust_enabled"] = True
            return info
        except Exception:
            pass
    return {
        "rust_enabled": False,
        "name": "ula_python_fallback",
        "version": "1.0.0",
        "backend": "python_fallback",
        "rayon_threads": 1,
        "capabilities": ["bm25_inverted_index", "workspace_symbols", "workspace_code_search"],
    }


def create_rust_bm25(k1: float = 1.5, b: float = 0.75) -> Any | None:
    """Mengembalikan instance `ula_rust_core.RustBM25Index` bila aktif, atau `None` untuk fallback Python."""
    if _rust_mod is None:
        return None
    try:
        return _rust_mod.RustBM25Index(float(k1), float(b))
    except Exception:
        return None


def _iter_safe_code_files(root: Path, max_files: int) -> list[tuple[Path, str]]:
    files: list[tuple[Path, str]] = []
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack and len(files) < max_files:
        cur, depth = stack.pop()
        if depth > 8:
            continue
        try:
            entries = sorted(cur.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        subdirs: list[tuple[Path, int]] = []
        for p in entries:
            if len(files) >= max_files:
                break
            try:
                if p.is_symlink():
                    continue
                if p.is_dir():
                    if not p.name.startswith(".") and p.name not in _SKIP_DIRS:
                        subdirs.append((p, depth + 1))
                elif p.is_file():
                    low_name = p.name.lower()
                    if low_name.startswith(".env") or low_name in _SENSITIVE_NAMES:
                        continue
                    ext = p.suffix.lower()
                    if ext in _SENSITIVE_EXTS:
                        continue
                    lang = _EXT_TO_LANG.get(ext)
                    if lang and 0 < p.stat().st_size <= 256 * 1024:
                        files.append((p, lang))
            except OSError:
                continue
        stack.extend(reversed(subdirs))
    return files


def scan_workspace_symbols(
    root_path: str | Path,
    *,
    max_files: int = 1500,
    max_symbols: int = 120,
    force_python: bool = False,
) -> list[dict[str, Any]]:
    """Memindai deklarasi class/fungsi/struct di workspace (otomatis memakai Rust Rayon bila aktif)."""
    root_str = str(root_path or "").strip()
    if not root_str:
        return []
    if _rust_mod is not None and not force_python:
        try:
            return list(_rust_mod.scan_workspace_symbols(root_str, int(max_files), int(max_symbols)))
        except Exception:
            pass

    root = Path(root_str)
    if not root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for fpath, lang in _iter_safe_code_files(root, max(1, min(max_files, 5000))):
        try:
            raw = fpath.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:512]:
            continue
        rel = fpath.relative_to(root).as_posix()
        for idx, line in enumerate(raw.decode("utf-8", errors="ignore").splitlines(), start=1):
            m = _PY_SYMBOL_RE.match(line)
            if m:
                kw = m.group(1)
                kind = "function" if kw in ("def", "fn", "fun", "function", "func") else kw
                out.append({"file": rel, "line": idx, "kind": kind, "name": m.group(2), "language": lang})
                if len(out) >= max_symbols:
                    return out
    return out


def search_workspace_code(
    root_path: str | Path,
    query: str,
    *,
    max_files: int = 1500,
    max_hits: int = 10,
    force_python: bool = False,
) -> list[dict[str, Any]]:
    """Mencari kode & simbol paling relevan lintas file di workspace (otomatis memakai Rust Rayon bila aktif)."""
    root_str = str(root_path or "").strip()
    if not root_str or not (query or "").strip():
        return []
    if _rust_mod is not None and not force_python:
        try:
            return list(_rust_mod.search_workspace_code(root_str, str(query), int(max_files), int(max_hits)))
        except Exception:
            pass

    root = Path(root_str)
    if not root.is_dir():
        return []
    terms = [
        t for t in re.findall(r"[a-zA-Z0-9_+#.-]{3,}", query.lower()) if t not in _SEARCH_STOPWORDS
    ]
    if not terms:
        return []
    hits: list[dict[str, Any]] = []
    for fpath, lang in _iter_safe_code_files(root, max(1, min(max_files, 5000))):
        try:
            raw = fpath.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:512]:
            continue
        rel = fpath.relative_to(root).as_posix()
        rel_low = rel.lower()
        file_hits: list[dict[str, Any]] = []
        for idx, line in enumerate(raw.decode("utf-8", errors="ignore").splitlines(), start=1):
            low = line.lower()
            matched = sum(1 for t in terms if t in low)
            if matched == 0:
                continue
            m = _PY_SYMBOL_RE.match(line)
            is_sym = m is not None
            sym_bonus = 0.0
            if m:
                sym_low = m.group(2).lower()
                for t in terms:
                    if sym_low == t:
                        sym_bonus += 2.0
                    elif t in sym_low:
                        sym_bonus += 0.9
            path_bonus = sum(0.35 for t in terms if t in rel_low)
            score = round(matched + (matched / len(terms)) + sym_bonus + path_bonus, 3)
            file_hits.append(
                {
                    "file": rel,
                    "line": idx,
                    "score": score,
                    "language": lang,
                    "snippet": line.strip()[:160],
                    "is_symbol": is_sym,
                }
            )
        file_hits.sort(key=lambda x: x["score"], reverse=True)
        hits.extend(file_hits[:3])
    hits.sort(key=lambda x: (-x["score"], x["file"], x["line"]))
    return hits[:max_hits]
