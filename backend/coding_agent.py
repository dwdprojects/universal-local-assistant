"""Autonomous Multi-Step Coding Agent Lokal (Workspace Scan + Code Search + CLI Runner + Diagnostics).

Mengubah asisten dari chat 1-langkah menjadi alur Coding Agent bertahap mirip Antigravity:
1. Plan & Scan Workspace: deteksi stack proyek (Flutter/Cubit, Python, Node/TS, Go, Rust, Web).
2. Search & Read Code: grep cepat ke file kode sumber asli di workspace (skip node_modules/.git/.venv).
3. Safe CLI Check: jalankan perintah whitelisted (flutter analyze/test, dart analyze, pytest/unittest,
   npm run compile/test, go vet/test, cargo check, git status) via TaskExecutor yang aman.
4. Error Diagnosis & Context Slice: petakan error file:line dari output CLI -> baca baris kode bermasalah
   -> gabungkan dengan MobileErrorAnalyzer.
5. HTML Artifact & RAG Grounding: tulis laporan ke `data/html_artifacts/` & sediakan bukti nyata untuk
   model AI lokal agar usulan perbaikan 100% berdasarkan fakta workspace.
"""

from __future__ import annotations

import html
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from error_analyzer import MobileErrorAnalyzer
from task_executor import TaskExecutor


_SKIP_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".dart_tool",
        "build",
        "dist",
        "out",
        "target",
        ".gradle",
        ".idea",
        ".vscode",
    }
)

_SOURCE_EXTS = frozenset(
    {
        ".dart", ".py", ".ts", ".tsx", ".js", ".jsx", ".kt", ".kts",
        ".go", ".rs", ".java", ".html", ".htm", ".css", ".scss",
        ".json", ".yaml", ".yml", ".toml", ".md",
    }
)

_AGENT_TRIGGER_RE = re.compile(
    r"(^\s*(?:/agent|agent\s*:)|"
    r"\b(audit\s+(?:proyek|project|workspace|kode\s+ini)|"
    r"analisis\s+(?:proyek|project|workspace)|"
    r"analisa\s+(?:proyek|project|workspace)|"
    r"scan\s+(?:proyek|project|workspace)(?:\s+ini)?|"
    r"(?:cek|periksa|tes|test)\s+(?:error|bug|masalah|kesehatan|kode)?\s*(?:di\s+)?(?:proyek|project|workspace)\s+ini|"
    r"(?:cek|lihat)\s+git\s+(?:status|diff)|"
    r"jalankan\s+(?:cli|test|tes|unittest|pytest|flutter\s+analyze|flutter\s+test|dart\s+analyze|npm\s+run|cargo\s+check|go\s+test|git\s+status)|"
    r"cari\s+(?:simbol|fungsi|class|cubit|bloc|kode)?\s*[A-Za-z_][A-Za-z0-9_.-]{1,40}\s+di\s+(?:proyek|project|workspace)|"
    r"periksa\s+proyek\s+ini\s+(?:pakai|lewat|dengan)\s+cli)\b)",
    re.IGNORECASE,
)

_EXPLICIT_CLI_RE = re.compile(
    r"\b(flutter\s+(?:analyze|test|--version)|dart\s+(?:analyze|--version)|"
    r"python3?\s+-m\s+(?:pytest|unittest)|npm\s+(?:test|run\s+(?:compile|build))|"
    r"go\s+(?:vet|test|build)|cargo\s+(?:check|test|build)|git\s+(?:status|diff))\b",
    re.IGNORECASE,
)

_FILE_LINE_ERR_RE = re.compile(
    r"(?:File\s+\"([^\"]+)\",\s*line\s+(\d+)|"
    r"([a-zA-Z0-9_./\\-]+\.(?:dart|py|ts|tsx|js|kt|go|rs)):(\d+)(?::\d+)?)"
)


def detect_agent_task(message: str) -> dict[str, Any] | None:
    """Mendeteksi apakah pesan user meminta alur Coding Agent multi-langkah (workspace/CLI)."""
    raw = (message or "").strip()
    if not raw or not _AGENT_TRIGGER_RE.search(raw):
        return None

    m_cli = _EXPLICIT_CLI_RE.search(raw)
    explicit_cmd = m_cli.group(1).strip() if m_cli else ""
    wants_cli = bool(
        explicit_cmd
        or re.search(r"\b(cli|test|tes|analyze|pytest|unittest|error|bug|compile|build|lint|audit)\b", raw, re.IGNORECASE)
    )

    search_term = ""
    m_search = re.search(
        r"\b(?:cari|temukan|grep|search)\s+(?:simbol|fungsi|class|cubit|bloc|kode|usage)?\s*`?([A-Za-z_][A-Za-z0-9_.-]{1,40})`?",
        raw,
        re.IGNORECASE,
    )
    if m_search:
        cand = m_search.group(1).strip()
        if cand.lower() not in ("error", "bug", "proyek", "project", "workspace", "file", "kode", "masalah"):
            search_term = cand

    return {
        "goal": re.sub(r"^\s*(?:/agent|agent\s*:)\s*", "", raw, flags=re.IGNORECASE).strip() or raw,
        "explicit_cli": explicit_cmd,
        "wants_cli": wants_cli,
        "search_term": search_term,
    }


class AutonomousCodingAgent:
    """Mesin Coding Agent multi-langkah 100% lokal dengan jejak langkah transparan."""

    def __init__(
        self,
        executor: TaskExecutor,
        error_analyzer: MobileErrorAnalyzer,
        data_dir: str | Path,
    ) -> None:
        self.executor = executor
        self.error_analyzer = error_analyzer
        self.artifacts_dir = Path(data_dir) / "html_artifacts"
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)

    def scan_workspace(self, workspace_path: Path) -> dict[str, Any]:
        """Memindai stack teknologi, struktur fitur (termasuk Flutter Cubit/BLoC), dan file penting."""
        stacks: list[str] = []
        key_files: list[str] = []
        cubit_files: list[str] = []
        total_source_files = 0
        ext_counts: dict[str, int] = {}

        if (workspace_path / "pubspec.yaml").exists():
            stacks.append("Flutter / Dart")
            key_files.append("pubspec.yaml")
        if (workspace_path / "requirements.txt").exists() or (workspace_path / "pyproject.toml").exists():
            stacks.append("Python")
            for f in ("requirements.txt", "pyproject.toml"):
                if (workspace_path / f).exists():
                    key_files.append(f)
        if (workspace_path / "package.json").exists():
            stacks.append("Node.js / TypeScript")
            key_files.append("package.json")
        if (workspace_path / "go.mod").exists():
            stacks.append("Go")
            key_files.append("go.mod")
        if (workspace_path / "Cargo.toml").exists():
            stacks.append("Rust")
            key_files.append("Cargo.toml")

        for root, dirs, files in os.walk(workspace_path):
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
            for fname in files:
                fpath = Path(root) / fname
                ext = fpath.suffix.lower()
                if ext in _SOURCE_EXTS:
                    total_source_files += 1
                    ext_counts[ext] = ext_counts.get(ext, 0) + 1
                    rel = fpath.relative_to(workspace_path).as_posix()
                    if fname.endswith(("_cubit.dart", "_bloc.dart", "_state.dart")):
                        cubit_files.append(rel)
                if total_source_files >= 600:
                    break
            if total_source_files >= 600:
                break

        if not stacks:
            if ext_counts.get(".html", 0) > 0:
                stacks.append("HTML / Web")
            elif ext_counts.get(".py", 0) > 0:
                stacks.append("Python")
            elif ext_counts.get(".dart", 0) > 0:
                stacks.append("Dart / Flutter")

        top_exts = sorted(ext_counts.items(), key=lambda kv: kv[1], reverse=True)[:5]
        return {
            "workspace": str(workspace_path),
            "stacks": stacks or ["Umum"],
            "key_files": key_files,
            "total_source_files": total_source_files,
            "top_extensions": top_exts,
            "cubit_bloc_files": cubit_files[:15],
        }

    def search_workspace(self, workspace_path: Path, query: str, max_hits: int = 12) -> list[dict[str, Any]]:
        """Pencarian grep cepat & aman di seluruh file sumber workspace."""
        q = (query or "").strip()
        if not q:
            return []
        q_low = q.lower()
        hits: list[dict[str, Any]] = []

        for root, dirs, files in os.walk(workspace_path):
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
            for fname in files:
                fpath = Path(root) / fname
                if fpath.suffix.lower() not in _SOURCE_EXTS:
                    continue
                try:
                    if fpath.stat().st_size > 250_000:
                        continue
                    lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
                except OSError:
                    continue
                for idx, line in enumerate(lines, start=1):
                    if q_low in line.lower():
                        hits.append(
                            {
                                "file": fpath.relative_to(workspace_path).as_posix(),
                                "line": idx,
                                "preview": line.strip()[:140],
                            }
                        )
                        if len(hits) >= max_hits:
                            return hits
        return hits

    @staticmethod
    def _pick_default_cli_command(scan_info: dict[str, Any], workspace_path: Path) -> str:
        stacks = [s.lower() for s in scan_info.get("stacks", [])]
        if any("flutter" in s for s in stacks):
            return "flutter analyze"
        if any("python" in s for s in stacks):
            if (workspace_path / "tests").is_dir() or (workspace_path / "test").is_dir():
                return "python3 -m unittest discover"
            return "python3 --version"
        if any("node" in s or "typescript" in s for s in stacks):
            return "npm run compile" if (workspace_path / "tsconfig.json").exists() else "node --version"
        if any(s == "go" for s in stacks):
            return "go vet ./..."
        if any(s == "rust" for s in stacks):
            return "cargo check"
        return "git status" if (workspace_path / ".git").exists() else ""

    @staticmethod
    def _read_error_slices(workspace_path: Path, cli_output: str) -> list[dict[str, Any]]:
        """Membaca potongan kode sekitar baris error yang dilaporkan CLI."""
        slices: list[dict[str, Any]] = []
        seen: set[tuple[str, int]] = set()
        ws_resolved = workspace_path.resolve()

        for m in _FILE_LINE_ERR_RE.finditer(cli_output or ""):
            raw_file = (m.group(1) or m.group(3) or "").strip()
            line_no = int(m.group(2) or m.group(4) or 1)
            if not raw_file:
                continue
            cand = Path(raw_file) if Path(raw_file).is_absolute() else (workspace_path / raw_file)
            try:
                resolved = cand.resolve()
                resolved.relative_to(ws_resolved)
            except Exception:
                continue
            if not resolved.exists() or not resolved.is_file():
                continue
            rel = resolved.relative_to(ws_resolved).as_posix()
            key = (rel, line_no)
            if key in seen:
                continue
            seen.add(key)
            try:
                lines = resolved.read_text(encoding="utf-8", errors="ignore").splitlines()
                s_idx = max(1, line_no - 4)
                e_idx = min(len(lines), line_no + 5)
                numbered = "\n".join(f"{ln} | {lines[ln - 1]}" for ln in range(s_idx, e_idx + 1))
                slices.append({"file": rel, "line": line_no, "snippet": numbered})
            except OSError:
                continue
            if len(slices) >= 3:
                break
        return slices

    def _write_html_artifact(self, report: dict[str, Any], run_id: str) -> Path:
        path = self.artifacts_dir / f"agent_run_{run_id}.html"
        esc = html.escape
        step_rows = "".join(
            f"<tr><td>#{s['step']}</td><td><code>{esc(s['tool'])}</code></td>"
            f"<td>{esc(s['title'])}</td><td>{esc(s['status'])}</td>"
            f"<td>{s['duration_ms']} ms</td><td>{esc(s.get('summary', ''))}</td></tr>"
            for s in (report.get("agent_steps") or [])
        )
        cli_block = ""
        cli = report.get("cli_result")
        if cli:
            out_txt = ((cli.get("stdout") or "") + "\n" + (cli.get("stderr") or "")).strip()[:4000]
            cli_block = (
                f"<section class='card'><h2>Output CLI: <code>{esc(cli.get('command', ''))}</code> "
                f"(exit={cli.get('exit_code')})</h2><pre>{esc(out_txt or '(kosong)')}</pre></section>"
            )
        doc = f"""<!DOCTYPE html>
<html lang="id"><head><meta charset="UTF-8" /><title>Coding Agent Report — {esc(run_id)}</title>
<style>
  body {{ font-family: system-ui, sans-serif; background:#0d1117; color:#e6edf3; padding:24px; margin:0; }}
  .wrap {{ max-width:980px; margin:0 auto; display:flex; flex-direction:column; gap:14px; }}
  .card {{ background:#161b22; border:1px solid #30363d; border-radius:10px; padding:16px; }}
  h1 {{ margin:0 0 6px; font-size:19px; }} h2 {{ margin:0 0 8px; font-size:14.5px; color:#79c0ff; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
  td, th {{ border-bottom:1px solid #30363d; padding:7px; text-align:left; }}
  pre {{ background:#0d1117; border:1px solid #30363d; border-radius:8px; padding:12px; overflow:auto; font-size:12px; }}
  code {{ background:rgba(110,118,129,0.2); padding:1px 5px; border-radius:4px; }}
</style></head><body><div class="wrap">
  <section class="card"><h1>Autonomous Local Coding Agent Report</h1>
  <p><strong>Tujuan:</strong> {esc(report.get('goal', ''))}<br/>
  <strong>Workspace:</strong> <code>{esc(report.get('workspace', ''))}</code></p></section>
  <section class="card"><h2>Langkah Eksekusi Agen</h2><table>
  <tr><th>#</th><th>Tool</th><th>Langkah</th><th>Status</th><th>Durasi</th><th>Ringkasan</th></tr>
  {step_rows}</table></section>
  {cli_block}
</div></body></html>"""
        path.write_text(doc, encoding="utf-8")
        return path

    def run(
        self,
        goal: str,
        workspace_path: str | Path,
        explicit_cli: str = "",
        wants_cli: bool = True,
        search_term: str = "",
    ) -> dict[str, Any]:
        """Menjalankan loop Coding Agent multi-langkah pada workspace lokal."""
        started = time.monotonic()
        run_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        ws = Path(workspace_path).expanduser().resolve()
        if not ws.exists() or not ws.is_dir():
            return {
                "ok": False,
                "error": f"Direktori workspace tidak ditemukan: `{workspace_path}`",
                "agent_steps": [],
            }

        steps: list[dict[str, Any]] = []

        # Step 1: Scan Workspace
        t1 = time.monotonic()
        scan_info = self.scan_workspace(ws)
        steps.append(
            {
                "step": 1,
                "tool": "scan_workspace",
                "title": "Memindai struktur & stack workspace",
                "status": "done",
                "duration_ms": int((time.monotonic() - t1) * 1000),
                "summary": f"Stack: {', '.join(scan_info['stacks'])} ({scan_info['total_source_files']} file sumber)",
            }
        )

        # Step 2: Pencarian simbol / kata kunci di workspace (bila diminta)
        search_hits: list[dict[str, Any]] = []
        if search_term:
            t2 = time.monotonic()
            search_hits = self.search_workspace(ws, search_term)
            steps.append(
                {
                    "step": len(steps) + 1,
                    "tool": "search_workspace",
                    "title": f"Mencari `{search_term}` di kode workspace",
                    "status": "done",
                    "duration_ms": int((time.monotonic() - t2) * 1000),
                    "summary": f"Ditemukan {len(search_hits)} lokasi cocok",
                }
            )

        # Step 3: Eksekusi CLI aman berbasis whitelist
        cli_result: dict[str, Any] | None = None
        error_diagnosis: dict[str, Any] | None = None
        error_slices: list[dict[str, Any]] = []

        cli_cmd = explicit_cli or (self._pick_default_cli_command(scan_info, ws) if wants_cli else "")
        if cli_cmd:
            t3 = time.monotonic()
            exec_res = self.executor.execute(
                command=cli_cmd,
                workspace_path=str(ws),
                timeout=35,
                confirmed=False,
            )
            cli_result = exec_res.to_dict()
            step_status = "done" if exec_res.success else ("warning" if exec_res.allowed else "blocked")
            steps.append(
                {
                    "step": len(steps) + 1,
                    "tool": "run_cli",
                    "title": f"Menjalankan CLI `{cli_cmd}`",
                    "status": step_status,
                    "duration_ms": int((time.monotonic() - t3) * 1000),
                    "summary": (
                        f"Sukses (exit=0)"
                        if exec_res.success
                        else (f"Exit={exec_res.exit_code}: {(exec_res.error or exec_res.stderr or exec_res.stdout).splitlines()[0][:100] if (exec_res.error or exec_res.stderr or exec_res.stdout) else 'Gagal'}")
                    ),
                }
            )

            combined_out = f"{exec_res.stdout}\n{exec_res.stderr}".strip()
            if not exec_res.success and combined_out:
                t4 = time.monotonic()
                error_diagnosis = self.error_analyzer.analyze_text(combined_out)
                error_slices = self._read_error_slices(ws, combined_out)
                steps.append(
                    {
                        "step": len(steps) + 1,
                        "tool": "diagnose_errors",
                        "title": "Mendiagnosa error & membaca baris kode bermasalah",
                        "status": "done",
                        "duration_ms": int((time.monotonic() - t4) * 1000),
                        "summary": (
                            f"Diagnosa: {error_diagnosis['title']}"
                            if error_diagnosis
                            else f"Membaca {len(error_slices)} potongan kode sumber dari stack trace"
                        ),
                    }
                )

        report: dict[str, Any] = {
            "ok": True,
            "run_id": run_id,
            "goal": goal,
            "workspace": str(ws),
            "duration_ms": int((time.monotonic() - started) * 1000),
            "scan": scan_info,
            "search_term": search_term,
            "search_hits": search_hits,
            "cli_result": cli_result,
            "error_diagnosis": error_diagnosis,
            "error_slices": error_slices,
            "agent_steps": steps,
        }
        artifact = self._write_html_artifact(report, run_id)
        report["html_artifact_path"] = str(artifact)
        return report

    @staticmethod
    def format_report_markdown(report: dict[str, Any]) -> str:
        """Memformat hasil eksekusi Coding Agent menjadi ringkasan Bahasa Indonesia."""
        if not report.get("ok"):
            return f"**Coding Agent Gagal:** {report.get('error', 'Error tidak diketahui.')}"

        scan = report.get("scan") or {}
        ext_summary = ", ".join(f"`{ext}` ({cnt})" for ext, cnt in (scan.get("top_extensions") or []))
        lines = [
            f"**Laporan Autonomous Coding Agent (`{Path(report['workspace']).name}`):**",
            f"- **Stack Terdeteksi**: {', '.join(f'`{s}`' for s in scan.get('stacks', []))} | **Total file sumber**: `{scan.get('total_source_files', 0)}` ({ext_summary or '-'})",
        ]
        if scan.get("cubit_bloc_files"):
            lines.append(
                f"- **Arsitektur Flutter Cubit/BLoC**: `{len(scan['cubit_bloc_files'])}` file (`"
                + "`, `".join(scan["cubit_bloc_files"][:5])
                + "`)"
            )

        hits = report.get("search_hits") or []
        if report.get("search_term"):
            lines.append(f"\n**Hasil Pencarian Kode `{report['search_term']}` ({len(hits)} temuan):**")
            for h in hits[:8]:
                lines.append(f"- `{h['file']}:{h['line']}` → `{h['preview']}`")

        cli = report.get("cli_result")
        if cli:
            status_lbl = "LULUS (exit 0)" if cli.get("success") else f"PERLU PERBAIKAN (exit {cli.get('exit_code')})"
            lines.append(f"\n**Hasil CLI `{cli.get('command')}` — {status_lbl} ({cli.get('duration_ms')} ms):**")
            out_preview = ((cli.get("stderr") or "") + "\n" + (cli.get("stdout") or "")).strip()
            if out_preview:
                short_lines = [ln for ln in out_preview.splitlines() if ln.strip()][:8]
                lines.append("```\n" + "\n".join(short_lines)[:900] + "\n```")
            elif cli.get("error"):
                lines.append(f"- Catatan: `{cli['error']}`")

        diag = report.get("error_diagnosis")
        if diag:
            lines.append(f"\n{diag['answer']}")

        slices = report.get("error_slices") or []
        if slices:
            lines.append("\n**Konteks Baris Kode Bermasalah:**")
            for sl in slices[:2]:
                lines.append(f"- `{sl['file']}#L{sl['line']}`:\n```\n{sl['snippet'][:500]}\n```")

        return "\n".join(lines)

    @staticmethod
    def format_rag_context(report: dict[str, Any], max_chars: int = 1800) -> str:
        """Menyediakan bukti workspace + output CLI nyata untuk penalaran LLM lokal."""
        if not report.get("ok"):
            return ""
        scan = report.get("scan") or {}
        parts = [
            f"HASIL CODING AGENT LOKAL (workspace={report.get('workspace')}, stacks={scan.get('stacks')}):",
        ]
        cli = report.get("cli_result")
        if cli:
            out = ((cli.get("stderr") or "") + "\n" + (cli.get("stdout") or "")).strip()[:700]
            parts.append(f"CLI `{cli.get('command')}` exit={cli.get('exit_code')}:\n{out}")
        for sl in (report.get("error_slices") or [])[:2]:
            parts.append(f"Kode {sl['file']}#L{sl['line']}:\n{sl['snippet'][:450]}")
        for h in (report.get("search_hits") or [])[:5]:
            parts.append(f"Match {h['file']}:{h['line']} -> {h['preview']}")
        return "\n\n".join(parts)[:max_chars]

