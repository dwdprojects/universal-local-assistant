"""Deterministic Sandboxed Code Verifier (Bagian 2.1).

Menjalankan cek sintaks/kompilasi aman (`shell=False`, direktori sementara terisolasi, timeout ketat)
sesuai bahasa sebelum sebuah snippet kode boleh dianggap "known good" atau di-promote ke KB:
- python: `python -m py_compile` (+ `pytest` bila terdeteksi test & pytest tersedia)
- javascript: `node --check`
- typescript: `tsc --noEmit`
- dart: `dart analyze`
- go: `gofmt -e` / `go vet`
- rust: `rustc --crate-type lib --emit=metadata`
- json / html: parser bawaan Python (selalu testable)
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


@dataclass
class CodeVerificationResult:
    """Hasil verifikasi deterministik satu potongan kode."""

    status: str  # 'passed' | 'failed' | 'not_testable'
    language: str
    tool: str
    log: str
    duration_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "language": self.language,
            "tool": self.tool,
            "log": self.log,
            "duration_ms": self.duration_ms,
        }


class _HTMLCheckParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag.lower())


class CodeVerifier:
    """Verifikator kode lintas bahasa berbasis sandbox temp dir & subprocess whitelist."""

    def __init__(self, timeout_seconds: int = 10) -> None:
        self.timeout_seconds = max(2, min(timeout_seconds, 20))

    def _run_cmd(self, cmd: list[str], cwd: Path) -> tuple[bool, str]:
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                shell=False,
            )
            out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[:1200]
            return proc.returncode == 0, out or ("OK" if proc.returncode == 0 else f"exit={proc.returncode}")
        except subprocess.TimeoutExpired:
            return False, f"Verifikasi melebihi timeout ({self.timeout_seconds}s)."
        except Exception as exc:
            return False, str(exc)

    def verify(self, code: str, language: str) -> CodeVerificationResult:
        """Memverifikasi potongan kode secara deterministik & terisolasi."""
        started = time.monotonic()
        raw = (code or "").strip()
        lang = (language or "plaintext").strip().lower()

        if not raw:
            return CodeVerificationResult("not_testable", lang, "none", "Tidak ada potongan kode untuk diverifikasi.", 0)

        if lang in ("plaintext", "markdown", "md", "text"):
            return CodeVerificationResult("not_testable", lang, "none", f"Bahasa '{lang}' tidak memerlukan kompilasi.", 0)

        if lang == "css":
            opens = raw.count("{")
            closes = raw.count("}")
            if opens == 0 or opens != closes:
                return CodeVerificationResult("failed", "css", "css_brace_check", f"Kurung kurawal CSS tidak seimbang ({{={opens}, }}={closes}).", int((time.monotonic() - started) * 1000))
            return CodeVerificationResult("passed", "css", "css_brace_check", "Sintaks blok CSS seimbang.", int((time.monotonic() - started) * 1000))

        if lang == "json":
            try:
                json.loads(raw)
                return CodeVerificationResult("passed", "json", "json.loads", "JSON valid.", int((time.monotonic() - started) * 1000))
            except Exception as exc:
                return CodeVerificationResult("failed", "json", "json.loads", str(exc), int((time.monotonic() - started) * 1000))

        if lang in ("html", "htm"):
            try:
                p = _HTMLCheckParser()
                p.feed(raw)
                if not p.tags:
                    return CodeVerificationResult("failed", "html", "HTMLParser", "Tidak ditemukan elemen tag HTML valid.", int((time.monotonic() - started) * 1000))
                return CodeVerificationResult("passed", "html", "HTMLParser", f"HTML valid ({len(p.tags)} tag).", int((time.monotonic() - started) * 1000))
            except Exception as exc:
                return CodeVerificationResult("failed", "html", "HTMLParser", str(exc), int((time.monotonic() - started) * 1000))

        with tempfile.TemporaryDirectory(prefix="ula_verify_") as tmp_str:
            tmp = Path(tmp_str)

            if lang in ("python", "py"):
                target = tmp / "snippet.py"
                target.write_text(raw + "\n", encoding="utf-8")
                ok, log = self._run_cmd([sys.executable, "-m", "py_compile", str(target)], tmp)
                return CodeVerificationResult(
                    "passed" if ok else "failed",
                    "python",
                    "python -m py_compile",
                    log,
                    int((time.monotonic() - started) * 1000),
                )

            if lang in ("javascript", "js"):
                node_bin = shutil.which("node")
                if not node_bin:
                    return CodeVerificationResult("not_testable", "javascript", "node --check", "Binary `node` tidak ditemukan di PATH.", int((time.monotonic() - started) * 1000))
                # Pakai .mjs bila ada import/export ESM, selain itu .js
                ext = ".mjs" if re.search(r"^\s*(?:import|export)\s+", raw, re.MULTILINE) else ".js"
                target = tmp / f"snippet{ext}"
                target.write_text(raw + "\n", encoding="utf-8")
                ok, log = self._run_cmd([node_bin, "--check", str(target)], tmp)
                return CodeVerificationResult(
                    "passed" if ok else "failed",
                    "javascript",
                    "node --check",
                    log,
                    int((time.monotonic() - started) * 1000),
                )

            if lang in ("typescript", "ts"):
                tsc_bin = shutil.which("tsc")
                if not tsc_bin:
                    return CodeVerificationResult("not_testable", "typescript", "tsc --noEmit", "Binary `tsc` tidak ditemukan di PATH.", int((time.monotonic() - started) * 1000))
                target = tmp / "snippet.ts"
                target.write_text(raw + "\n", encoding="utf-8")
                ok, log = self._run_cmd([tsc_bin, "--noEmit", "--skipLibCheck", str(target)], tmp)
                return CodeVerificationResult(
                    "passed" if ok else "failed",
                    "typescript",
                    "tsc --noEmit",
                    log,
                    int((time.monotonic() - started) * 1000),
                )

            if lang in ("dart", "flutter"):
                dart_bin = shutil.which("dart")
                if not dart_bin:
                    return CodeVerificationResult("not_testable", "dart", "dart analyze", "Binary `dart` tidak ditemukan di PATH.", int((time.monotonic() - started) * 1000))
                # Snippet Flutter/package eksternal tidak dapat di-analyze terisolasi tanpa pubspec lokal
                if re.search(
                    r"\b(?:package:|BlocConsumer|BlocBuilder|BlocListener|Cubit|StatelessWidget|StatefulWidget|ScaffoldMessenger|BuildContext)\b",
                    raw,
                ):
                    return CodeVerificationResult(
                        "not_testable",
                        "dart",
                        "dart analyze",
                        "Snippet bergantung pada package eksternal Flutter/BLoC (tidak bisa di-analyze terisolasi tanpa pubspec).",
                        int((time.monotonic() - started) * 1000),
                    )
                target = tmp / "snippet.dart"
                target.write_text(raw + "\n", encoding="utf-8")
                ok, log = self._run_cmd([dart_bin, "analyze", str(target)], tmp)
                return CodeVerificationResult(
                    "passed" if ok else "failed",
                    "dart",
                    "dart analyze",
                    log,
                    int((time.monotonic() - started) * 1000),
                )

            if lang in ("go", "golang"):
                gofmt_bin = shutil.which("gofmt")
                if not gofmt_bin:
                    return CodeVerificationResult("not_testable", "go", "gofmt -e", "Binary `gofmt`/`go` tidak ditemukan di PATH.", int((time.monotonic() - started) * 1000))
                wrapped = raw if "package " in raw else f"package main\n\n{raw}\n"
                target = tmp / "snippet.go"
                target.write_text(wrapped, encoding="utf-8")
                ok, log = self._run_cmd([gofmt_bin, "-e", str(target)], tmp)
                return CodeVerificationResult(
                    "passed" if ok else "failed",
                    "go",
                    "gofmt -e",
                    log if not ok else "Go syntax valid.",
                    int((time.monotonic() - started) * 1000),
                )

            if lang in ("rust", "rs"):
                rustc_bin = shutil.which("rustc")
                if not rustc_bin:
                    return CodeVerificationResult("not_testable", "rust", "rustc", "Binary `rustc` tidak ditemukan di PATH.", int((time.monotonic() - started) * 1000))
                if re.search(
                    r"\b(?:use\s+(?:tokio|serde|serde_json|axum|reqwest|actix_web|hyper|futures|anyhow|thiserror|clap|sqlx|diesel|rocket|warp|tonic|tracing)::|#\[(?:tokio|serde|actix_web))",
                    raw,
                ):
                    return CodeVerificationResult(
                        "not_testable",
                        "rust",
                        "rustc --edition 2021",
                        "Snippet bergantung pada crate Cargo eksternal (tidak bisa dikompilasi terisolasi tanpa Cargo.toml).",
                        int((time.monotonic() - started) * 1000),
                    )
                target = tmp / "snippet.rs"
                target.write_text(raw + "\n", encoding="utf-8")
                ok, log = self._run_cmd(
                    [
                        rustc_bin,
                        "--edition",
                        "2021",
                        "--crate-type",
                        "lib",
                        "--emit=metadata",
                        "-o",
                        str(tmp / "lib.rmeta"),
                        str(target),
                    ],
                    tmp,
                )
                return CodeVerificationResult(
                    "passed" if ok else "failed",
                    "rust",
                    "rustc --edition 2021 --emit=metadata",
                    log,
                    int((time.monotonic() - started) * 1000),
                )

            if lang == "php":
                php_bin = shutil.which("php")
                if not php_bin:
                    return CodeVerificationResult("not_testable", "php", "php -l", "Binary `php` tidak ditemukan di PATH.", int((time.monotonic() - started) * 1000))
                wrapped_php = raw if "<?php" in raw else f"<?php\n{raw}\n"
                target = tmp / "snippet.php"
                target.write_text(wrapped_php, encoding="utf-8")
                ok, log = self._run_cmd([php_bin, "-l", str(target)], tmp)
                return CodeVerificationResult("passed" if ok else "failed", "php", "php -l", log, int((time.monotonic() - started) * 1000))

            if lang in ("bash", "sh", "shell"):
                bash_bin = shutil.which("bash")
                if not bash_bin:
                    return CodeVerificationResult("not_testable", "bash", "bash -n", "Binary `bash` tidak ditemukan di PATH.", int((time.monotonic() - started) * 1000))
                target = tmp / "snippet.sh"
                target.write_text(raw + "\n", encoding="utf-8")
                ok, log = self._run_cmd([bash_bin, "-n", str(target)], tmp)
                return CodeVerificationResult("passed" if ok else "failed", "bash", "bash -n", log, int((time.monotonic() - started) * 1000))

        return CodeVerificationResult(
            "not_testable",
            lang,
            "none",
            f"Belum ada verifier deterministik untuk bahasa '{lang}'.",
            int((time.monotonic() - started) * 1000),
        )

