"""Local PC Knowledge Indexer (100% Offline SQLite FTS5 + Cache Vision Gambar).

Mengindeks isi folder pengguna di laptop/komputer secara lokal, aman, dan inkremental:
- Folder standar OS: Documents, Downloads, Desktop, Pictures, Music, Videos (+ workspace aktif).
- Metadata semua file (nama, path, kategori, ukuran, tanggal ubah) + isi teks file aman <= 96 KB.
- Auto-deteksi semua proyek coding (Flutter/Dart, Python, Node/TS, Go, Rust, Laravel/PHP, Kotlin, Java).
- Cache hasil Vision LLM & OCR per gambar (berdasarkan path/nama + ukuran + mtime) sehingga
  pertanyaan ulang tentang gambar ATAU pencarian gambar berdasarkan objek (mis. "cari foto air terjun")
  terjawab instan (< 15 ms) tanpa menunggu ulang inferensi CPU!

Keamanan & Privasi:
- 100% disimpan lokal di `backend/data/local_pc_index.db` (0% upload cloud).
- Melewati folder sistem/rahasia (`.ssh`, `.gnupg`, `.aws`, `.config`, `.git`, `node_modules`, `.venv`)
  dan file sensitif (`.env*`, `*.pem`, `*.key`, `id_rsa*`, `credentials*`, `secrets*`, `*.kdbx`).
"""

from __future__ import annotations

import json
import os
import platform
import re
import sqlite3
import string
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from os_navigator import PROJECT_MARKERS, SENSITIVE_EXTENSIONS, SENSITIVE_FILENAMES, SKIP_DIRS


_EXTRA_SKIP_DIRS = SKIP_DIRS | frozenset(
    {
        ".ssh", ".gnupg", ".aws", ".kube", ".docker", ".config", ".mozilla",
        ".thunderbird", ".var", ".snap", "snap", ".vscode-server", ".android",
        # Folder sistem macOS & Windows
        "Library", "Applications", "System", "Volumes", "AppData", "ProgramData",
        "Application Data", "Program Files", "Program Files (x86)", "Recovery",
        "PerfLogs", "MSOCache", "OneDriveTemp", "Trash", ".Trash", ".Trash-1000", "lost+found",
        # Folder dependensi / artefak build lintas bahasa yang tidak perlu memenuhi indeks pribadi
        "vendor", "Pods", "bower_components", ".next", ".nuxt", "coverage",
        "site-packages", "dist-packages", "eggs", ".eggs", ".mypy_cache", ".pytest_cache",
        "DerivedData", "xcuserdata", "cmake-build-debug", "cmake-build-release",
    }
)

# Paket bundel macOS berbentuk direktori yang tidak boleh di-walk internalnya
_SKIP_DIR_SUFFIXES = (
    ".app", ".photoslibrary", ".musiclibrary", ".tvlibrary",
    ".framework", ".bundle", ".kext", ".xcodeproj", ".xcworkspace",
)

_SENSITIVE_NAME_RE = re.compile(
    r"(^|/)\.env(\.|$)|id_(rsa|ed25519|ecdsa|dsa)|credentials|secret|keystore|kdbx|cookie|wallet",
    re.IGNORECASE,
)

_CATEGORY_BY_EXT: dict[str, str] = {
    # Gambar
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image",
    ".gif": "image", ".bmp": "image", ".svg": "image", ".ico": "image", ".heic": "image",
    # Kode
    ".py": "code", ".dart": "code", ".js": "code", ".jsx": "code", ".ts": "code", ".tsx": "code",
    ".html": "code", ".htm": "code", ".css": "code", ".scss": "code", ".go": "code", ".rs": "code",
    ".kt": "code", ".kts": "code", ".java": "code", ".php": "code", ".rb": "code", ".swift": "code",
    ".c": "code", ".cpp": "code", ".h": "code", ".cs": "code", ".sql": "code", ".sh": "code",
    ".ex": "code", ".exs": "code", ".zig": "code", ".vue": "code", ".svelte": "code",
    # Dokumen
    ".md": "document", ".txt": "document", ".pdf": "document", ".doc": "document",
    ".docx": "document", ".xls": "document", ".xlsx": "document", ".ppt": "document",
    ".pptx": "document", ".odt": "document", ".rtf": "document",
    # Data / Konfigurasi
    ".json": "data", ".yaml": "data", ".yml": "data", ".toml": "data",
    ".xml": "data", ".csv": "data", ".ini": "data",
    # Audio & Video
    ".mp3": "audio", ".wav": "audio", ".flac": "audio", ".m4a": "audio", ".ogg": "audio", ".aac": "audio",
    ".mp4": "video", ".mkv": "video", ".avi": "video", ".mov": "video", ".webm": "video",
    # Arsip
    ".zip": "archive", ".tar": "archive", ".gz": "archive", ".rar": "archive", ".7z": "archive", ".deb": "archive",
}

_TEXT_READABLE_EXTS = frozenset(
    {
        ".md", ".txt", ".py", ".dart", ".js", ".jsx", ".ts", ".tsx", ".html", ".htm",
        ".css", ".scss", ".go", ".rs", ".kt", ".java", ".php", ".rb", ".swift", ".c",
        ".cpp", ".cs", ".sql", ".sh", ".json", ".yaml", ".yml", ".toml", ".csv", ".xml",
    }
)

_CATEGORY_LABELS_ID: dict[str, str] = {
    "image": "Gambar / Foto",
    "code": "Kode Sumber",
    "document": "Dokumen",
    "data": "Data / Config",
    "audio": "Audio / Musik",
    "video": "Video",
    "archive": "Arsip / Installer",
    "other": "Lainnya",
}


class LocalPCIndexer:
    """Indeks SQLite FTS5 persisten untuk seluruh data lokal pengguna di laptop/PC."""

    def __init__(
        self,
        db_path: str | Path,
        default_roots: list[tuple[str, Path]] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._default_roots = default_roots
        self._lock = threading.Lock()
        self._scanning = False
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS pc_files (
                    path TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    parent_dir TEXT NOT NULL,
                    root_label TEXT NOT NULL,
                    ext TEXT NOT NULL,
                    category TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    mtime REAL NOT NULL,
                    text_excerpt TEXT DEFAULT '',
                    vision_caption TEXT DEFAULT '',
                    vision_model TEXT DEFAULT '',
                    ocr_text TEXT DEFAULT '',
                    image_width INTEGER DEFAULT 0,
                    image_height INTEGER DEFAULT 0,
                    indexed_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pc_files_name ON pc_files(name COLLATE NOCASE);
                CREATE INDEX IF NOT EXISTS idx_pc_files_cat ON pc_files(category);
                CREATE INDEX IF NOT EXISTS idx_pc_files_mtime ON pc_files(mtime DESC);
                CREATE INDEX IF NOT EXISTS idx_pc_files_size ON pc_files(size_bytes DESC);
                CREATE INDEX IF NOT EXISTS idx_pc_files_name_size ON pc_files(name COLLATE NOCASE, size_bytes);

                CREATE VIRTUAL TABLE IF NOT EXISTS pc_files_fts USING fts5(
                    path UNINDEXED,
                    name,
                    parent_dir,
                    category,
                    text_excerpt,
                    vision_caption,
                    ocr_text
                );

                CREATE TABLE IF NOT EXISTS pc_projects (
                    path TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    project_type TEXT NOT NULL,
                    language TEXT NOT NULL,
                    marker TEXT NOT NULL,
                    detected_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pc_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    def get_default_roots(
        self,
        extra_workspace: str | Path | None = None,
        *,
        home_override: Path | None = None,
        system_override: str | None = None,
    ) -> list[tuple[str, Path]]:
        """Menentukan daftar folder aman milik pengguna lintas OS (Linux, macOS, Windows + OneDrive + Drive D/E)."""
        if self._default_roots is not None:
            roots = [(lbl, Path(p).resolve()) for lbl, p in self._default_roots if Path(p).exists()]
        else:
            home = (home_override or Path.home()).resolve()
            sys_name = system_override or platform.system()
            roots: list[tuple[str, Path]] = []
            seen_resolved: set[Path] = set()

            def _add_root(label: str, cand: Path) -> None:
                if cand.exists() and cand.is_dir():
                    res = cand.resolve()
                    if res not in seen_resolved:
                        seen_resolved.add(res)
                        roots.append((label, res))

            # 1. Folder standar lintas OS (Linux, macOS Movies/Developer, Windows)
            for label, names in (
                ("Downloads", ("Downloads", "Unduhan")),
                ("Desktop", ("Desktop",)),
                ("Pictures", ("Pictures", "Gambar")),
                ("Music", ("Music", "Musik")),
                ("Videos", ("Videos", "Video", "Movies")),
                ("Documents", ("Documents", "Dokumen")),
                ("Projects", ("Developer", "Projects", "Workspace")),
            ):
                for nm in names:
                    cand = home / nm
                    if cand.exists() and cand.is_dir():
                        _add_root(label, cand)
                        break

            # 2. Windows: dukung folder OneDrive yang sering jadi lokasi asli Documents/Desktop/Pictures
            if sys_name == "Windows":
                onedrive_candidates: list[Path] = []
                for env_k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
                    ev = os.environ.get(env_k, "").strip()
                    if ev:
                        onedrive_candidates.append(Path(ev))
                onedrive_candidates.append(home / "OneDrive")
                for od in onedrive_candidates:
                    if od.exists() and od.is_dir():
                        for sub_lbl in ("Documents", "Desktop", "Pictures"):
                            _add_root(f"OneDrive/{sub_lbl}", od / sub_lbl)
                        break

                # 3. Windows: sertakan drive data sekunder (D:\, E:\, dst., maks 2 drive) bila tersedia
                extra_drives = 0
                for letter in string.ascii_uppercase:
                    if letter in ("A", "B", "C"):
                        continue
                    drv = Path(f"{letter}:\\")
                    try:
                        if drv.exists() and drv.is_dir():
                            _add_root(f"Drive {letter}:", drv)
                            extra_drives += 1
                            if extra_drives >= 2:
                                break
                    except OSError:
                        continue

        if extra_workspace:
            ws_p = Path(extra_workspace).expanduser()
            if ws_p.exists() and ws_p.is_dir():
                ws_res = ws_p.resolve()
                if not any(ws_res == r or ws_res.is_relative_to(r) for _, r in roots):
                    roots.append(("Workspace", ws_res))
        return roots

    @staticmethod
    def _is_sensitive_file(file_path: Path) -> bool:
        name_low = file_path.name.lower()
        if name_low in SENSITIVE_FILENAMES:
            return True
        if file_path.suffix.lower() in SENSITIVE_EXTENSIONS:
            return True
        return bool(_SENSITIVE_NAME_RE.search(file_path.as_posix()))

    @staticmethod
    def _classify_ext(ext: str) -> str:
        return _CATEGORY_BY_EXT.get(ext.lower(), "other")

    def scan_all(
        self,
        roots: list[tuple[str, Path]] | None = None,
        extra_workspace: str | Path | None = None,
        max_files: int = 35_000,
        max_text_files: int = 2_500,
        max_depth: int = 6,
    ) -> dict[str, Any]:
        """Memindai folder lokal pengguna secara inkremental dan memperbarui indeks FTS5."""
        if not self._lock.acquire(blocking=False):
            return {"ok": True, "already_running": True, "message": "Pemindaian latar belakang sedang berjalan."}

        self._scanning = True
        started = time.monotonic()
        try:
            target_roots = roots if roots is not None else self.get_default_roots(extra_workspace)
            now = time.time()
            seen_paths: set[str] = set()
            projects_found: dict[str, dict[str, str]] = {}
            new_or_updated = 0
            unchanged = 0
            text_indexed = 0
            total_scanned = 0

            with self._connect() as conn:
                existing: dict[str, tuple[int, float, str, str, str, int, int]] = {}
                for row in conn.execute(
                    "SELECT path, size_bytes, mtime, vision_caption, vision_model, ocr_text, image_width, image_height FROM pc_files"
                ):
                    existing[row["path"]] = (
                        int(row["size_bytes"]),
                        float(row["mtime"]),
                        str(row["vision_caption"] or ""),
                        str(row["vision_model"] or ""),
                        str(row["ocr_text"] or ""),
                        int(row["image_width"] or 0),
                        int(row["image_height"] or 0),
                    )

                upsert_rows: list[tuple[Any, ...]] = []
                fts_updates: list[tuple[str, str, str, str, str, str, str]] = []
                per_root_cap = max(3000, max_files // max(1, len(target_roots)))

                for root_label, root_path in target_roots:
                    if not root_path.exists() or not root_path.is_dir():
                        continue
                    base_depth = len(root_path.parts)
                    root_scanned = 0
                    for cur_root, dirs, files in os.walk(root_path):
                        cur_p = Path(cur_root)
                        depth = len(cur_p.parts) - base_depth
                        if depth >= max_depth:
                            dirs[:] = []
                        else:
                            dirs[:] = sorted(
                                d for d in dirs
                                if d not in _EXTRA_SKIP_DIRS
                                and not d.startswith(".")
                                and not d.lower().endswith(_SKIP_DIR_SUFFIXES)
                            )

                        # Deteksi marker proyek pemrograman di folder ini (batasi kedalaman <= 4 agar sub-modul internal tidak duplikat)
                        if depth <= 4:
                            for fname in files:
                                if fname in PROJECT_MARKERS and str(cur_p) not in projects_found:
                                    meta_p = PROJECT_MARKERS[fname]
                                    projects_found[str(cur_p)] = {
                                        "path": str(cur_p),
                                        "name": cur_p.name,
                                        "project_type": meta_p["type"],
                                        "language": meta_p["language"],
                                        "marker": fname,
                                    }

                        for fname in files:
                            if fname.startswith("."):
                                continue
                            total_scanned += 1
                            root_scanned += 1
                            if total_scanned > max_files or root_scanned > per_root_cap:
                                break
                            fpath = cur_p / fname
                            if self._is_sensitive_file(fpath):
                                continue
                            try:
                                st = fpath.stat()
                            except OSError:
                                continue
                            p_str = str(fpath)
                            seen_paths.add(p_str)
                            ext = fpath.suffix.lower()
                            cat = self._classify_ext(ext)
                            prev = existing.get(p_str)
                            if prev and prev[0] == st.st_size and abs(prev[1] - st.st_mtime) < 1.0:
                                unchanged += 1
                                continue

                            excerpt = ""
                            if ext in _TEXT_READABLE_EXTS and st.st_size <= 96_000 and text_indexed < max_text_files:
                                try:
                                    raw_txt = fpath.read_text(encoding="utf-8", errors="ignore")
                                    excerpt = re.sub(r"\s+", " ", raw_txt).strip()[:2200]
                                    text_indexed += 1
                                except OSError:
                                    excerpt = ""

                            # Pertahankan cache Vision/OCR lama bila hanya metadata minor berubah
                            v_cap = prev[2] if prev else ""
                            v_mod = prev[3] if prev else ""
                            ocr_t = prev[4] if prev else ""
                            iw = prev[5] if prev else 0
                            ih = prev[6] if prev else 0

                            upsert_rows.append(
                                (
                                    p_str, fname, str(cur_p), root_label, ext, cat,
                                    int(st.st_size), float(st.st_mtime), excerpt,
                                    v_cap, v_mod, ocr_t, iw, ih, now,
                                )
                            )
                            fts_updates.append((p_str, fname, str(cur_p), cat, excerpt, v_cap, ocr_t))
                            new_or_updated += 1

                        if total_scanned > max_files or root_scanned > per_root_cap:
                            break
                    if total_scanned > max_files:
                        break

                if upsert_rows:
                    conn.executemany(
                        """
                        INSERT INTO pc_files (
                            path, name, parent_dir, root_label, ext, category,
                            size_bytes, mtime, text_excerpt, vision_caption, vision_model,
                            ocr_text, image_width, image_height, indexed_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(path) DO UPDATE SET
                            name=excluded.name,
                            parent_dir=excluded.parent_dir,
                            root_label=excluded.root_label,
                            ext=excluded.ext,
                            category=excluded.category,
                            size_bytes=excluded.size_bytes,
                            mtime=excluded.mtime,
                            text_excerpt=excluded.text_excerpt,
                            indexed_at=excluded.indexed_at
                        """,
                        upsert_rows,
                    )
                    conn.executemany("DELETE FROM pc_files_fts WHERE path = ?", [(r[0],) for r in fts_updates])
                    conn.executemany(
                        "INSERT INTO pc_files_fts (path, name, parent_dir, category, text_excerpt, vision_caption, ocr_text) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        fts_updates,
                    )

                # Bersihkan entri file yang sudah dihapus dari disk (khusus dalam root yang dipindai)
                root_prefixes = tuple(str(r).rstrip("/\\") + os.sep for _, r in target_roots)
                stale_paths = [
                    p for p in existing
                    if p.startswith(root_prefixes) and p not in seen_paths
                ]
                if stale_paths:
                    conn.executemany("DELETE FROM pc_files WHERE path = ?", [(p,) for p in stale_paths])
                    if len(stale_paths) > 50:
                        # Bulk rebuild FTS5 jauh lebih cepat daripada DELETE satu per satu pada kolom UNINDEXED
                        conn.execute("DELETE FROM pc_files_fts")
                        conn.execute(
                            "INSERT INTO pc_files_fts (path, name, parent_dir, category, text_excerpt, vision_caption, ocr_text) "
                            "SELECT path, name, parent_dir, category, text_excerpt, vision_caption, ocr_text FROM pc_files"
                        )
                    else:
                        conn.executemany("DELETE FROM pc_files_fts WHERE path = ?", [(p,) for p in stale_paths])

                # Simpan proyek pemrograman yang terdeteksi (sinkronkan agar sub-proyek vendor lama terhapus)
                conn.execute("DELETE FROM pc_projects")
                if projects_found:
                    conn.executemany(
                        """
                        INSERT INTO pc_projects (path, name, project_type, language, marker, detected_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (p["path"], p["name"], p["project_type"], p["language"], p["marker"], now)
                            for p in projects_found.values()
                        ],
                    )

                duration_ms = int((time.monotonic() - started) * 1000)
                conn.execute(
                    "INSERT OR REPLACE INTO pc_meta (key, value) VALUES (?, ?)",
                    ("last_scan_at", datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S")),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO pc_meta (key, value) VALUES (?, ?)",
                    ("last_scan_duration_ms", str(duration_ms)),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO pc_meta (key, value) VALUES (?, ?)",
                    ("roots_json", json.dumps([{"label": lbl, "path": str(rp)} for lbl, rp in target_roots])),
                )
                conn.commit()
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                except sqlite3.Error:
                    pass

            return {
                "ok": True,
                "already_running": False,
                "total_scanned": total_scanned,
                "new_or_updated": new_or_updated,
                "unchanged": unchanged,
                "projects_found": len(projects_found),
                "duration_ms": int((time.monotonic() - started) * 1000),
                "roots": [str(rp) for _, rp in target_roots],
            }
        finally:
            self._scanning = False
            self._lock.release()

    def start_background_scan(self, extra_workspace: str | Path | None = None) -> bool:
        """Menjalankan pemindaian lokal secara non-blocking di thread latar belakang."""
        if self._scanning:
            return False
        t = threading.Thread(
            target=self.scan_all,
            kwargs={"extra_workspace": extra_workspace},
            daemon=True,
            name="local-pc-indexer",
        )
        t.start()
        return True

    # ------------------------------------------------------------------
    # Cache Penglihatan Gambar (Vision LLM + OCR) untuk respons < 10 ms!
    # ------------------------------------------------------------------

    def save_image_vision_cache(
        self,
        file_name: str,
        size_bytes: int,
        vision_caption: str,
        vision_model: str = "",
        ocr_text: str = "",
        width: int = 0,
        height: int = 0,
        file_path: str = "",
        mtime: float | None = None,
    ) -> None:
        """Menyimpan deskripsi visual & OCR gambar ke indeks lokal agar tanya ulang & cari foto jadi instan."""
        caption_clean = (vision_caption or "").strip()
        if not caption_clean:
            return
        now = time.time()
        with self._connect() as conn:
            target_paths: list[str] = []
            if file_path and Path(file_path).exists():
                target_paths.append(str(Path(file_path).resolve()))
            # Juga perbarui entri asli di folder Downloads/Pictures yang memiliki nama & ukuran sama persis!
            if file_name and size_bytes > 0:
                for row in conn.execute(
                    "SELECT path FROM pc_files WHERE name = ? COLLATE NOCASE AND size_bytes = ?",
                    (file_name, int(size_bytes)),
                ):
                    if row["path"] not in target_paths:
                        target_paths.append(row["path"])

            if not target_paths and file_path:
                target_paths.append(str(file_path))

            for p_str in target_paths:
                p_obj = Path(p_str)
                ext = p_obj.suffix.lower() or ".jpg"
                eff_mtime = mtime if mtime is not None else (p_obj.stat().st_mtime if p_obj.exists() else now)
                conn.execute(
                    """
                    INSERT INTO pc_files (
                        path, name, parent_dir, root_label, ext, category,
                        size_bytes, mtime, text_excerpt, vision_caption, vision_model,
                        ocr_text, image_width, image_height, indexed_at
                    ) VALUES (?, ?, ?, ?, ?, 'image', ?, ?, '', ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(path) DO UPDATE SET
                        vision_caption=excluded.vision_caption,
                        vision_model=excluded.vision_model,
                        ocr_text=CASE WHEN excluded.ocr_text != '' THEN excluded.ocr_text ELSE pc_files.ocr_text END,
                        image_width=CASE WHEN excluded.image_width > 0 THEN excluded.image_width ELSE pc_files.image_width END,
                        image_height=CASE WHEN excluded.image_height > 0 THEN excluded.image_height ELSE pc_files.image_height END,
                        indexed_at=excluded.indexed_at
                    """,
                    (
                        p_str, file_name or p_obj.name, str(p_obj.parent), "LocalMedia", ext,
                        int(size_bytes), float(eff_mtime), caption_clean[:2000],
                        vision_model, (ocr_text or "")[:2000], int(width), int(height), now,
                    ),
                )
                conn.execute("DELETE FROM pc_files_fts WHERE path = ?", (p_str,))
                conn.execute(
                    "INSERT INTO pc_files_fts (path, name, parent_dir, category, text_excerpt, vision_caption, ocr_text) "
                    "SELECT path, name, parent_dir, category, text_excerpt, vision_caption, ocr_text FROM pc_files WHERE path = ?",
                    (p_str,),
                )
            conn.commit()

    def get_image_vision_cache(
        self,
        file_name: str = "",
        size_bytes: int = 0,
        file_path: str = "",
    ) -> dict[str, Any] | None:
        """Mengambil deskripsi visual gambar dari cache lokal (< 5 ms) bila gambar yang sama sudah pernah dilihat."""
        with self._connect() as conn:
            row = None
            if file_path:
                resolved = str(Path(file_path).resolve()) if Path(file_path).exists() else file_path
                row = conn.execute(
                    "SELECT path, name, vision_caption, vision_model, ocr_text, image_width, image_height, size_bytes "
                    "FROM pc_files WHERE path = ? AND vision_caption != '' LIMIT 1",
                    (resolved,),
                ).fetchone()
            if row is None and file_name and size_bytes > 0:
                row = conn.execute(
                    "SELECT path, name, vision_caption, vision_model, ocr_text, image_width, image_height, size_bytes "
                    "FROM pc_files WHERE name = ? COLLATE NOCASE AND size_bytes = ? AND vision_caption != '' LIMIT 1",
                    (file_name, int(size_bytes)),
                ).fetchone()
            if row is None:
                return None
            return dict(row)

    # ------------------------------------------------------------------
    # Pencarian & Ringkasan Instan (< 15 ms) untuk Pertanyaan Data Laptop
    # ------------------------------------------------------------------

    def get_overview(self) -> dict[str, Any]:
        with self._connect() as conn:
            total_row = conn.execute(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(size_bytes), 0) AS total_bytes FROM pc_files"
            ).fetchone()
            by_cat = {
                r["category"]: {"count": int(r["cnt"]), "size_mb": round(int(r["sz"]) / (1024 * 1024), 1)}
                for r in conn.execute(
                    "SELECT category, COUNT(*) AS cnt, COALESCE(SUM(size_bytes), 0) AS sz FROM pc_files GROUP BY category ORDER BY cnt DESC"
                )
            }
            by_root = {
                r["root_label"]: int(r["cnt"])
                for r in conn.execute(
                    "SELECT root_label, COUNT(*) AS cnt FROM pc_files GROUP BY root_label ORDER BY cnt DESC"
                )
            }
            projects = [
                dict(r)
                for r in conn.execute(
                    "SELECT path, name, project_type, language, marker FROM pc_projects ORDER BY name COLLATE NOCASE LIMIT 40"
                )
            ]
            vis_cached = int(
                conn.execute("SELECT COUNT(*) FROM pc_files WHERE vision_caption != ''").fetchone()[0]
            )
            meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM pc_meta")}
        total_bytes = int(total_row["total_bytes"]) if total_row else 0
        return {
            "total_files": int(total_row["cnt"]) if total_row else 0,
            "total_gb": round(total_bytes / (1024 ** 3), 2),
            "total_mb": round(total_bytes / (1024 ** 2), 1),
            "by_category": by_cat,
            "by_root": by_root,
            "projects": projects,
            "vision_cached_images": vis_cached,
            "scanning": self._scanning,
            "last_scan_at": meta.get("last_scan_at", ""),
            "last_scan_duration_ms": int(meta.get("last_scan_duration_ms", "0") or 0),
        }

    def search(
        self,
        query: str = "",
        category: str | None = None,
        order_by: str = "relevance",
        limit: int = 15,
    ) -> list[dict[str, Any]]:
        """Pencarian super cepat (< 15 ms) lintas nama file, folder, isi teks, dan caption gambar."""
        q = (query or "").strip()
        with self._connect() as conn:
            if not q:
                order_sql = "size_bytes DESC" if order_by == "size" else "mtime DESC"
                if category:
                    rows = conn.execute(
                        f"SELECT path, name, parent_dir, root_label, ext, category, size_bytes, mtime, vision_caption, text_excerpt "
                        f"FROM pc_files WHERE category = ? ORDER BY {order_sql} LIMIT ?",
                        (category, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        f"SELECT path, name, parent_dir, root_label, ext, category, size_bytes, mtime, vision_caption, text_excerpt "
                        f"FROM pc_files ORDER BY {order_sql} LIMIT ?",
                        (limit,),
                    ).fetchall()
                return [dict(r) for r in rows]

            results: list[dict[str, Any]] = []
            seen: set[str] = set()

            # 1. Cocok langsung nama file (LIKE) -> prioritas tertinggi
            like_pat = f"%{q}%"
            cat_clause = " AND category = ?" if category else ""
            params_like: list[Any] = [like_pat, like_pat]
            if category:
                params_like.append(category)
            params_like.append(limit)
            for r in conn.execute(
                f"SELECT path, name, parent_dir, root_label, ext, category, size_bytes, mtime, vision_caption, text_excerpt "
                f"FROM pc_files WHERE (name LIKE ? COLLATE NOCASE OR path LIKE ? COLLATE NOCASE){cat_clause} "
                f"ORDER BY mtime DESC LIMIT ?",
                params_like,
            ):
                d = dict(r)
                if d["path"] not in seen:
                    seen.add(d["path"])
                    results.append(d)

            # 2. Pencarian Full-Text FTS5 (isi dokumen + caption Vision + OCR!)
            if len(results) < limit:
                tokens = [re.sub(r"[^a-zA-Z0-9_]", "", t) for t in re.split(r"\s+", q) if len(t) >= 2]
                fts_q = " OR ".join(f'"{t}"*' for t in tokens[:6]) if tokens else ""
                if fts_q:
                    try:
                        fts_params: list[Any] = [fts_q]
                        if category:
                            fts_params.append(category)
                        fts_params.append(limit * 2)
                        sql = (
                            "SELECT f.path, f.name, f.parent_dir, f.root_label, f.ext, f.category, "
                            "f.size_bytes, f.mtime, f.vision_caption, f.text_excerpt "
                            "FROM pc_files_fts fts JOIN pc_files f ON f.path = fts.path "
                            "WHERE pc_files_fts MATCH ?"
                            + (" AND f.category = ?" if category else "")
                            + " ORDER BY bm25(pc_files_fts) LIMIT ?"
                        )
                        for r in conn.execute(sql, fts_params):
                            d = dict(r)
                            if d["path"] not in seen:
                                seen.add(d["path"])
                                results.append(d)
                                if len(results) >= limit:
                                    break
                    except sqlite3.OperationalError:
                        pass
            return results[:limit]

    def answer_pc_query(
        self,
        message: str,
        extra_workspace: str | Path | None = None,
    ) -> dict[str, Any] | None:
        """Menjawab pertanyaan tentang seluruh data lokal laptop secara instan (< 20 ms)."""
        raw = (message or "").strip()
        low = raw.lower()
        if not raw:
            return None

        # A. Perintah eksplisit scan/indeks ulang laptop / Mac / Windows
        if re.search(
            r"\b(scan\s+ulang|index(?:ing)?|indeks|pindai)\s+(?:semua\s+)?(?:data|file|isi)?\s*(?:laptop|komputer|pc|mac(?:book|os)?|windows)\b",
            low,
        ):
            res = self.scan_all(extra_workspace=extra_workspace)
            ov = self.get_overview()
            ans = (
                f"**Pemindaian Indeks Lokal Perangkat Selesai (`{res.get('duration_ms', 0)} ms`):**\n"
                f"- **Total File Terindeks**: `{ov['total_files']:,}` file (`{ov['total_gb']} GB`)\n"
                f"- **File Baru / Diperbarui**: `{res.get('new_or_updated', 0):,}` | **Tidak Berubah**: `{res.get('unchanged', 0):,}`\n"
                f"- **Proyek Coding Terdeteksi**: `{len(ov['projects'])}` proyek\n"
                f"- **Gambar dengan Cache Vision**: `{ov['vision_cached_images']}` gambar\n"
                f"- **Folder Dipindai**: {', '.join(f'`{r}`' for r in res.get('roots', []))}"
            )
            return {"answer": ans, "intent": "local_pc_index", "source_label": "Sumber: Local PC Knowledge Index (SQLite FTS5)"}

        mentions_pc = bool(
            re.search(
                r"\b(laptop\s*(?:saya|ku|ini)?|komputer\s*(?:saya|ku|ini)?|pc\s*(?:saya|ku|ini)?|"
                r"mac(?:book|os)?\s*(?:saya|ku|ini)?|windows\s*(?:saya|ku|ini)?|di\s+lokal|semua\s+file\s+saya)\b",
                low,
            )
        )
        if not mentions_pc:
            return None

        # Pastikan indeks sudah terisi minimal 1x secara otomatis bila masih kosong
        ov = self.get_overview()
        if ov["total_files"] == 0:
            self.scan_all(extra_workspace=extra_workspace)
            ov = self.get_overview()

        # B. Daftar proyek coding di laptop
        if re.search(r"\b(proyek|project|repo|codingan)\b", low):
            projs = ov["projects"]
            if not projs:
                ans = "Belum ada proyek coding terdeteksi di folder standar laptop Anda."
            else:
                lines = [
                    f"- **`{p['name']}`** ({p['project_type']}) → `{p['path']}`"
                    for p in projs[:20]
                ]
                ans = (
                    f"**Proyek Coding Terdeteksi di Laptop Anda ({len(projs)} proyek):**\n"
                    + "\n".join(lines)
                )
            return {"answer": ans, "intent": "local_pc_index", "source_label": "Sumber: Local PC Project Index (SQLite FTS5)"}

        # C. File terbesar / terbaru di laptop
        if re.search(r"\b(terbesar|paling\s+besar|terbaru|paling\s+baru|barusan)\b", low):
            wants_big = bool(re.search(r"\b(terbesar|paling\s+besar)\b", low))
            cat = self._extract_category_hint(low)
            hits = self.search(query="", category=cat, order_by=("size" if wants_big else "mtime"), limit=12)
            label_ord = "Terbesar" if wants_big else "Terbaru"
            lines = [
                f"- **`{h['name']}`** ({round(h['size_bytes'] / (1024 * 1024), 2)} MB · `{h['root_label']}`) → `{h['path']}`"
                for h in hits
            ]
            ans = (
                f"**{len(hits)} File {label_ord} di Laptop Anda:**\n"
                + ("\n".join(lines) if lines else "- Tidak ada data yang cocok.")
            )
            return {"answer": ans, "intent": "local_pc_index", "source_label": "Sumber: Local PC Knowledge Index (SQLite FTS5)"}

        # D. Cari file / foto / dokumen spesifik di seluruh laptop (termasuk pencarian isi dokumen & objek foto Vision!)
        m_search = re.search(
            r"\b(?:cari|temukan|dimana|di\s+mana|ada\s+(?:file|foto|gambar|dokumen|video|lagu|musik)?)\s+(.+?)(?:\s+(?:di\s+)?(?:laptop|komputer|pc|mac(?:book|os)?|windows|lokal).*)?$",
            raw,
            re.IGNORECASE,
        )
        cat_hint = self._extract_category_hint(low)
        wants_overview = bool(
            re.search(
                r"\b(isi\s+data|ringkasan|data\s+apa\s+saja|apa\s+saja\s+(?:isi|data|file)|semua\s+(?:data|isi)|status\s+indeks)\b",
                low,
            )
        )
        if not wants_overview and (m_search or cat_hint):
            raw_kw = m_search.group(1).strip() if m_search else ""
            # Bersihkan kata filler umum agar query FTS tajam
            clean_kw = re.sub(
                r"\b(file|berkas|foto|gambar|image|dokumen|document|video|lagu|musik|audio|yang|isinya|tentang|bernama|namanya|ada|apa|saja|aja|di|dalam|saya|ku|ini)\b",
                " ",
                raw_kw,
                flags=re.IGNORECASE,
            )
            clean_kw = re.sub(r"[?.,!]+", " ", clean_kw)
            clean_kw = re.sub(r"\s+", " ", clean_kw).strip()
            hits = self.search(query=clean_kw, category=cat_hint, limit=15)
            if hits:
                lines = []
                for h in hits:
                    sz_mb = round(h["size_bytes"] / (1024 * 1024), 2)
                    sz_txt = f"{sz_mb} MB" if sz_mb >= 0.1 else f"{round(h['size_bytes'] / 1024, 1)} KB"
                    cap_note = f" — *\"{h['vision_caption'][:110]}\"*" if h.get("vision_caption") else ""
                    lines.append(f"- **`{h['name']}`** ({sz_txt} · `{h['root_label']}`) → `{h['path']}`{cap_note}")
                hdr = f"Hasil Pencarian Lokal di Laptop untuk `{clean_kw or _CATEGORY_LABELS_ID.get(cat_hint or '', 'Semua File')}` ({len(hits)} ditemukan):"
                ans = f"**{hdr}**\n" + "\n".join(lines)
            else:
                ans = (
                    f"Tidak ditemukan file yang cocok dengan `{clean_kw or cat_hint}` di indeks lokal laptop "
                    f"({ov['total_files']:,} file terindeks, terakhir dipindai `{ov['last_scan_at'] or '-'}`). "
                    "Ketik `scan ulang data laptop saya` bila file baru saja ditambahkan."
                )
            return {"answer": ans, "intent": "local_pc_index", "source_label": "Sumber: Local PC Knowledge Index (SQLite FTS5)"}

        # E. Ringkasan lengkap isi data laptop
        cat_lines = [
            f"- **{_CATEGORY_LABELS_ID.get(k, k)}**: `{v['count']:,}` file (`{v['size_mb']} MB`)"
            for k, v in ov["by_category"].items()
        ]
        root_lines = ", ".join(f"`{k}` ({cnt:,})" for k, cnt in ov["by_root"].items()) or "-"
        proj_preview = ", ".join(f"`{p['name']}` ({p['language']})" for p in ov["projects"][:8]) or "belum ada"
        ans = (
            f"**Ringkasan Indeks Data Lokal Laptop Anda (`100% Offline`):**\n"
            f"- **Total File Terindeks**: `{ov['total_files']:,}` file (`{ov['total_gb']} GB`) · Terakhir scan: `{ov['last_scan_at'] or 'baru saja'}`\n"
            f"- **Folder Terpantau**: {root_lines}\n"
            f"- **Proyek Coding ({len(ov['projects'])})**: {proj_preview}\n"
            f"- **Gambar dengan Cache Vision**: `{ov['vision_cached_images']}` gambar (siap jawab instan `< 15 ms`)\n\n"
            f"**Komposisi File:**\n" + "\n".join(cat_lines) + "\n\n"
            "*Contoh pertanyaan instan: `cari foto air terjun di laptop saya`, `proyek coding apa saja di laptop saya`, "
            "`file terbesar di laptop saya`, atau `scan ulang data laptop saya`.*"
        )
        return {"answer": ans, "intent": "local_pc_index", "source_label": "Sumber: Local PC Knowledge Index (SQLite FTS5)"}

    @staticmethod
    def _extract_category_hint(low_msg: str) -> str | None:
        if re.search(r"\b(foto|gambar|image|jpeg|jpg|png|screenshot)\b", low_msg):
            return "image"
        if re.search(r"\b(pdf|dokumen|word|docx|excel|xlsx|ppt)\b", low_msg):
            return "document"
        if re.search(r"\b(video|film|mp4|mkv)\b", low_msg):
            return "video"
        if re.search(r"\b(lagu|musik|audio|mp3|sholawat|solawat)\b", low_msg):
            return "audio"
        if re.search(r"\b(zip|rar|arsip|tar)\b", low_msg):
            return "archive"
        return None
