"""Manajemen database SQLite lokal untuk Universal Local Coding Assistant.

Modul ini menyediakan koneksi dan skema SQLite terpusat (`data/index.db`) yang
digunakan oleh fitur Local Knowledge Sync:
- sdk_scanner.py      (tabel `symbols`)
- doc_indexer.py      (tabel `documents`, `changelog_entries`)
- version_tracker.py  (tabel `sdk_versions`, `sync_history`)
- package_scanner.py  (tabel `symbols`, `changelog_entries`)
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    """Mengembalikan timestamp UTC dalam format ISO-8601."""
    return datetime.now(timezone.utc).isoformat()


class IndexDatabase:
    """Wrapper ringan dan thread-safe untuk penyimpanan index lokal SQLite."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def connect(self) -> sqlite3.Connection:
        """Membuka koneksi SQLite dengan Row factory dan mode WAL."""
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def init_schema(self) -> None:
        """Membuat seluruh tabel index lokal jika belum ada."""
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS symbols (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol_name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    language TEXT NOT NULL,
                    sdk_version TEXT DEFAULT '',
                    source_name TEXT DEFAULT '',
                    file_path TEXT NOT NULL,
                    line_number INTEGER DEFAULT 1,
                    doc_comment TEXT DEFAULT '',
                    signature TEXT DEFAULT '',
                    deprecated INTEGER DEFAULT 0,
                    deprecated_replacement TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_symbols_lang ON symbols(language);
                CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(symbol_name);
                CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file_path);

                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    language TEXT NOT NULL,
                    source_name TEXT DEFAULT '',
                    sdk_version TEXT DEFAULT '',
                    doc_type TEXT DEFAULT 'guide',
                    file_path TEXT UNIQUE NOT NULL,
                    file_hash TEXT NOT NULL,
                    content TEXT NOT NULL,
                    code_examples TEXT DEFAULT '[]',
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_docs_lang ON documents(language);

                CREATE TABLE IF NOT EXISTS changelog_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    language TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    version TEXT DEFAULT '',
                    category TEXT DEFAULT 'general',
                    summary TEXT NOT NULL,
                    file_path TEXT DEFAULT '',
                    detected_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_changelog_lang ON changelog_entries(language);

                CREATE TABLE IF NOT EXISTS sdk_versions (
                    language TEXT PRIMARY KEY,
                    tool_name TEXT NOT NULL,
                    version TEXT NOT NULL,
                    sdk_path TEXT DEFAULT '',
                    last_indexed_version TEXT DEFAULT '',
                    last_synced_at TEXT DEFAULT '',
                    symbols_count INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS sync_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    language TEXT NOT NULL,
                    old_version TEXT DEFAULT '',
                    new_version TEXT DEFAULT '',
                    new_symbols_count INTEGER DEFAULT 0,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def clear_symbols_for_source(self, language: str, source_prefix: str | None = None) -> int:
        """Menghapus simbol lama sebelum re-index agar tidak terjadi duplikasi."""
        with self.connect() as conn:
            if source_prefix:
                cursor = conn.execute(
                    "DELETE FROM symbols WHERE language = ? AND source_name LIKE ?",
                    (language, f"{source_prefix}%"),
                )
            else:
                cursor = conn.execute(
                    "DELETE FROM symbols WHERE language = ?",
                    (language,),
                )
            return cursor.rowcount

    def bulk_insert_symbols(self, records: list[dict[str, Any]]) -> int:
        """Menyimpan banyak simbol hasil scan sekaligus dalam satu transaksi."""
        if not records:
            return 0
        now = utc_now_iso()
        rows = [
            (
                r.get("symbol_name", ""),
                r.get("kind", "symbol"),
                r.get("language", "unknown"),
                r.get("sdk_version", ""),
                r.get("source_name", ""),
                r.get("file_path", ""),
                int(r.get("line_number", 1)),
                r.get("doc_comment", ""),
                r.get("signature", ""),
                1 if r.get("deprecated") else 0,
                r.get("deprecated_replacement", ""),
                now,
            )
            for r in records
            if r.get("symbol_name")
        ]
        with self.connect() as conn:
            conn.executemany(
                """
                INSERT INTO symbols (
                    symbol_name, kind, language, sdk_version, source_name,
                    file_path, line_number, doc_comment, signature,
                    deprecated, deprecated_replacement, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        if len(rows) >= 50:
            self.checkpoint_wal(truncate=True)
        return len(rows)

    def checkpoint_wal(self, truncate: bool = True) -> dict[str, Any]:
        """Menjalankan SQLite WAL checkpoint agar file `index.db-wal` tidak membengkak."""
        mode = "TRUNCATE" if truncate else "PASSIVE"
        try:
            with self.connect() as conn:
                row = conn.execute(f"PRAGMA wal_checkpoint({mode});").fetchone()
            return {
                "ok": True,
                "mode": mode,
                "busy": int(row[0]) if row else 0,
                "log_frames": int(row[1]) if row else 0,
                "checkpointed_frames": int(row[2]) if row else 0,
            }
        except sqlite3.Error as exc:
            return {"ok": False, "mode": mode, "error": str(exc)}

    def upsert_document(
        self,
        title: str,
        language: str,
        source_name: str,
        sdk_version: str,
        doc_type: str,
        file_path: str,
        file_hash: str,
        content: str,
        code_examples: list[dict[str, str]],
    ) -> bool:
        """Menyimpan atau memperbarui dokumen berdasarkan hash file.

        Mengembalikan True jika dokumen baru atau berubah, False jika tidak berubah.
        """
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT file_hash FROM documents WHERE file_path = ?",
                (file_path,),
            ).fetchone()
            if existing and existing["file_hash"] == file_hash:
                return False

            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO documents (
                    title, language, source_name, sdk_version, doc_type,
                    file_path, file_hash, content, code_examples, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    title = excluded.title,
                    language = excluded.language,
                    source_name = excluded.source_name,
                    sdk_version = excluded.sdk_version,
                    doc_type = excluded.doc_type,
                    file_hash = excluded.file_hash,
                    content = excluded.content,
                    code_examples = excluded.code_examples,
                    updated_at = excluded.updated_at
                """,
                (
                    title,
                    language,
                    source_name,
                    sdk_version,
                    doc_type,
                    file_path,
                    file_hash,
                    content,
                    json.dumps(code_examples, ensure_ascii=False),
                    now,
                ),
            )
            return True

    def replace_changelog_for_file(
        self, file_path: str, entries: list[dict[str, Any]]
    ) -> int:
        """Mengganti entri changelog untuk satu file dokumen."""
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM changelog_entries WHERE file_path = ?",
                (file_path,),
            )
            if not entries:
                return 0
            conn.executemany(
                """
                INSERT INTO changelog_entries (
                    language, source_name, version, category,
                    summary, file_path, detected_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        e.get("language", "general"),
                        e.get("source_name", ""),
                        e.get("version", ""),
                        e.get("category", "general"),
                        e.get("summary", ""),
                        file_path,
                        now,
                    )
                    for e in entries
                ],
            )
        return len(entries)

    def get_stats(self) -> dict[str, Any]:
        """Mengambil ringkasan jumlah simbol, dokumen, changelog, dan versi."""
        with self.connect() as conn:
            symbols_count = conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
            docs_count = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            changelog_count = conn.execute(
                "SELECT COUNT(*) FROM changelog_entries"
            ).fetchone()[0]
            deprecated_count = conn.execute(
                "SELECT COUNT(*) FROM symbols WHERE deprecated = 1"
            ).fetchone()[0]
            lang_rows = conn.execute(
                "SELECT language, COUNT(*) as total FROM symbols GROUP BY language"
            ).fetchall()
            last_sync_row = conn.execute(
                "SELECT MAX(last_synced_at) as last_sync FROM sdk_versions"
            ).fetchone()

        return {
            "symbols_count": symbols_count,
            "documents_count": docs_count,
            "changelog_count": changelog_count,
            "deprecated_symbols_count": deprecated_count,
            "symbols_by_language": {r["language"]: r["total"] for r in lang_rows},
            "last_synced_at": last_sync_row["last_sync"] if last_sync_row else None,
        }

