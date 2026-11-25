"""Documentation Indexer lokal berbasis TF-IDF, SHA-256 hashing, dan Watchdog.

Bertanggung jawab untuk:
1. Membaca file dokumentasi lokal: CHANGELOG.md, README.md, folder docs/, dll.
2. Mengekstrak teks + contoh kode (fenced markdown code blocks) serta entri changelog
   (Added, Changed, Deprecated, Breaking Changes).
3. Menggunakan SHA-256 hash comparison agar hanya file yang berubah yang di-index ulang.
4. Membangun indeks TF-IDF in-memory untuk pencarian cosine similarity + fuzzy matching
   terhadap simbol SDK dan dokumen lokal.
5. Menyediakan pemantau file otomatis (`watchdog`) untuk re-index inkremental saat
   dokumentasi lokal berubah.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from db_manager import IndexDatabase


class _DocChangeHandler(FileSystemEventHandler):
    """Handler watchdog untuk memicu re-index inkremental saat file `.md` berubah."""

    def __init__(self, indexer: "DocIndexer", language: str, source_name: str) -> None:
        super().__init__()
        self.indexer = indexer
        self.language = language
        self.source_name = source_name

    def on_modified(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        path = Path(str(event.src_path))
        if path.suffix.lower() in (".md", ".markdown", ".txt"):
            self.indexer.index_file(
                path, language=self.language, source_name=self.source_name, rebuild_tfidf=True
            )

    def on_created(self, event: FileSystemEvent) -> None:
        self.on_modified(event)


class DocIndexer:
    """Mesin pengindeks dokumentasi lokal & pencari gabungan (simbol SDK + docs)."""

    DOC_FILENAMES = frozenset(
        {"readme.md", "changelog.md", "changes.md", "history.md", "migration.md", "breaking_changes.md"}
    )

    def __init__(self, db: IndexDatabase, max_docs_per_dir: int = 80) -> None:
        self.db = db
        self.max_docs_per_dir = max_docs_per_dir
        self._lock = threading.RLock()

        # Indeks TF-IDF in-memory untuk dokumen & simbol dari SQLite
        self._symbol_rows: list[dict[str, Any]] = []
        self._symbol_vectorizer: TfidfVectorizer | None = None
        self._symbol_matrix: Any = None

        self._doc_rows: list[dict[str, Any]] = []
        self._doc_vectorizer: TfidfVectorizer | None = None
        self._doc_matrix: Any = None

        self._observer: Observer | None = None
        self._watched_dirs: set[str] = set()
        self.rebuild_search_index()

    # ------------------------------------------------------------------
    # Parsing Markdown & Changelog
    # ------------------------------------------------------------------

    @staticmethod
    def _compute_hash(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8", errors="ignore")).hexdigest()

    @staticmethod
    def _extract_code_blocks(markdown_text: str) -> list[dict[str, str]]:
        """Mengekstrak blok kode ```lang ... ``` dari dokumentasi Markdown."""
        blocks: list[dict[str, str]] = []
        pattern = re.compile(r"```([a-zA-Z0-9_+-]*)\n(.*?)```", re.DOTALL)
        for match in pattern.finditer(markdown_text):
            lang = match.group(1).strip().lower()
            code = match.group(2).strip()
            if code and len(code) <= 4000:
                blocks.append({"language": lang, "code": code})
            if len(blocks) >= 12:
                break
        return blocks

    @staticmethod
    def _parse_changelog_entries(
        markdown_text: str, language: str, source_name: str
    ) -> list[dict[str, Any]]:
        """Mengekstrak daftar perubahan versi, breaking change, dan deprecated dari CHANGELOG.md."""
        entries: list[dict[str, Any]] = []
        current_version = "latest"
        current_category = "general"

        version_re = re.compile(r"^#{1,3}\s+\[?v?([0-9]+\.[0-9]+(?:\.[0-9]+)?[^\]]*)\]?")
        section_re = re.compile(r"^#{2,4}\s+(.+)$")
        bullet_re = re.compile(r"^\s*[-*+]\s+(.+)$")

        for line in markdown_text.splitlines():
            m_ver = version_re.match(line.strip())
            if m_ver:
                current_version = m_ver.group(1).strip()
                current_category = "general"
                continue

            m_sec = section_re.match(line.strip())
            if m_sec:
                heading = m_sec.group(1).lower()
                if "break" in heading:
                    current_category = "breaking"
                elif "deprecat" in heading:
                    current_category = "deprecated"
                elif "add" in heading or "new" in heading or "fitur" in heading:
                    current_category = "added"
                elif "fix" in heading:
                    current_category = "fixed"
                elif "chang" in heading:
                    current_category = "changed"
                continue

            m_bul = bullet_re.match(line)
            if m_bul:
                summary = m_bul.group(1).strip()
                if len(summary) < 8:
                    continue
                cat = current_category
                low = summary.lower()
                if "breaking" in low:
                    cat = "breaking"
                elif "deprecat" in low:
                    cat = "deprecated"
                elif "added" in low or "new " in low or "memperkenalkan" in low:
                    cat = "added"

                entries.append(
                    {
                        "language": language,
                        "source_name": source_name,
                        "version": current_version,
                        "category": cat,
                        "summary": summary[:400],
                    }
                )
                if len(entries) >= 60:
                    break
        return entries

    # ------------------------------------------------------------------
    # Indexing dokumen inkremental berbasis hash
    # ------------------------------------------------------------------

    def index_file(
        self,
        file_path: str | Path,
        language: str = "general",
        source_name: str = "Dokumentasi Lokal",
        sdk_version: str = "",
        force: bool = False,
        rebuild_tfidf: bool = False,
    ) -> bool:
        """Mengindeks satu file dokumentasi lokal jika isinya berubah (hash berbeda)."""
        path = Path(file_path).expanduser().resolve()
        if not path.exists() or not path.is_file():
            return False

        try:
            # Batasi ukuran file 512 KB agar index tetap cepat dan hemat memori
            if path.stat().st_size > 512 * 1024:
                return False
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False

        if not content.strip():
            return False

        file_hash = self._compute_hash(content) if not force else f"force:{self._compute_hash(content)}"
        fname_lower = path.name.lower()
        doc_type = "guide"
        if "changelog" in fname_lower or "changes" in fname_lower or "history" in fname_lower:
            doc_type = "changelog"
        elif "readme" in fname_lower:
            doc_type = "readme"

        # Ekstrak judul dari heading pertama Markdown
        title_match = re.search(r"^#\s+(.+)$", content, re.MULTILINE)
        title = title_match.group(1).strip()[:160] if title_match else path.name
        code_blocks = self._extract_code_blocks(content)

        changed = self.db.upsert_document(
            title=title,
            language=language.lower(),
            source_name=source_name,
            sdk_version=sdk_version,
            doc_type=doc_type,
            file_path=str(path),
            file_hash=file_hash,
            content=content[:40000],
            code_examples=code_blocks,
        )

        if changed and doc_type == "changelog":
            cl_entries = self._parse_changelog_entries(content, language.lower(), source_name)
            self.db.replace_changelog_for_file(str(path), cl_entries)

        if changed and rebuild_tfidf:
            self.rebuild_search_index()

        return changed

    def index_directory(
        self,
        root_dir: str | Path,
        language: str = "general",
        source_name: str = "Dokumentasi Lokal",
        sdk_version: str = "",
        force: bool = False,
    ) -> dict[str, Any]:
        """Memindai CHANGELOG.md, README.md, dan folder docs/ di direktori target."""
        root = Path(root_dir).expanduser().resolve()
        if not root.exists():
            return {"indexed": 0, "skipped": 0, "scanned": 0}

        skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv", "build", ".dart_tool", "target"}
        candidates: list[Path] = []

        # 1. File dokumentasi di root
        for item in sorted(root.iterdir()):
            if item.is_file() and item.name.lower() in self.DOC_FILENAMES:
                candidates.append(item)

        # 2. Subfolder docs/ atau doc/ jika ada (maks depth 3)
        for doc_folder_name in ("docs", "doc", "documentation", "packages/flutter"):
            doc_dir = root / doc_folder_name
            if not doc_dir.exists() or not doc_dir.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(doc_dir):
                dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".")]
                for fname in sorted(filenames):
                    if fname.lower().endswith(".md"):
                        candidates.append(Path(dirpath) / fname)
                        if len(candidates) >= self.max_docs_per_dir:
                            break
                if len(candidates) >= self.max_docs_per_dir:
                    break

        indexed = 0
        skipped = 0
        seen: set[Path] = set()
        for fpath in candidates:
            resolved = fpath.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            changed = self.index_file(
                resolved,
                language=language,
                source_name=source_name,
                sdk_version=sdk_version,
                force=force,
                rebuild_tfidf=False,
            )
            if changed:
                indexed += 1
            else:
                skipped += 1

        if indexed > 0:
            self.rebuild_search_index()

        return {"scanned": len(seen), "indexed": indexed, "skipped": skipped}

    # ------------------------------------------------------------------
    # Pemantauan file otomatis (Watchdog)
    # ------------------------------------------------------------------

    def start_watching(
        self, directory: str | Path, language: str = "general", source_name: str = "Workspace Docs"
    ) -> bool:
        """Memulai pemantauan direktori lokal dengan watchdog untuk re-index otomatis."""
        target = Path(directory).expanduser().resolve()
        if not target.exists() or not target.is_dir():
            return False

        key = str(target)
        with self._lock:
            if key in self._watched_dirs:
                return True
            if self._observer is None:
                self._observer = Observer()
                self._observer.daemon = True
                self._observer.start()
            handler = _DocChangeHandler(self, language=language, source_name=source_name)
            self._observer.schedule(handler, key, recursive=False)
            self._watched_dirs.add(key)
            return True

    def stop_watching(self) -> None:
        """Menghentikan seluruh thread watchdog dengan bersih."""
        with self._lock:
            if self._observer is not None:
                try:
                    self._observer.stop()
                    self._observer.join(timeout=2.0)
                except Exception:
                    pass
                self._observer = None
                self._watched_dirs.clear()

    # ------------------------------------------------------------------
    # Pencarian TF-IDF + Fuzzy terhadap Simbol SDK & Dokumentasi
    # ------------------------------------------------------------------

    def rebuild_search_index(self) -> dict[str, int]:
        """Membangun ulang matriks TF-IDF dari tabel `symbols` dan `documents` SQLite."""
        with self._lock:
            with self.db.connect() as conn:
                sym_rows = [
                    dict(r)
                    for r in conn.execute(
                        """
                        SELECT symbol_name, kind, language, sdk_version, source_name,
                               file_path, line_number, doc_comment, signature,
                               deprecated, deprecated_replacement
                        FROM symbols
                        """
                    ).fetchall()
                ]
                doc_rows = [
                    dict(r)
                    for r in conn.execute(
                        """
                        SELECT title, language, source_name, sdk_version, doc_type,
                               file_path, content, code_examples
                        FROM documents
                        """
                    ).fetchall()
                ]

            self._symbol_rows = sym_rows
            if sym_rows:
                sym_corpus = [
                    f"{r['symbol_name']} {r['symbol_name']} {r['kind']} {r['language']} "
                    f"{r['signature']} {r['doc_comment']}"
                    for r in sym_rows
                ]
                self._symbol_vectorizer = TfidfVectorizer(
                    lowercase=True,
                    ngram_range=(1, 2),
                    sublinear_tf=True,
                    token_pattern=r"(?u)\b[a-zA-Z0-9_+#.-]{2,}\b",
                )
                self._symbol_matrix = self._symbol_vectorizer.fit_transform(sym_corpus)
            else:
                self._symbol_vectorizer = None
                self._symbol_matrix = None

            self._doc_rows = doc_rows
            if doc_rows:
                doc_corpus = [
                    f"{r['title']} {r['title']} {r['language']} {r['source_name']} {r['content'][:6000]}"
                    for r in doc_rows
                ]
                self._doc_vectorizer = TfidfVectorizer(
                    lowercase=True,
                    ngram_range=(1, 2),
                    sublinear_tf=True,
                    token_pattern=r"(?u)\b[a-zA-Z0-9_+#.-]{2,}\b",
                )
                self._doc_matrix = self._doc_vectorizer.fit_transform(doc_corpus)
            else:
                self._doc_vectorizer = None
                self._doc_matrix = None

            return {"symbols": len(sym_rows), "documents": len(doc_rows)}

    def search_symbols(
        self, query: str, language: str | None = None, top_k: int = 5
    ) -> list[dict[str, Any]]:
        """Mencari simbol API SDK/package memakai TF-IDF cosine similarity + exact/fuzzy symbol match."""
        with self._lock:
            if not self._symbol_rows or self._symbol_vectorizer is None or self._symbol_matrix is None:
                return []

            query_clean = (query or "").strip()
            if not query_clean:
                return []

            q_lower = query_clean.lower()
            q_tokens = re.findall(r"[a-zA-Z_][a-zA-Z0-9_.]{2,}", query_clean)
            q_vec = self._symbol_vectorizer.transform([query_clean])
            cos_scores = cosine_similarity(q_vec, self._symbol_matrix).flatten()

            norm_lang = language.lower().strip() if language and language != "unknown" else None
            scored_results: list[dict[str, Any]] = []

            for idx, row in enumerate(self._symbol_rows):
                sym_name = row["symbol_name"]
                sym_lower = sym_name.lower()
                short_name = sym_lower.split(".")[-1]
                row_lang = row["language"].lower()

                tfidf_sc = float(cos_scores[idx])
                exact_bonus = 0.0

                # Bonus tinggi jika nama simbol SDK/widget muncul persis di pertanyaan user!
                if short_name in q_lower and len(short_name) >= 4:
                    if re.search(rf"(?<![a-z0-9_]){re.escape(short_name)}(?![a-z0-9_])", q_lower):
                        exact_bonus = 0.55
                elif q_tokens:
                    best_f = max(fuzz.ratio(short_name, tok.lower()) for tok in q_tokens)
                    if best_f >= 88 and len(short_name) >= 5:
                        exact_bonus = 0.35 * (best_f / 100.0)

                score = tfidf_sc * 0.75 + exact_bonus
                if score < 0.08:
                    continue

                if norm_lang:
                    if row_lang == norm_lang:
                        score += 0.14
                    else:
                        score *= 0.45

                scored_results.append(
                    {
                        **row,
                        "deprecated": bool(row["deprecated"]),
                        "score": round(min(1.0, score), 4),
                        "result_type": "sdk_symbol",
                    }
                )

            scored_results.sort(key=lambda r: r["score"], reverse=True)
            return scored_results[:top_k]

    def search_documents(
        self, query: str, language: str | None = None, top_k: int = 3
    ) -> list[dict[str, Any]]:
        """Mencari dokumentasi lokal (README/CHANGELOG/docs) dengan TF-IDF cosine similarity."""
        with self._lock:
            if not self._doc_rows or self._doc_vectorizer is None or self._doc_matrix is None:
                return []

            query_clean = (query or "").strip()
            if not query_clean:
                return []

            q_vec = self._doc_vectorizer.transform([query_clean])
            cos_scores = cosine_similarity(q_vec, self._doc_matrix).flatten()
            norm_lang = language.lower().strip() if language and language != "unknown" else None

            results: list[dict[str, Any]] = []
            for idx, row in enumerate(self._doc_rows):
                score = float(cos_scores[idx])
                if score < 0.06:
                    continue

                row_lang = row["language"].lower()
                if norm_lang:
                    if row_lang == norm_lang:
                        score += 0.12
                    elif row_lang != "general":
                        score *= 0.55

                # Ambil potongan paragraf paling relevan
                snippet = self._extract_relevant_excerpt(row["content"], query_clean)
                try:
                    code_examples = json.loads(row.get("code_examples") or "[]")
                except json.JSONDecodeError:
                    code_examples = []

                results.append(
                    {
                        "title": row["title"],
                        "language": row_lang,
                        "source_name": row["source_name"],
                        "sdk_version": row["sdk_version"],
                        "doc_type": row["doc_type"],
                        "file_path": row["file_path"],
                        "excerpt": snippet,
                        "code_examples": code_examples,
                        "score": round(min(1.0, score), 4),
                        "result_type": "local_doc",
                    }
                )

            results.sort(key=lambda r: r["score"], reverse=True)
            return results[:top_k]

    @staticmethod
    def _extract_relevant_excerpt(content: str, query: str, max_chars: int = 500) -> str:
        """Memilih potongan paragraf yang paling banyak memuat kata kunci query."""
        tokens = [t.lower() for t in re.findall(r"[a-zA-Z0-9_]{3,}", query)]
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]
        if not paragraphs:
            return content[:max_chars]

        best_para = paragraphs[0]
        best_hits = -1
        for para in paragraphs:
            low = para.lower()
            hits = sum(1 for tok in tokens if tok in low)
            if hits > best_hits:
                best_hits = hits
                best_para = para

        return best_para[:max_chars]

