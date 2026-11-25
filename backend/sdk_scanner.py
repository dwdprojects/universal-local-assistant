"""SDK & API Discovery Scanner (100% lokal, tanpa akses AI eksternal).

Mendeteksi lokasi SDK yang terinstall di komputer user lalu memindai file sumber
untuk mengekstrak simbol publik (class, widget, function, method, struct, trait),
signature, doc comment, dan penanda deprecated ke SQLite (`data/index.db`).

Mendukung:
- Dart / Flutter : `FLUTTER_ROOT`, `which flutter`, `DART_SDK`, `which dart`
- Python         : stdlib (`sysconfig.get_paths()["stdlib"]`) menggunakan modul AST bawaan
- Go             : `GOROOT` / `go env GOROOT`
- Rust           : `rustc --print sysroot` (jika rust-src tersedia)
- JS / TS        : deklarasi `.d.ts` / `.ts` / `.js` di workspace atau global node_modules
- Custom SDK     : path SDK tambahan yang dikonfigurasi user (atau untuk pengujian)
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any

from db_manager import IndexDatabase


class SDKScanner:
    """Pemindai sumber SDK lokal lintas bahasa untuk mengekstrak simbol API."""

    def __init__(
        self,
        db: IndexDatabase,
        max_files_per_sdk: int = 250,
    ) -> None:
        self.db = db
        self.max_files_per_sdk = max_files_per_sdk

    # ------------------------------------------------------------------
    # Deteksi path SDK lokal
    # ------------------------------------------------------------------

    def detect_sdk_paths(
        self,
        custom_paths: dict[str, str] | None = None,
        workspace_path: str | None = None,
    ) -> dict[str, Path]:
        """Mendeteksi direktori root SDK yang terinstall secara lokal."""
        detected: dict[str, Path] = {}

        # 1. Override/tambahan path SDK kustom dari konfigurasi user
        for lang, raw in (custom_paths or {}).items():
            if raw:
                p = Path(raw).expanduser().resolve()
                if p.exists():
                    detected[lang.lower()] = p

        # 2. Dart / Flutter SDK
        if "dart" not in detected:
            flutter_root = os.environ.get("FLUTTER_ROOT")
            if flutter_root and Path(flutter_root).exists():
                detected["dart"] = Path(flutter_root).resolve()
            else:
                flutter_bin = shutil.which("flutter")
                if flutter_bin:
                    # Biasanya <flutter_root>/bin/flutter
                    candidate = Path(flutter_bin).resolve().parent.parent
                    if (candidate / "packages" / "flutter").exists():
                        detected["dart"] = candidate
                if "dart" not in detected:
                    dart_sdk = os.environ.get("DART_SDK")
                    if dart_sdk and Path(dart_sdk).exists():
                        detected["dart"] = Path(dart_sdk).resolve()
                    else:
                        dart_bin = shutil.which("dart")
                        if dart_bin:
                            candidate = Path(dart_bin).resolve().parent.parent
                            if (candidate / "lib").exists():
                                detected["dart"] = candidate

        # 3. Python stdlib (selalu tersedia karena backend berjalan di Python)
        if "python" not in detected:
            stdlib = sysconfig.get_paths().get("stdlib")
            if stdlib and Path(stdlib).exists():
                detected["python"] = Path(stdlib).resolve()

        # 4. Go GOROOT
        if "go" not in detected:
            goroot = os.environ.get("GOROOT")
            if not goroot and shutil.which("go"):
                try:
                    out = subprocess.check_output(
                        ["go", "env", "GOROOT"], text=True, timeout=5
                    ).strip()
                    if out:
                        goroot = out
                except Exception:
                    goroot = None
            if goroot and Path(goroot).exists():
                detected["go"] = Path(goroot).resolve()

        # 5. Rust sysroot (sumber std jika rust-src terinstall)
        if "rust" not in detected and shutil.which("rustc"):
            try:
                sysroot = subprocess.check_output(
                    ["rustc", "--print", "sysroot"], text=True, timeout=5
                ).strip()
                rust_src = Path(sysroot) / "lib" / "rustlib" / "src" / "rust" / "library"
                if rust_src.exists():
                    detected["rust"] = rust_src.resolve()
                elif Path(sysroot).exists():
                    detected["rust"] = Path(sysroot).resolve()
            except Exception:
                pass

        # 6. JavaScript / TypeScript (node_modules workspace atau global prefix)
        if "javascript" not in detected:
            if workspace_path:
                ws_nm = Path(workspace_path).resolve() / "node_modules"
                if ws_nm.exists():
                    detected["javascript"] = ws_nm
            if "javascript" not in detected and shutil.which("node"):
                node_bin = Path(shutil.which("node") or "").resolve()
                node_lib = node_bin.parent.parent / "lib" / "node_modules"
                if node_lib.exists():
                    detected["javascript"] = node_lib

        # 7. Kotlin / Android SDK (KOTLIN_HOME, kotlinc, ANDROID_HOME, atau folder android Flutter)
        if "kotlin" not in detected:
            kotlin_home = os.environ.get("KOTLIN_HOME")
            if kotlin_home and Path(kotlin_home).exists():
                detected["kotlin"] = Path(kotlin_home).resolve()
            elif shutil.which("kotlinc"):
                candidate = Path(shutil.which("kotlinc") or "").resolve().parent.parent
                if candidate.exists():
                    detected["kotlin"] = candidate
            elif workspace_path:
                for rel in ("android/app/src/main/kotlin", "app/src/main/kotlin", "src/main/kotlin"):
                    kt_dir = Path(workspace_path).resolve() / rel
                    if kt_dir.exists():
                        detected["kotlin"] = kt_dir
                        break

        return detected

    # ------------------------------------------------------------------
    # Parser per bahasa
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_deprecated_hint(text: str) -> tuple[bool, str]:
        """Mendeteksi penanda deprecated & saran pengganti dari anotasi/doc comment."""
        if not text:
            return False, ""
        dep_match = re.search(
            r"(?:@Deprecated\s*\(\s*['\"]([^'\"]+)['\"]\s*\)|"
            r"@deprecated\b([^\n]*)|"
            r"Deprecated:\s*([^\n]+)|"
            r"#\[deprecated\(([^)]*)\)\])",
            text,
            re.IGNORECASE,
        )
        if not dep_match:
            return False, ""
        hint = next((g.strip() for g in dep_match.groups() if g and g.strip()), "")
        return True, hint

    def parse_dart_file(
        self, file_path: Path, sdk_version: str, source_name: str
    ) -> list[dict[str, Any]]:
        """Mengekstrak class, Flutter Widget, mixin, enum, method, dan doc comment (`///`) Dart."""
        try:
            content = file_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return []

        lines = content.splitlines()
        symbols: list[dict[str, Any]] = []
        doc_buf: list[str] = []
        annot_buf: list[str] = []

        class_re = re.compile(
            r"^\s*(?:abstract\s+|base\s+|final\s+|sealed\s+|interface\s+)*"
            r"(class|mixin|enum|extension)\s+([A-Z][A-Za-z0-9_]*)(.*)"
        )
        method_re = re.compile(
            r"^\s{2}(?:static\s+)?(?:Future<[^>]+>|Stream<[^>]+>|[A-Za-z_][A-Za-z0-9_<>?,\s]*?)\s+"
            r"([a-z][A-Za-z0-9_]*)\s*\(([^)]*)\)"
        )

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped.startswith("///"):
                doc_buf.append(stripped[3:].strip())
                continue
            if stripped.startswith("@"):
                annot_buf.append(stripped)
                continue

            combined_meta = "\n".join(annot_buf + doc_buf)
            m_class = class_re.match(line)
            if m_class:
                raw_kind, sym_name, tail = m_class.group(1), m_class.group(2), m_class.group(3)
                # Abaikan simbol privat Dart (_Nama)
                if not sym_name.startswith("_"):
                    is_widget = bool(
                        re.search(r"\bextends\s+[A-Za-z0-9_]*Widget\b", tail)
                        or "StatefulWidget" in tail
                        or "StatelessWidget" in tail
                    )
                    kind = "widget" if is_widget else raw_kind
                    deprecated, replacement = self._extract_deprecated_hint(combined_meta)
                    symbols.append(
                        {
                            "symbol_name": sym_name,
                            "kind": kind,
                            "language": "dart",
                            "sdk_version": sdk_version,
                            "source_name": source_name,
                            "file_path": str(file_path),
                            "line_number": idx,
                            "doc_comment": " ".join(doc_buf)[:800],
                            "signature": stripped.rstrip("{").strip()[:240],
                            "deprecated": deprecated,
                            "deprecated_replacement": replacement[:300],
                        }
                    )
                doc_buf.clear()
                annot_buf.clear()
                continue

            m_method = method_re.match(line)
            if m_method and doc_buf:
                meth_name = m_method.group(1)
                if not meth_name.startswith("_") and meth_name not in ("if", "for", "while", "switch", "return"):
                    deprecated, replacement = self._extract_deprecated_hint(combined_meta)
                    symbols.append(
                        {
                            "symbol_name": meth_name,
                            "kind": "method",
                            "language": "dart",
                            "sdk_version": sdk_version,
                            "source_name": source_name,
                            "file_path": str(file_path),
                            "line_number": idx,
                            "doc_comment": " ".join(doc_buf)[:600],
                            "signature": stripped.rstrip("{").strip()[:240],
                            "deprecated": deprecated,
                            "deprecated_replacement": replacement[:300],
                        }
                    )
                doc_buf.clear()
                annot_buf.clear()
                continue

            if stripped and not stripped.startswith("//"):
                doc_buf.clear()
                annot_buf.clear()

        return symbols

    def parse_python_file(
        self, file_path: Path, sdk_version: str, source_name: str
    ) -> list[dict[str, Any]]:
        """Mengekstrak class dan fungsi publik Python menggunakan AST bawaan."""
        try:
            content = file_path.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(content)
        except (OSError, SyntaxError, ValueError):
            return []

        symbols: list[dict[str, Any]] = []
        module_name = file_path.stem

        for node in tree.body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith("_"):
                    continue
                doc = (ast.get_docstring(node) or "").strip()
                doc_summary = " ".join(doc.splitlines()[:4])[:700]
                is_dep = bool(
                    re.search(r"\bdeprecated\b|DeprecationWarning", doc, re.IGNORECASE)
                )
                rep = ""
                if is_dep:
                    m_rep = re.search(r"(?:use|gunakan)\s+([`A-Za-z0-9_.()]+)", doc, re.IGNORECASE)
                    if m_rep:
                        rep = f"Gunakan {m_rep.group(1)}"

                if isinstance(node, ast.ClassDef):
                    sig = f"class {node.name}"
                    kind = "class"
                else:
                    args = [a.arg for a in node.args.args]
                    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
                    sig = f"{prefix} {node.name}({', '.join(args[:6])})"
                    kind = "function"

                symbols.append(
                    {
                        "symbol_name": f"{module_name}.{node.name}" if module_name != "__init__" else node.name,
                        "kind": kind,
                        "language": "python",
                        "sdk_version": sdk_version,
                        "source_name": source_name,
                        "file_path": str(file_path),
                        "line_number": getattr(node, "lineno", 1),
                        "doc_comment": doc_summary,
                        "signature": sig[:240],
                        "deprecated": is_dep,
                        "deprecated_replacement": rep,
                    }
                )
        return symbols

    def parse_go_file(
        self, file_path: Path, sdk_version: str, source_name: str
    ) -> list[dict[str, Any]]:
        """Mengekstrak fungsi, struct, dan interface ekspor (kapital) dari file `.go`."""
        try:
            lines = file_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return []

        symbols: list[dict[str, Any]] = []
        doc_buf: list[str] = []
        type_re = re.compile(r"^type\s+([A-Z][A-Za-z0-9_]*)\s+(struct|interface)\b")
        func_re = re.compile(r"^func\s+(?:\([^)]+\)\s+)?([A-Z][A-Za-z0-9_]*)\s*\(")

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped.startswith("//"):
                doc_buf.append(stripped[2:].strip())
                continue

            doc_text = " ".join(doc_buf)
            m_type = type_re.match(stripped)
            m_func = func_re.match(stripped)
            if m_type or m_func:
                sym_name = m_type.group(1) if m_type else m_func.group(1)
                kind = m_type.group(2) if m_type else "function"
                dep, rep = self._extract_deprecated_hint(doc_text)
                symbols.append(
                    {
                        "symbol_name": sym_name,
                        "kind": kind,
                        "language": "go",
                        "sdk_version": sdk_version,
                        "source_name": source_name,
                        "file_path": str(file_path),
                        "line_number": idx,
                        "doc_comment": doc_text[:700],
                        "signature": stripped.rstrip("{").strip()[:240],
                        "deprecated": dep,
                        "deprecated_replacement": rep[:300],
                    }
                )
                doc_buf.clear()
                continue

            if stripped:
                doc_buf.clear()
        return symbols

    def parse_rust_file(
        self, file_path: Path, sdk_version: str, source_name: str
    ) -> list[dict[str, Any]]:
        """Mengekstrak `pub struct/trait/enum/fn`, `///` doc comment, dan `#[deprecated]` Rust."""
        try:
            lines = file_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return []

        symbols: list[dict[str, Any]] = []
        doc_buf: list[str] = []
        attr_buf: list[str] = []
        pub_re = re.compile(
            r"^\s*pub\s+(?:async\s+)?(struct|trait|enum|fn)\s+([A-Za-z_][A-Za-z0-9_]*)"
        )

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped.startswith("///"):
                doc_buf.append(stripped[3:].strip())
                continue
            if stripped.startswith("#["):
                attr_buf.append(stripped)
                continue

            m = pub_re.match(line)
            if m:
                kind_raw, sym_name = m.group(1), m.group(2)
                kind = "function" if kind_raw == "fn" else kind_raw
                meta_text = "\n".join(attr_buf + doc_buf)
                dep, rep = self._extract_deprecated_hint(meta_text)
                symbols.append(
                    {
                        "symbol_name": sym_name,
                        "kind": kind,
                        "language": "rust",
                        "sdk_version": sdk_version,
                        "source_name": source_name,
                        "file_path": str(file_path),
                        "line_number": idx,
                        "doc_comment": " ".join(doc_buf)[:700],
                        "signature": stripped.rstrip("{").strip()[:240],
                        "deprecated": dep,
                        "deprecated_replacement": rep[:300],
                    }
                )
                doc_buf.clear()
                attr_buf.clear()
                continue

            if stripped and not stripped.startswith("//"):
                doc_buf.clear()
                attr_buf.clear()
        return symbols

    def parse_js_ts_file(
        self, file_path: Path, sdk_version: str, source_name: str, language: str = "javascript"
    ) -> list[dict[str, Any]]:
        """Mengekstrak simbol ekspor dari file `.d.ts`, `.ts`, atau `.js`."""
        try:
            lines = file_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return []

        symbols: list[dict[str, Any]] = []
        doc_buf: list[str] = []
        export_re = re.compile(
            r"^\s*export\s+(?:declare\s+)?(?:default\s+)?(?:async\s+)?"
            r"(class|interface|function|type|enum)\s+([A-Za-z_$][A-Za-z0-9_$]*)"
        )

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped.startswith(("/**", "*", "*/", "//")):
                cleaned = stripped.lstrip("/*").rstrip("*/").strip()
                if cleaned:
                    doc_buf.append(cleaned)
                continue

            m = export_re.match(line)
            if m:
                kind, sym_name = m.group(1), m.group(2)
                doc_text = " ".join(doc_buf)
                dep, rep = self._extract_deprecated_hint(doc_text)
                symbols.append(
                    {
                        "symbol_name": sym_name,
                        "kind": kind,
                        "language": language,
                        "sdk_version": sdk_version,
                        "source_name": source_name,
                        "file_path": str(file_path),
                        "line_number": idx,
                        "doc_comment": doc_text[:700],
                        "signature": stripped.rstrip("{").strip()[:240],
                        "deprecated": dep,
                        "deprecated_replacement": rep[:300],
                    }
                )
                doc_buf.clear()
                continue

            if stripped:
                doc_buf.clear()
        return symbols

    def parse_kotlin_file(
        self, file_path: Path, sdk_version: str, source_name: str
    ) -> list[dict[str, Any]]:
        """Mengekstrak class, data/sealed class, interface, object, fun, @Composable, KDoc, & @Deprecated Kotlin."""
        try:
            lines = file_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return []

        symbols: list[dict[str, Any]] = []
        doc_buf: list[str] = []
        annot_buf: list[str] = []
        in_kdoc = False

        type_re = re.compile(
            r"^\s*(?:public\s+|open\s+|abstract\s+|final\s+|internal\s+)*"
            r"(?:(data|sealed|enum|value|annotation)\s+)?"
            r"(class|interface|object)\s+([A-Z][A-Za-z0-9_]*)"
        )
        fun_re = re.compile(
            r"^\s*(?:public\s+|open\s+|override\s+|inline\s+|operator\s+|infix\s+)*"
            r"(?:suspend\s+)?fun\s+(?:<[^>]+>\s+)?(?:[A-Za-z0-9_<>?.,\s]+\.)?([a-zA-Z_][A-Za-z0-9_]*)\s*\("
        )

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()

            # Tangkap KDoc (/** ... */) atau komentar baris (//)
            if stripped.startswith("/**"):
                in_kdoc = True
                cleaned = stripped[3:].rstrip("*/").strip(" *")
                if cleaned:
                    doc_buf.append(cleaned)
                if stripped.endswith("*/") and len(stripped) > 4:
                    in_kdoc = False
                continue
            if in_kdoc:
                if "*/" in stripped:
                    cleaned = stripped.split("*/", 1)[0].strip(" *")
                    if cleaned:
                        doc_buf.append(cleaned)
                    in_kdoc = False
                else:
                    cleaned = stripped.lstrip("*").strip()
                    if cleaned:
                        doc_buf.append(cleaned)
                continue
            if stripped.startswith("//"):
                doc_buf.append(stripped[2:].strip())
                continue
            if stripped.startswith("@"):
                annot_buf.append(stripped)
                continue

            # Abaikan deklarasi private
            if re.match(r"^\s*private\b", line):
                doc_buf.clear()
                annot_buf.clear()
                continue

            meta_text = "\n".join(annot_buf + doc_buf)
            m_type = type_re.match(line)
            if m_type:
                modifier, raw_kind, sym_name = m_type.group(1), m_type.group(2), m_type.group(3)
                kind = f"{modifier} {raw_kind}".strip() if modifier else raw_kind
                dep, rep = self._extract_deprecated_hint(meta_text)
                if dep and "ReplaceWith" in meta_text:
                    m_rw = re.search(r'ReplaceWith\s*\(\s*"([^"]+)"', meta_text)
                    if m_rw:
                        rep = f"{rep} (ReplaceWith: {m_rw.group(1)})".strip()
                symbols.append(
                    {
                        "symbol_name": sym_name,
                        "kind": kind,
                        "language": "kotlin",
                        "sdk_version": sdk_version,
                        "source_name": source_name,
                        "file_path": str(file_path),
                        "line_number": idx,
                        "doc_comment": " ".join(doc_buf)[:800],
                        "signature": stripped.rstrip("{").strip()[:240],
                        "deprecated": dep,
                        "deprecated_replacement": rep[:300],
                    }
                )
                doc_buf.clear()
                annot_buf.clear()
                continue

            m_fun = fun_re.match(line)
            if m_fun:
                fn_name = m_fun.group(1)
                is_composable = any("@Composable" in a for a in annot_buf)
                kind = "composable" if is_composable else "function"
                dep, rep = self._extract_deprecated_hint(meta_text)
                if dep and "ReplaceWith" in meta_text:
                    m_rw = re.search(r'ReplaceWith\s*\(\s*"([^"]+)"', meta_text)
                    if m_rw:
                        rep = f"{rep} (ReplaceWith: {m_rw.group(1)})".strip()
                symbols.append(
                    {
                        "symbol_name": fn_name,
                        "kind": kind,
                        "language": "kotlin",
                        "sdk_version": sdk_version,
                        "source_name": source_name,
                        "file_path": str(file_path),
                        "line_number": idx,
                        "doc_comment": " ".join(doc_buf)[:700],
                        "signature": stripped.rstrip("{").strip()[:240],
                        "deprecated": dep,
                        "deprecated_replacement": rep[:300],
                    }
                )
                doc_buf.clear()
                annot_buf.clear()
                continue

            if stripped:
                doc_buf.clear()
                annot_buf.clear()

        return symbols

    # ------------------------------------------------------------------
    # Eksekusi scan SDK per bahasa
    # ------------------------------------------------------------------

    def _collect_source_files(self, root: Path, language: str) -> list[Path]:
        """Mengumpulkan file sumber SDK secara terukur (skip folder test & cache)."""
        skip_dirs = {
            ".git", "__pycache__", "test", "tests", "testing", "examples",
            "example", "build", ".dart_tool", "dist", "out", "venv", ".venv",
        }
        ext_map = {
            "dart": (".dart",),
            "python": (".py",),
            "go": (".go",),
            "rust": (".rs",),
            "kotlin": (".kt", ".kts"),
            "javascript": (".d.ts", ".ts", ".js"),
            "typescript": (".d.ts", ".ts"),
        }
        allowed_exts = ext_map.get(language, ())
        if not allowed_exts or not root.exists():
            return []

        # Untuk Flutter SDK, fokus ke packages/flutter/lib agar cepat & kaya widget
        scan_root = root
        if language == "dart" and (root / "packages" / "flutter" / "lib").exists():
            scan_root = root / "packages" / "flutter" / "lib"
        elif language == "go" and (root / "src").exists():
            scan_root = root / "src"

        collected: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(scan_root):
            dirnames[:] = sorted(
                d for d in dirnames if d not in skip_dirs and not d.startswith(".")
            )
            for fname in sorted(filenames):
                if fname.startswith("_") and fname != "__init__.py":
                    continue
                if fname.endswith("_test.go") or fname.endswith("_test.dart"):
                    continue
                if any(fname.endswith(ext) for ext in allowed_exts):
                    collected.append(Path(dirpath) / fname)
                    if len(collected) >= self.max_files_per_sdk:
                        return collected
        return collected

    def scan_language_sdk(
        self,
        language: str,
        sdk_path: str | Path,
        sdk_version: str = "",
        source_label: str | None = None,
    ) -> dict[str, Any]:
        """Memindai satu SDK bahasa dan menyimpan hasilnya ke SQLite."""
        lang = language.lower().strip()
        root = Path(sdk_path).expanduser().resolve()
        if not root.exists():
            return {
                "language": lang,
                "sdk_path": str(root),
                "files_scanned": 0,
                "symbols_indexed": 0,
                "error": f"Path SDK tidak ditemukan: {root}",
            }

        source_name = source_label or f"{lang.capitalize()} SDK"
        if lang == "dart" and (root / "packages" / "flutter").exists():
            source_name = "Flutter SDK"
        elif lang == "python":
            source_name = "Python Stdlib"

        files = self._collect_source_files(root, lang)
        all_records: list[dict[str, Any]] = []

        for fpath in files:
            if lang == "dart":
                all_records.extend(self.parse_dart_file(fpath, sdk_version, source_name))
            elif lang == "python":
                all_records.extend(self.parse_python_file(fpath, sdk_version, source_name))
            elif lang == "go":
                all_records.extend(self.parse_go_file(fpath, sdk_version, source_name))
            elif lang == "rust":
                all_records.extend(self.parse_rust_file(fpath, sdk_version, source_name))
            elif lang == "kotlin":
                all_records.extend(self.parse_kotlin_file(fpath, sdk_version, source_name))
            elif lang in ("javascript", "typescript"):
                all_records.extend(self.parse_js_ts_file(fpath, sdk_version, source_name, lang))

        # Bersihkan simbol SDK lama untuk sumber ini agar hasil selalu sinkron
        self.db.clear_symbols_for_source(lang, source_prefix=source_name)
        inserted = self.db.bulk_insert_symbols(all_records)

        return {
            "language": lang,
            "source_name": source_name,
            "sdk_path": str(root),
            "sdk_version": sdk_version,
            "files_scanned": len(files),
            "symbols_indexed": inserted,
        }

    def scan_all_detected(
        self,
        versions_map: dict[str, str] | None = None,
        custom_paths: dict[str, str] | None = None,
        workspace_path: str | None = None,
        target_languages: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Memindai semua SDK yang terdeteksi secara lokal."""
        sdk_paths = self.detect_sdk_paths(
            custom_paths=custom_paths, workspace_path=workspace_path
        )
        results: list[dict[str, Any]] = []

        for lang, path in sdk_paths.items():
            if target_languages and lang not in target_languages:
                continue
            ver = (versions_map or {}).get(lang, "")
            if not ver and lang == "python":
                ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
            results.append(self.scan_language_sdk(lang, path, sdk_version=ver))

        return results

    def scan_workspace(
        self, workspace_path: str | Path, max_files: int = 80
    ) -> dict[str, Any]:
        """Memindai kode sumber milik workspace proyek aktif user (100% lokal).

        Memungkinkan asisten mengenali class, widget, @Composable, struct, dan fungsi
        di proyek user sendiri setelah Sync Knowledge.
        """
        root = Path(workspace_path).expanduser().resolve()
        if not root.exists() or not root.is_dir():
            return {"workspace": str(root), "files_scanned": 0, "symbols_indexed": 0}

        skip_dirs = {
            ".git", "__pycache__", "node_modules", ".venv", "venv", "build",
            "out", "dist", ".dart_tool", "target", ".gradle", ".idea", ".vscode",
        }
        ext_lang = {
            ".dart": "dart",
            ".kt": "kotlin",
            ".kts": "kotlin",
            ".py": "python",
            ".go": "go",
            ".rs": "rust",
            ".js": "javascript",
            ".ts": "typescript",
        }

        source_name = f"Workspace:{root.name}"
        records_by_lang: dict[str, list[dict[str, Any]]] = {}
        scanned = 0

        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs and not d.startswith("."))
            for fname in sorted(filenames):
                ext = Path(fname).suffix.lower()
                lang = ext_lang.get(ext)
                if not lang:
                    continue
                fpath = Path(dirpath) / fname
                if lang == "dart":
                    syms = self.parse_dart_file(fpath, "workspace", source_name)
                elif lang == "kotlin":
                    syms = self.parse_kotlin_file(fpath, "workspace", source_name)
                elif lang == "python":
                    syms = self.parse_python_file(fpath, "workspace", source_name)
                elif lang == "go":
                    syms = self.parse_go_file(fpath, "workspace", source_name)
                elif lang == "rust":
                    syms = self.parse_rust_file(fpath, "workspace", source_name)
                else:
                    syms = self.parse_js_ts_file(fpath, "workspace", source_name, lang)

                if syms:
                    records_by_lang.setdefault(lang, []).extend(syms)
                scanned += 1
                if scanned >= max_files:
                    break
            if scanned >= max_files:
                break

        total_inserted = 0
        for lang, recs in records_by_lang.items():
            self.db.clear_symbols_for_source(lang, source_prefix=source_name)
            total_inserted += self.db.bulk_insert_symbols(recs)

        return {
            "workspace": root.name,
            "files_scanned": scanned,
            "symbols_indexed": total_inserted,
            "languages": sorted(records_by_lang.keys()),
        }

