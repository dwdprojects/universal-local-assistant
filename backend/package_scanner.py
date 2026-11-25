"""Package API Scanner lokal (pub-cache, site-packages, node_modules, go mod, cargo).

Memindai cache package lokal yang sudah terinstall di komputer user untuk:
1. Mengekstrak API publik package yang relevan ke tabel SQLite `symbols`.
2. Membaca `CHANGELOG.md` / `CHANGES.md` milik package untuk mendeteksi
   API deprecated dan breaking changes ke tabel `changelog_entries`.
"""

from __future__ import annotations

import os
import re
import sysconfig
from pathlib import Path
from typing import Any

from db_manager import IndexDatabase
from doc_indexer import DocIndexer
from sdk_scanner import SDKScanner


class PackageScanner:
    """Pemindai cache package lokal tanpa panggilan jaringan eksternal."""

    def __init__(
        self,
        db: IndexDatabase,
        sdk_scanner: SDKScanner,
        doc_indexer: DocIndexer,
        max_packages_per_lang: int = 12,
        max_files_per_package: int = 8,
    ) -> None:
        self.db = db
        self.sdk_scanner = sdk_scanner
        self.doc_indexer = doc_indexer
        self.max_packages_per_lang = max_packages_per_lang
        self.max_files_per_package = max_files_per_package

    def detect_package_caches(self, workspace_path: str | None = None) -> dict[str, Path]:
        """Mendeteksi direktori cache package lokal untuk tiap bahasa."""
        caches: dict[str, Path] = {}
        home = Path.home()

        # 1. Dart / Flutter (~/.pub-cache/hosted/pub.dev)
        pub_cache = Path(os.environ.get("PUB_CACHE", str(home / ".pub-cache")))
        pub_hosted = pub_cache / "hosted" / "pub.dev"
        if pub_hosted.exists():
            caches["dart"] = pub_hosted

        # 2. Python (site-packages environment aktif)
        purelib = sysconfig.get_paths().get("purelib")
        if purelib and Path(purelib).exists():
            caches["python"] = Path(purelib)

        # 3. JavaScript / TypeScript (node_modules workspace aktif)
        if workspace_path:
            nm = Path(workspace_path).expanduser().resolve() / "node_modules"
            if nm.exists():
                caches["javascript"] = nm

        # 4. Go module cache (GOPATH/pkg/mod atau ~/go/pkg/mod)
        gopath = Path(os.environ.get("GOPATH", str(home / "go")))
        go_mod_cache = gopath / "pkg" / "mod"
        if go_mod_cache.exists():
            caches["go"] = go_mod_cache

        # 5. Rust cargo registry (~/.cargo/registry/src)
        cargo_home = Path(os.environ.get("CARGO_HOME", str(home / ".cargo")))
        cargo_src = cargo_home / "registry" / "src"
        if cargo_src.exists():
            # Pilih subfolder registry pertama (mis. index.crates.io-...)
            subdirs = [d for d in cargo_src.iterdir() if d.is_dir()]
            if subdirs:
                caches["rust"] = subdirs[0]

        return caches

    def _scan_package_changelog(
        self, pkg_dir: Path, language: str, pkg_name: str, pkg_version: str
    ) -> int:
        """Membaca CHANGELOG package untuk mengekstrak breaking change & deprecated."""
        for fname in ("CHANGELOG.md", "CHANGES.md", "HISTORY.md", "changelog.md"):
            cl_path = pkg_dir / fname
            if cl_path.exists() and cl_path.is_file():
                changed = self.doc_indexer.index_file(
                    cl_path,
                    language=language,
                    source_name=f"package:{pkg_name}",
                    sdk_version=pkg_version,
                    rebuild_tfidf=False,
                )
                return 1 if changed else 0
        return 0

    def _scan_dart_packages(self, cache_dir: Path) -> dict[str, Any]:
        """Memindai package Dart di `~/.pub-cache/hosted/pub.dev`."""
        symbols: list[dict[str, Any]] = []
        changelogs = 0
        pkgs_scanned = 0

        for pkg_dir in sorted(cache_dir.iterdir()):
            if not pkg_dir.is_dir() or pkg_dir.name.startswith("."):
                continue
            m = re.match(r"^(.+)-([0-9][^-]*)$", pkg_dir.name)
            pkg_name = m.group(1) if m else pkg_dir.name
            pkg_ver = m.group(2) if m else ""
            source_name = f"package:{pkg_name}"

            lib_dir = pkg_dir / "lib"
            if lib_dir.exists():
                dart_files = sorted(lib_dir.rglob("*.dart"))[: self.max_files_per_package]
                for df in dart_files:
                    symbols.extend(self.sdk_scanner.parse_dart_file(df, pkg_ver, source_name))
            changelogs += self._scan_package_changelog(pkg_dir, "dart", pkg_name, pkg_ver)
            pkgs_scanned += 1
            if pkgs_scanned >= self.max_packages_per_lang:
                break

        self.db.clear_symbols_for_source("dart", source_prefix="package:")
        inserted = self.db.bulk_insert_symbols(symbols)
        return {"language": "dart", "packages_scanned": pkgs_scanned, "symbols_indexed": inserted, "changelogs_indexed": changelogs}

    def _scan_python_packages(self, site_packages: Path) -> dict[str, Any]:
        """Memindai package Python populer di `site-packages`."""
        symbols: list[dict[str, Any]] = []
        changelogs = 0
        pkgs_scanned = 0

        skip_prefixes = ("_", "pip", "setuptools", "wheel", "pkg_resources", "distutils")
        for pkg_dir in sorted(site_packages.iterdir()):
            if not pkg_dir.is_dir():
                continue
            name = pkg_dir.name
            if name.endswith((".dist-info", ".egg-info", "__pycache__")) or name.startswith(skip_prefixes):
                continue
            if not (pkg_dir / "__init__.py").exists():
                continue

            source_name = f"package:{name}"
            py_files = [pkg_dir / "__init__.py"] + [
                f for f in sorted(pkg_dir.glob("*.py")) if f.name != "__init__.py" and not f.name.startswith("_")
            ][: self.max_files_per_package - 1]
            for pf in py_files:
                symbols.extend(self.sdk_scanner.parse_python_file(pf, "", source_name))

            changelogs += self._scan_package_changelog(pkg_dir, "python", name, "")
            pkgs_scanned += 1
            if pkgs_scanned >= self.max_packages_per_lang:
                break

        self.db.clear_symbols_for_source("python", source_prefix="package:")
        inserted = self.db.bulk_insert_symbols(symbols)
        return {"language": "python", "packages_scanned": pkgs_scanned, "symbols_indexed": inserted, "changelogs_indexed": changelogs}

    def _scan_js_packages(self, node_modules: Path) -> dict[str, Any]:
        """Memindai package di `node_modules` (file deklarasi `.d.ts` + CHANGELOG)."""
        symbols: list[dict[str, Any]] = []
        changelogs = 0
        pkgs_scanned = 0

        for pkg_dir in sorted(node_modules.iterdir()):
            if not pkg_dir.is_dir() or pkg_dir.name.startswith("."):
                continue
            pkg_name = pkg_dir.name
            source_name = f"package:{pkg_name}"
            dts_files = sorted(pkg_dir.glob("*.d.ts"))[: self.max_files_per_package]
            if not dts_files and (pkg_dir / "types").exists():
                dts_files = sorted((pkg_dir / "types").glob("*.d.ts"))[: self.max_files_per_package]
            for f in dts_files:
                symbols.extend(self.sdk_scanner.parse_js_ts_file(f, "", source_name, "javascript"))
            changelogs += self._scan_package_changelog(pkg_dir, "javascript", pkg_name, "")
            pkgs_scanned += 1
            if pkgs_scanned >= self.max_packages_per_lang:
                break

        self.db.clear_symbols_for_source("javascript", source_prefix="package:")
        inserted = self.db.bulk_insert_symbols(symbols)
        return {"language": "javascript", "packages_scanned": pkgs_scanned, "symbols_indexed": inserted, "changelogs_indexed": changelogs}

    def _scan_rust_packages(self, cargo_src: Path) -> dict[str, Any]:
        """Memindai crate lokal di `~/.cargo/registry/src/`."""
        symbols: list[dict[str, Any]] = []
        changelogs = 0
        pkgs_scanned = 0

        for crate_dir in sorted(cargo_src.iterdir()):
            if not crate_dir.is_dir() or crate_dir.name.startswith("."):
                continue
            m = re.match(r"^(.+)-([0-9][^-]*)$", crate_dir.name)
            crate_name = m.group(1) if m else crate_dir.name
            crate_ver = m.group(2) if m else ""
            source_name = f"package:{crate_name}"

            src_dir = crate_dir / "src"
            if src_dir.exists():
                rs_files = sorted(src_dir.glob("*.rs"))[: self.max_files_per_package]
                for rf in rs_files:
                    symbols.extend(self.sdk_scanner.parse_rust_file(rf, crate_ver, source_name))
            changelogs += self._scan_package_changelog(crate_dir, "rust", crate_name, crate_ver)
            pkgs_scanned += 1
            if pkgs_scanned >= self.max_packages_per_lang:
                break

        self.db.clear_symbols_for_source("rust", source_prefix="package:")
        inserted = self.db.bulk_insert_symbols(symbols)
        return {"language": "rust", "packages_scanned": pkgs_scanned, "symbols_indexed": inserted, "changelogs_indexed": changelogs}

    def scan_all(
        self,
        workspace_path: str | None = None,
        target_languages: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Memindai seluruh cache package lokal yang terdeteksi."""
        caches = self.detect_package_caches(workspace_path=workspace_path)
        results: list[dict[str, Any]] = []

        for lang, cache_path in caches.items():
            if target_languages and lang not in target_languages:
                continue
            if lang == "dart":
                results.append(self._scan_dart_packages(cache_path))
            elif lang == "python":
                results.append(self._scan_python_packages(cache_path))
            elif lang == "javascript":
                results.append(self._scan_js_packages(cache_path))
            elif lang == "rust":
                results.append(self._scan_rust_packages(cache_path))

        return results

