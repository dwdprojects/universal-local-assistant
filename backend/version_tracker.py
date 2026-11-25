"""Version Tracker & Sync Orchestrator (Version Awareness - Bagian 4.3).

Mendeteksi versi SDK/runtime lokal (`flutter --version`, `dart --version`,
`python3 --version`, `node --version`, `go version`, `rustc --version`, dll.),
menyimpan versi terakhir yang telah di-index di SQLite, dan otomatis memicu
re-index (`sdk_scanner` + `package_scanner` + `doc_indexer`) bila versi berubah.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from db_manager import IndexDatabase, utc_now_iso
from doc_indexer import DocIndexer
from package_scanner import PackageScanner
from sdk_scanner import SDKScanner


# Definisi perintah pengecekan versi lokal per bahasa
VERSION_PROBES: dict[str, list[dict[str, Any]]] = {
    "dart": [
        {"tool": "Flutter", "cmd": ["flutter", "--version"], "regex": r"Flutter\s+([0-9]+\.[0-9]+\.[0-9]+[^\s]*)"},
        {"tool": "Dart", "cmd": ["dart", "--version"], "regex": r"version:\s+([0-9]+\.[0-9]+\.[0-9]+[^\s]*)"},
    ],
    "python": [
        {"tool": "Python", "cmd": ["python3", "--version"], "regex": r"Python\s+([0-9]+\.[0-9]+\.[0-9]+)"},
        {"tool": "Python", "cmd": ["python", "--version"], "regex": r"Python\s+([0-9]+\.[0-9]+\.[0-9]+)"},
    ],
    "javascript": [
        {"tool": "Node.js", "cmd": ["node", "--version"], "regex": r"v?([0-9]+\.[0-9]+\.[0-9]+)"},
    ],
    "typescript": [
        {"tool": "TypeScript", "cmd": ["tsc", "--version"], "regex": r"Version\s+([0-9]+\.[0-9]+\.[0-9]+)"},
    ],
    "go": [
        {"tool": "Go", "cmd": ["go", "version"], "regex": r"go([0-9]+\.[0-9]+(?:\.[0-9]+)?)"},
    ],
    "rust": [
        {"tool": "Rust", "cmd": ["rustc", "--version"], "regex": r"rustc\s+([0-9]+\.[0-9]+\.[0-9]+)"},
    ],
    "kotlin": [
        {"tool": "Kotlin", "cmd": ["kotlinc", "-version"], "regex": r"kotlinc[^\d]*([0-9]+\.[0-9]+\.[0-9]+)"},
        {"tool": "Kotlin", "cmd": ["kotlin", "-version"], "regex": r"version\s+([0-9]+\.[0-9]+\.[0-9]+)"},
    ],
    "java": [
        {"tool": "Java", "cmd": ["java", "-version"], "regex": r'version\s+"?([0-9]+(?:\.[0-9]+)*)'},
    ],
    "php": [
        {"tool": "PHP", "cmd": ["php", "-v"], "regex": r"PHP\s+([0-9]+\.[0-9]+\.[0-9]+)"},
    ],
}


def parse_semver(version_str: str) -> tuple[int, ...]:
    """Mengonversi string versi seperti '3.24.1' menjadi tuple angka untuk perbandingan."""
    nums = re.findall(r"\d+", version_str or "")
    return tuple(int(n) for n in nums[:3]) if nums else (0, 0, 0)


class VersionTracker:
    """Pelacak versi SDK lokal dan pemicu otomatis Local Knowledge Sync."""

    def __init__(
        self,
        db: IndexDatabase,
        sdk_scanner: SDKScanner,
        doc_indexer: DocIndexer,
        package_scanner: PackageScanner,
    ) -> None:
        self.db = db
        self.sdk_scanner = sdk_scanner
        self.doc_indexer = doc_indexer
        self.package_scanner = package_scanner

    @staticmethod
    def _run_probe(cmd: list[str], pattern: str) -> str | None:
        """Menjalankan satu perintah cek versi secara aman (shell=False, timeout singkat)."""
        if shutil.which(cmd[0]) is None:
            return None
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=6,
                shell=False,
            )
            combined = f"{proc.stdout}\n{proc.stderr}"
            match = re.search(pattern, combined, re.IGNORECASE)
            return match.group(1).strip() if match else None
        except Exception:
            return None

    def detect_installed_versions(
        self, version_overrides: dict[str, str] | None = None
    ) -> dict[str, dict[str, Any]]:
        """Mendeteksi versi seluruh SDK/bahasa yang terinstall di komputer lokal."""
        detected: dict[str, dict[str, Any]] = {}

        for lang, probes in VERSION_PROBES.items():
            # Jika user menyediakan override versi (mis. custom SDK lokal), gunakan itu
            if version_overrides and lang in version_overrides and version_overrides[lang]:
                detected[lang] = {
                    "language": lang,
                    "tool_name": probes[0]["tool"],
                    "version": str(version_overrides[lang]).strip(),
                    "installed": True,
                }
                continue

            found = None
            for probe in probes:
                ver = self._run_probe(probe["cmd"], probe["regex"])
                if ver:
                    found = {
                        "language": lang,
                        "tool_name": probe["tool"],
                        "version": ver,
                        "installed": True,
                    }
                    break

            if found:
                detected[lang] = found

        # Tambahkan juga bahasa kustom dari version_overrides yang tidak ada di VERSION_PROBES
        for lang, ver in (version_overrides or {}).items():
            norm = lang.lower().strip()
            if norm not in detected and ver:
                detected[norm] = {
                    "language": norm,
                    "tool_name": norm.capitalize(),
                    "version": str(ver).strip(),
                    "installed": True,
                }

        return detected

    def get_stored_versions(self) -> dict[str, dict[str, Any]]:
        """Membaca versi terakhir yang pernah di-index dari SQLite."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM sdk_versions ORDER BY language").fetchall()
        return {r["language"]: dict(r) for r in rows}

    def get_versions_report(self) -> dict[str, Any]:
        """Menggabungkan versi terinstall saat ini dengan status index di SQLite."""
        installed = self.detect_installed_versions()
        stored = self.get_stored_versions()
        all_langs = sorted(set(installed.keys()) | set(stored.keys()))

        items: list[dict[str, Any]] = []
        updates_pending: list[str] = []

        for lang in all_langs:
            inst = installed.get(lang)
            st = stored.get(lang)
            current_ver = inst["version"] if inst else (st["version"] if st else "")
            last_indexed = st["last_indexed_version"] if st else ""
            needs_sync = bool(inst and current_ver != last_indexed)
            if needs_sync:
                updates_pending.append(lang)

            items.append(
                {
                    "language": lang,
                    "tool_name": (inst or st or {}).get("tool_name", lang.capitalize()),
                    "current_version": current_ver,
                    "last_indexed_version": last_indexed or None,
                    "sdk_path": (st or {}).get("sdk_path", ""),
                    "symbols_count": (st or {}).get("symbols_count", 0),
                    "last_synced_at": (st or {}).get("last_synced_at"),
                    "needs_sync": needs_sync,
                }
            )

        return {
            "versions": items,
            "updates_pending": updates_pending,
            "stats": self.db.get_stats(),
        }

    def check_version_compatibility(self, language: str, min_sdk_version: str) -> dict[str, Any]:
        """Membandingkan versi SDK terinstall dengan `min_sdk_version` pada entry KB."""
        if not min_sdk_version:
            return {"compatible": True, "installed_version": None, "min_required": None}

        stored = self.get_stored_versions().get(language.lower())
        installed_ver = stored["version"] if stored else None
        if not installed_ver:
            return {"compatible": True, "installed_version": None, "min_required": min_sdk_version}

        compatible = parse_semver(installed_ver) >= parse_semver(min_sdk_version)
        return {
            "compatible": compatible,
            "installed_version": installed_ver,
            "min_required": min_sdk_version,
        }

    def sync(
        self,
        force: bool = False,
        workspace_path: str | None = None,
        custom_sdk_paths: dict[str, str] | None = None,
        version_overrides: dict[str, str] | None = None,
        target_languages: list[str] | None = None,
        include_packages: bool = True,
    ) -> dict[str, Any]:
        """Menjalankan Local Knowledge Sync penuh atau inkremental.

        Alur:
        1. Deteksi versi SDK lokal saat ini + lokasi path SDK.
        2. Bandingkan dengan `last_indexed_version` di SQLite.
        3. Bila versi berubah ATAU `force=True` ATAU belum pernah di-index:
           - Jalankan `sdk_scanner` (ekstrak class/widget/method/doc/deprecated)
           - Jalankan `doc_indexer` (index CHANGELOG/README/docs dengan hash comparison)
           - Jalankan `package_scanner` (index package lokal & changelog)
        4. Simpan versi baru + catatan notifikasi ke `sdk_versions` dan `sync_history`.
        5. Rebuild indeks TF-IDF gabungan agar `/chat` langsung memakai data terbaru.
        """
        installed = self.detect_installed_versions(version_overrides=version_overrides)
        stored = self.get_stored_versions()
        sdk_paths = self.sdk_scanner.detect_sdk_paths(
            custom_paths=custom_sdk_paths, workspace_path=workspace_path
        )

        # Pastikan bahasa dari custom_sdk_paths juga ikut diproses
        for lang, path in sdk_paths.items():
            if lang not in installed:
                ver = (version_overrides or {}).get(lang) or self._infer_version_from_dir(path) or "local"
                installed[lang] = {
                    "language": lang,
                    "tool_name": "Flutter" if (lang == "dart" and (path / "packages" / "flutter").exists()) else lang.capitalize(),
                    "version": ver,
                    "installed": True,
                }

        notifications: list[str] = []
        synced_languages: list[dict[str, Any]] = []
        skipped_languages: list[str] = []
        total_docs_indexed = 0
        now = utc_now_iso()

        for lang, info in sorted(installed.items()):
            if target_languages and lang not in target_languages:
                continue

            new_ver = info["version"]
            tool_name = info["tool_name"]
            prev = stored.get(lang)
            old_ver = prev["last_indexed_version"] if prev else ""
            old_sym_count = int(prev["symbols_count"]) if prev else 0
            sdk_path = sdk_paths.get(lang)

            version_changed = new_ver != old_ver
            if not force and not version_changed:
                skipped_languages.append(lang)
                continue

            # 1. Scan sumber SDK lokal
            sdk_result: dict[str, Any] = {"symbols_indexed": 0, "files_scanned": 0}
            if sdk_path and sdk_path.exists():
                sdk_result = self.sdk_scanner.scan_language_sdk(
                    language=lang,
                    sdk_path=sdk_path,
                    sdk_version=new_ver,
                    source_label=f"{tool_name} SDK",
                )
                # 2. Index dokumentasi / CHANGELOG / README di folder SDK
                doc_res = self.doc_indexer.index_directory(
                    root_dir=sdk_path,
                    language=lang,
                    source_name=f"{tool_name} SDK {new_ver}",
                    sdk_version=new_ver,
                    force=force,
                )
                total_docs_indexed += doc_res["indexed"]

            new_sym_count = int(sdk_result.get("symbols_indexed", 0))
            delta = max(0, new_sym_count - old_sym_count) if old_ver else new_sym_count

            if old_ver and old_ver != new_ver:
                notif = (
                    f"{tool_name} terdeteksi update dari {old_ver} ke {new_ver}. "
                    f"{delta if delta > 0 else new_sym_count} API telah di-index ulang."
                )
            elif not old_ver:
                notif = (
                    f"{tool_name} {new_ver} terdeteksi (index awal). "
                    f"{new_sym_count} API lokal telah di-index."
                )
            else:
                notif = (
                    f"{tool_name} {new_ver} di-sync ulang secara paksa. "
                    f"{new_sym_count} API lokal terindeks."
                )

            notifications.append(notif)

            with self.db.connect() as conn:
                conn.execute(
                    """
                    INSERT INTO sdk_versions (
                        language, tool_name, version, sdk_path,
                        last_indexed_version, last_synced_at, symbols_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(language) DO UPDATE SET
                        tool_name = excluded.tool_name,
                        version = excluded.version,
                        sdk_path = excluded.sdk_path,
                        last_indexed_version = excluded.last_indexed_version,
                        last_synced_at = excluded.last_synced_at,
                        symbols_count = excluded.symbols_count
                    """,
                    (
                        lang,
                        tool_name,
                        new_ver,
                        str(sdk_path) if sdk_path else "",
                        new_ver,
                        now,
                        new_sym_count,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO sync_history (
                        language, old_version, new_version, new_symbols_count, message, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (lang, old_ver, new_ver, new_sym_count, notif, now),
                )

            synced_languages.append(
                {
                    "language": lang,
                    "tool_name": tool_name,
                    "old_version": old_ver or None,
                    "new_version": new_ver,
                    "version_changed": version_changed,
                    "symbols_indexed": new_sym_count,
                    "files_scanned": sdk_result.get("files_scanned", 0),
                    "sdk_path": str(sdk_path) if sdk_path else "",
                    "notification": notif,
                }
            )

        # 3. Index dokumentasi & kode sumber workspace aktif (README/CHANGELOG/docs + simbol proyek user)
        workspace_scan: dict[str, Any] | None = None
        if workspace_path and Path(workspace_path).exists():
            ws_doc_res = self.doc_indexer.index_directory(
                root_dir=workspace_path,
                language="general",
                source_name=f"Workspace ({Path(workspace_path).name})",
                force=force,
            )
            total_docs_indexed += ws_doc_res["indexed"]
            workspace_scan = self.sdk_scanner.scan_workspace(workspace_path)
            if workspace_scan["symbols_indexed"] > 0:
                notifications.append(
                    f"Workspace '{workspace_scan['workspace']}': "
                    f"{workspace_scan['symbols_indexed']} simbol kode proyek berhasil di-index."
                )
            self.doc_indexer.start_watching(workspace_path)

        # 4. Scan cache package lokal (pub-cache, site-packages, node_modules, cargo)
        package_results: list[dict[str, Any]] = []
        if include_packages and (synced_languages or force):
            package_results = self.package_scanner.scan_all(
                workspace_path=workspace_path,
                target_languages=target_languages,
            )

        # 5. Rebuild indeks TF-IDF gabungan untuk /chat
        index_counts = self.doc_indexer.rebuild_search_index()

        if not notifications and skipped_languages:
            notifications.append(
                f"Semua SDK ({', '.join(skipped_languages)}) sudah sinkron dengan versi terbaru. "
                "Gunakan force=true bila ingin memaksa re-index penuh."
            )

        return {
            "status": "ok",
            "synced_at": now,
            "synced_languages": synced_languages,
            "skipped_languages": skipped_languages,
            "package_results": package_results,
            "documents_indexed": total_docs_indexed,
            "notifications": notifications,
            "index_totals": index_counts,
            "stats": self.db.get_stats(),
        }

    @staticmethod
    def _infer_version_from_dir(sdk_path: Path) -> str | None:
        """Membaca file `version` (standar Flutter SDK) atau `VERSION` bila ada."""
        for fname in ("version", "VERSION", "version.txt"):
            vfile = sdk_path / fname
            if vfile.exists() and vfile.is_file():
                text = vfile.read_text(encoding="utf-8", errors="ignore").strip()
                if text and len(text) <= 40:
                    return text.splitlines()[0].strip()
        return None

    def get_whats_new(
        self, language: str | None = None, limit: int = 30
    ) -> dict[str, Any]:
        """Mengambil ringkasan perubahan changelog, breaking changes, deprecated, & riwayat sync."""
        with self.db.connect() as conn:
            if language:
                norm_lang = language.lower().strip()
                cl_rows = conn.execute(
                    """
                    SELECT language, source_name, version, category, summary, file_path, detected_at
                    FROM changelog_entries
                    WHERE language = ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (norm_lang, limit),
                ).fetchall()
                dep_rows = conn.execute(
                    """
                    SELECT symbol_name, kind, language, sdk_version, source_name,
                           file_path, deprecated_replacement
                    FROM symbols
                    WHERE deprecated = 1 AND language = ?
                    ORDER BY symbol_name LIMIT 25
                    """,
                    (norm_lang,),
                ).fetchall()
                hist_rows = conn.execute(
                    """
                    SELECT language, old_version, new_version, new_symbols_count, message, created_at
                    FROM sync_history
                    WHERE language = ?
                    ORDER BY id DESC LIMIT 15
                    """,
                    (norm_lang,),
                ).fetchall()
            else:
                cl_rows = conn.execute(
                    """
                    SELECT language, source_name, version, category, summary, file_path, detected_at
                    FROM changelog_entries
                    ORDER BY id DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                dep_rows = conn.execute(
                    """
                    SELECT symbol_name, kind, language, sdk_version, source_name,
                           file_path, deprecated_replacement
                    FROM symbols
                    WHERE deprecated = 1
                    ORDER BY language, symbol_name LIMIT 25
                    """
                ).fetchall()
                hist_rows = conn.execute(
                    """
                    SELECT language, old_version, new_version, new_symbols_count, message, created_at
                    FROM sync_history
                    ORDER BY id DESC LIMIT 15
                    """
                ).fetchall()

        return {
            "language_filter": language or "all",
            "changelog_entries": [dict(r) for r in cl_rows],
            "deprecated_apis": [dict(r) for r in dep_rows],
            "sync_history": [dict(r) for r in hist_rows],
        }

