"""Manajer Universal Knowledge Base berbasis JSON dan TF-IDF cosine similarity.

Bertanggung jawab untuk:
1. Membaca dan menyimpan `knowledge_base.json` secara thread-safe.
2. Membangun indeks TF-IDF dari `question_examples`, `keywords`, `answer`, dan `tags`.
3. Mencari entry paling relevan dengan kombinasi cosine similarity + fuzzy matching
   serta dukungan filter/prioritas berdasarkan `language` dan `intent`.
4. Menambah entry baru dari fitur Self-Learning (`/learn`) dan langsung me-rebuild indeks.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


@dataclass
class KnowledgeMatch:
    """Satu hasil pencarian dari knowledge_base.json beserta skor relevansinya."""

    entry: dict[str, Any]
    score: float
    content_score: float
    tfidf_score: float
    keyword_score: float
    language_matched: bool
    intent_matched: bool


GENERIC_QUERY_STOPWORDS = frozenset(
    {
        "cara", "buat", "membuat", "bagaimana", "apa", "itu", "yang", "dan", "atau",
        "di", "ke", "dari", "untuk", "dengan", "pada", "ini", "itu", "contoh",
        "jelaskan", "penjelasan", "pakai", "gunakan", "menggunakan", "lokal",
        "how", "to", "create", "make", "the", "a", "an", "in", "of", "with", "using",
        "dart", "flutter", "python", "javascript", "typescript", "go", "golang", "rust",
        "java", "cpp", "php", "kotlin", "swift", "elixir",
    }
)

_SHARD_ENTRY_PREFIXES = ("oss_", "official_")


def is_sharded_entry(entry: dict[str, Any]) -> bool:
    """Menentukan apakah entry masuk ke shard per-bahasa (`knowledge/<lang>.jsonl`) alih-alih `knowledge_base.json` inti."""
    tags = set(entry.get("tags") or [])
    eid = str(entry.get("id") or "")
    if "self_learned" in tags and "continuous_learned" not in tags:
        return False
    return ("continuous_learned" in tags) or eid.startswith(_SHARD_ENTRY_PREFIXES)


def canonical_entry_key(entry: dict[str, Any]) -> str:
    """Kunci kanonik stabil per repo/package agar update versi baru mengganti versi lama in-place (tanpa menumpuk)."""
    explicit = str(entry.get("package_key") or "").strip().lower()
    if explicit:
        return explicit

    eid = str(entry.get("id") or "").strip().lower()
    src = str(entry.get("source") or "")
    lang = str(entry.get("language") or "general").strip().lower()

    # 1. Official GitHub Releases: ambil owner/repo dari URL rilis
    m_rel = re.search(r"github\.com/([a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+)/releases", src, re.IGNORECASE)
    if m_rel:
        return f"official_rel:{lang}:{m_rel.group(1).lower()}"

    # 2. Official Registries (pub.dev, PyPI, npm, crates.io, Packagist, RubyGems)
    for reg_name, pat in (
        ("pubdev", r"pub\.dev/packages/([a-zA-Z0-9_.-]+)"),
        ("pypi", r"pypi\.org/project/([a-zA-Z0-9_.-]+)"),
        ("npm", r"npmjs\.com/package/(@?[a-zA-Z0-9_./-]+)"),
        ("crates", r"crates\.io/crates/([a-zA-Z0-9_.-]+)"),
        ("packagist", r"packagist\.org/packages/([a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+)"),
        ("rubygems", r"rubygems\.org/gems/([a-zA-Z0-9_.-]+)"),
    ):
        m_reg = re.search(pat, src, re.IGNORECASE)
        if m_reg:
            return f"official_{reg_name}:{m_reg.group(1).strip('/').lower()}"

    # 3. GitHub OSS repositories
    if eid.startswith("oss_gh_"):
        return f"oss_repo:{eid}"
    return ""


class KnowledgeBase:
    """Penyimpanan dan mesin pencari pengetahuan lokal berbasis manifest JSON + shard JSONL per bahasa."""

    def __init__(self, json_path: str | Path, max_sharded_per_language: int = 200) -> None:
        self.json_path = Path(json_path)
        self.shards_dir = self.json_path.parent / "knowledge"
        self.max_sharded_per_language = max(20, int(max_sharded_per_language))
        self._lock = threading.RLock()
        self.data: dict[str, Any] = {}
        self.entries: list[dict[str, Any]] = []
        self.vectorizer: TfidfVectorizer | None = None
        self.tfidf_matrix: Any = None
        self.load()

    def _load_shard_entries(self) -> list[dict[str, Any]]:
        """Memuat seluruh entri dari `knowledge/*.jsonl` secara terurut & aman."""
        if not self.shards_dir.exists() or not self.shards_dir.is_dir():
            return []
        loaded: list[dict[str, Any]] = []
        for shard_file in sorted(self.shards_dir.glob("*.jsonl")):
            try:
                for raw_line in shard_file.read_text(encoding="utf-8").splitlines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    obj = json.loads(line)
                    if isinstance(obj, dict) and obj.get("id"):
                        loaded.append(obj)
            except Exception:
                continue
        return loaded

    def load(self) -> None:
        """Memuat knowledge_base.json + seluruh shard `knowledge/*.jsonl` dan membangun matriks TF-IDF."""
        with self._lock:
            if not self.json_path.exists():
                raise FileNotFoundError(
                    f"File knowledge base tidak ditemukan: {self.json_path}"
                )
            with self.json_path.open("r", encoding="utf-8") as fh:
                self.data = json.load(fh)

            merged: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            for entry in list(self.data.get("entries", [])) + self._load_shard_entries():
                if not isinstance(entry, dict):
                    continue
                eid = str(entry.get("id") or "")
                if eid and eid in seen_ids:
                    continue
                if eid:
                    seen_ids.add(eid)
                merged.append(entry)

            self.entries = merged
            self._build_index()

    def get_shard_stats(self) -> dict[str, Any]:
        """Ringkasan distribusi entri inti vs shard per bahasa (`knowledge/*.jsonl`)."""
        with self._lock:
            core_cnt = 0
            shards_by_lang: dict[str, int] = {}
            for e in self.entries:
                if is_sharded_entry(e):
                    lg = re.sub(r"[^a-z0-9_]+", "_", str(e.get("language") or "general").lower()).strip("_") or "general"
                    shards_by_lang[lg] = shards_by_lang.get(lg, 0) + 1
                else:
                    core_cnt += 1
            return {
                "core_entries": core_cnt,
                "sharded_entries": sum(shards_by_lang.values()),
                "total_entries": len(self.entries),
                "shards_dir": str(self.shards_dir),
                "shards_by_language": dict(sorted(shards_by_lang.items())),
                "max_sharded_per_language": self.max_sharded_per_language,
            }

    def _entry_to_document(self, entry: dict[str, Any]) -> str:
        """Menggabungkan teks penting dari satu entry menjadi dokumen pencarian."""
        examples = " ".join(entry.get("question_examples", []))
        keywords = " ".join(entry.get("keywords", []))
        tags = " ".join(entry.get("tags", []))
        language = entry.get("language", "")
        intent = entry.get("intent", "").replace("_", " ")
        answer = entry.get("answer", "")
        # Beri pengulangan ringan pada question_examples dan keywords agar lebih dominan
        return f"{examples} {examples} {keywords} {keywords} {language} {intent} {tags} {answer}"

    def _build_index(self) -> None:
        """Membangun ulang matriks TF-IDF dari seluruh entry knowledge base."""
        if not self.entries:
            self.vectorizer = None
            self.tfidf_matrix = None
            return

        corpus = [self._entry_to_document(e) for e in self.entries]
        self.vectorizer = TfidfVectorizer(
            lowercase=True,
            ngram_range=(1, 2),
            sublinear_tf=True,
            token_pattern=r"(?u)\b[a-zA-Z0-9_+#.-]{2,}\b",
        )
        self.tfidf_matrix = self.vectorizer.fit_transform(corpus)

    def get_languages(self) -> dict[str, dict[str, Any]]:
        """Mengembalikan peta konfigurasi seluruh bahasa dari JSON."""
        with self._lock:
            return dict(self.data.get("languages", {}))

    def get_topics(self) -> dict[str, list[str]]:
        """Mengembalikan peta topik dan kata kuncinya."""
        with self._lock:
            return dict(self.data.get("topics", {}))

    def get_intent_seeds(self) -> dict[str, list[str]]:
        """Mengembalikan kalimat latih awal per intent."""
        with self._lock:
            return dict(self.data.get("intent_seeds", {}))

    def get_all_entries(self) -> list[dict[str, Any]]:
        """Mengembalikan salinan seluruh entry."""
        with self._lock:
            return list(self.entries)

    def _keyword_fuzzy_score(self, query_lower: str, entry: dict[str, Any]) -> float:
        """Menghitung skor kecocokan kata kunci substantif dan contoh pertanyaan."""
        all_tokens = re.findall(r"[a-z0-9_+#.-]{2,}", query_lower)
        content_tokens = [t for t in all_tokens if t not in GENERIC_QUERY_STOPWORDS]
        query_tokens = set(content_tokens or all_tokens)
        entry_lang = str(entry.get("language", "")).lower()

        # Abaikan nama bahasa & stopword agar kecocokan murni berdasarkan topik teknis
        keywords = [
            str(k).lower()
            for k in entry.get("keywords", [])
            if str(k).lower() not in GENERIC_QUERY_STOPWORDS and str(k).lower() != entry_lang
        ]
        examples = [str(q).lower() for q in entry.get("question_examples", [])]

        kw_hits = 0.0
        for kw in keywords:
            if kw in query_lower:
                kw_hits += 1.0
            elif query_tokens:
                best_tok = max(fuzz.ratio(kw, tok) for tok in query_tokens)
                if best_tok >= 86:
                    kw_hits += 0.7

        kw_ratio = min(1.0, kw_hits / max(1, min(len(keywords), 3)))

        clean_query = " ".join(content_tokens) if content_tokens else query_lower
        best_example_ratio = 0.0
        if examples and clean_query:
            clean_examples = [
                " ".join(
                    t for t in re.findall(r"[a-z0-9_+#.-]{2,}", ex) if t not in GENERIC_QUERY_STOPWORDS
                )
                for ex in examples
            ]
            clean_examples = [ce for ce in clean_examples if ce]
            if clean_examples:
                best_example_ratio = (
                    max(fuzz.token_set_ratio(clean_query, ce) for ce in clean_examples) / 100.0
                )

        # Jika tidak ada satu pun kata kunci substantif yang cocok, batasi skor fuzzy
        if kw_hits == 0:
            best_example_ratio *= 0.45

        return 0.52 * kw_ratio + 0.48 * best_example_ratio

    def search(
        self,
        query: str,
        language: str | None = None,
        intent: str | None = None,
        top_k: int = 3,
    ) -> list[KnowledgeMatch]:
        """Mencari entry paling relevan berdasarkan TF-IDF cosine similarity + fuzzy + filter."""
        with self._lock:
            if not self.entries or self.vectorizer is None or self.tfidf_matrix is None:
                return []

            query_clean = (query or "").strip()
            if not query_clean:
                return []

            query_lower = query_clean.lower()
            query_vec = self.vectorizer.transform([query_clean])
            cos_scores = cosine_similarity(query_vec, self.tfidf_matrix).flatten()

            norm_lang = language.lower().strip() if language and language != "unknown" else None
            norm_intent = intent.lower().strip() if intent else None

            # Skala ribuan entri: pre-filter top kandidat via sparse TF-IDF (< 2 ms) sebelum fuzzy loop
            if len(self.entries) > 120:
                top_tfidf_idx = sorted(
                    range(len(self.entries)),
                    key=lambda i: float(cos_scores[i]),
                    reverse=True,
                )[:90]
                cand_indices = list(top_tfidf_idx)
                if norm_lang:
                    seen_c = set(cand_indices)
                    for i, e in enumerate(self.entries):
                        if i not in seen_c and str(e.get("language", "")).lower() == norm_lang:
                            cand_indices.append(i)
                            seen_c.add(i)
                            if len(cand_indices) >= 140:
                                break
            else:
                cand_indices = list(range(len(self.entries)))

            matches: list[KnowledgeMatch] = []
            for idx in cand_indices:
                entry = self.entries[idx]
                entry_lang = str(entry.get("language", "")).lower()
                entry_intent = str(entry.get("intent", "")).lower()

                tfidf_sc = float(cos_scores[idx])
                kw_sc = self._keyword_fuzzy_score(query_lower, entry)
                base_score = 0.58 * tfidf_sc + 0.42 * kw_sc

                lang_matched = bool(norm_lang and entry_lang == norm_lang)
                intent_matched = bool(norm_intent and entry_intent == norm_intent)

                # Bonus bahasa/intent hanya diberikan jika ada kecocokan konten nyata (base_score >= 0.22)
                # agar pertanyaan tak dikenal tetap masuk mode klarifikasi / Self-Learning.
                final_score = base_score
                if norm_lang:
                    if lang_matched:
                        if base_score >= 0.22:
                            final_score += min(0.18, 0.35 * base_score)
                    else:
                        final_score *= 0.38

                if norm_intent and intent_matched and base_score >= 0.22:
                    final_score += min(0.10, 0.20 * base_score)

                matches.append(
                    KnowledgeMatch(
                        entry=entry,
                        score=round(min(1.0, final_score), 4),
                        content_score=round(base_score, 4),
                        tfidf_score=round(tfidf_sc, 4),
                        keyword_score=round(kw_sc, 4),
                        language_matched=lang_matched,
                        intent_matched=intent_matched,
                    )
                )

            matches.sort(key=lambda m: m.score, reverse=True)
            return matches[:top_k]

    def add_entry(
        self,
        question: str,
        answer: str,
        language: str,
        intent: str = "general_qa",
        keywords: list[str] | None = None,
        code_snippet: str = "",
        code_template: str = "",
        tags: list[str] | None = None,
        question_examples: list[str] | None = None,
        min_sdk_version: str = "",
        max_sdk_version: str = "",
        verified: bool = True,
        source: str = "Self-Learned Knowledge Base",
    ) -> dict[str, Any]:
        """Menambahkan entry hasil Self-Learning terverifikasi ke knowledge_base.json secara permanen."""
        with self._lock:
            norm_lang = (language or "general").strip().lower()
            norm_intent = (intent or "general_qa").strip().lower()

            examples = list(question_examples or [])
            if question and question.strip() and question.strip() not in examples:
                examples.insert(0, question.strip())

            # Ekstrak kata kunci otomatis dari pertanyaan bila user tidak mengisinya
            auto_keywords = list(keywords or [])
            if not auto_keywords:
                stopwords = {
                    "cara", "buat", "bagaimana", "apa", "yang", "dan", "atau",
                    "di", "ke", "dari", "untuk", "dengan", "pada", "ini", "itu",
                    "how", "to", "create", "make", "the", "a", "an", "in", "of",
                }
                tokens = re.findall(r"[a-zA-Z0-9_+#.-]{2,}", question.lower())
                auto_keywords = list(
                    dict.fromkeys([t for t in tokens if t not in stopwords])
                )[:10]
            if norm_lang not in auto_keywords and norm_lang != "general":
                auto_keywords.append(norm_lang)

            slug = re.sub(r"[^a-z0-9]+", "_", question.lower()).strip("_")[:32] or "entry"
            entry_id = f"learned_{norm_lang}_{slug}_{int(time.time())}"

            new_entry: dict[str, Any] = {
                "id": entry_id,
                "language": norm_lang,
                "intent": norm_intent,
                "keywords": auto_keywords,
                "question_examples": examples,
                "answer": answer.strip(),
                "code_template": code_template.strip(),
                "code_snippet": code_snippet,
                "tags": list(tags or ["self_learned"]),
                "min_sdk_version": min_sdk_version,
                "max_sdk_version": max_sdk_version,
                "verified": bool(verified),
                "stale": False,
                "source": source,
            }

            self.entries.append(new_entry)
            self._save_atomic()
            self._build_index()
            return new_entry

    def upsert_entries(
        self,
        new_entries: list[dict[str, Any]],
        max_per_language: int | None = None,
    ) -> dict[str, Any]:
        """Menyisipkan atau memperbarui entri secara kanonik (update versi in-place) + batas retensi per bahasa."""
        with self._lock:
            cap = int(max_per_language or self.max_sharded_per_language)
            id_to_idx: dict[str, int] = {
                str(e.get("id") or ""): i for i, e in enumerate(self.entries) if e.get("id")
            }
            canon_to_idx: dict[str, int] = {}
            for i, e in enumerate(self.entries):
                ck = canonical_entry_key(e)
                if ck:
                    canon_to_idx[ck] = i

            added_ids: list[str] = []
            replaced_ids: list[str] = []

            for raw in new_entries:
                if not isinstance(raw, dict):
                    continue
                item = dict(raw)
                eid = str(item.get("id") or "").strip()
                if not eid:
                    continue
                ck = canonical_entry_key(item)
                if ck:
                    item["package_key"] = ck

                if eid in id_to_idx:
                    idx = id_to_idx[eid]
                    cur_tags = set(self.entries[idx].get("tags") or [])
                    if "self_learned" in cur_tags and "continuous_learned" not in cur_tags:
                        continue
                    self.entries[idx] = item
                    replaced_ids.append(eid)
                elif ck and ck in canon_to_idx:
                    idx = canon_to_idx[ck]
                    old_id = str(self.entries[idx].get("id") or "")
                    self.entries[idx] = item
                    if old_id in id_to_idx:
                        del id_to_idx[old_id]
                    id_to_idx[eid] = idx
                    replaced_ids.append(eid)
                else:
                    self.entries.append(item)
                    new_idx = len(self.entries) - 1
                    id_to_idx[eid] = new_idx
                    if ck:
                        canon_to_idx[ck] = new_idx
                    added_ids.append(eid)

            # Terapkan batas retensi per bahasa KHUSUS pada entri sharded (entri inti & self_learned user 100% aman!)
            evicted_ids: list[str] = []
            sharded_indices_by_lang: dict[str, list[int]] = {}
            for idx, e in enumerate(self.entries):
                if is_sharded_entry(e):
                    lg = re.sub(r"[^a-z0-9_]+", "_", str(e.get("language") or "general").lower()).strip("_") or "general"
                    sharded_indices_by_lang.setdefault(lg, []).append(idx)

            to_drop: set[int] = set()
            for _lg, idxs in sharded_indices_by_lang.items():
                if len(idxs) > cap:
                    overflow = len(idxs) - cap
                    # Evict entri sharded paling awal (FIFO) yang bukan official release/registry terbaru
                    non_official = [
                        i for i in idxs
                        if not (set(self.entries[i].get("tags") or []) & {"official_release", "official_registry"})
                    ]
                    drop_pool = non_official + [i for i in idxs if i not in set(non_official)]
                    for drop_i in drop_pool[:overflow]:
                        to_drop.add(drop_i)
                        evicted_ids.append(str(self.entries[drop_i].get("id") or ""))

            if to_drop:
                self.entries = [e for i, e in enumerate(self.entries) if i not in to_drop]

            self._save_atomic()
            self._build_index()
            return {
                "added_ids": added_ids,
                "replaced_ids": replaced_ids,
                "evicted_ids": evicted_ids,
                "total_entries": len(self.entries),
                "shard_stats": self.get_shard_stats(),
            }

    def _save_atomic(self) -> None:
        """Menyimpan manifest + entri inti ke `knowledge_base.json` dan entri hasil belajar ke `knowledge/<lang>.jsonl`."""
        core_entries: list[dict[str, Any]] = []
        sharded_by_lang: dict[str, list[dict[str, Any]]] = {}

        for entry in self.entries:
            if is_sharded_entry(entry):
                lg = re.sub(r"[^a-z0-9_]+", "_", str(entry.get("language") or "general").lower()).strip("_") or "general"
                sharded_by_lang.setdefault(lg, []).append(entry)
            else:
                core_entries.append(entry)

        # 1. Simpan manifest + konfigurasi bahasa + entri inti/self_learned ke knowledge_base.json (ringkas!)
        self.data["entries"] = core_entries
        self.data["storage_format"] = "manifest_plus_jsonl_shards_v1"
        self.data["shards_dir"] = "knowledge"
        tmp_path = self.json_path.with_suffix(".json.tmp")
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        tmp_path.replace(self.json_path)

        # 2. Simpan tiap bahasa ke `knowledge/<lang>.jsonl` (1 entri per baris JSON, hanya tulis bila berubah!)
        if sharded_by_lang or self.shards_dir.exists():
            self.shards_dir.mkdir(parents=True, exist_ok=True)
            active_files: set[str] = set()
            for lg, items in sorted(sharded_by_lang.items()):
                fname = f"{lg}.jsonl"
                active_files.add(fname)
                shard_path = self.shards_dir / fname
                sorted_items = sorted(items, key=lambda x: str(x.get("id") or ""))
                rendered = (
                    "\n".join(json.dumps(it, ensure_ascii=False, separators=(",", ":")) for it in sorted_items)
                    + "\n"
                )
                if shard_path.exists():
                    try:
                        if shard_path.read_text(encoding="utf-8") == rendered:
                            continue
                    except OSError:
                        pass
                tmp_shard = shard_path.with_suffix(".jsonl.tmp")
                tmp_shard.write_text(rendered, encoding="utf-8")
                tmp_shard.replace(shard_path)

            # Hapus file shard kosong yang tidak lagi memiliki entri
            for old_shard in self.shards_dir.glob("*.jsonl"):
                if old_shard.name not in active_files:
                    try:
                        old_shard.unlink()
                    except OSError:
                        pass

    def mark_stale_for_sdk_version(self, language: str, new_version: str) -> list[str]:
        """Menandai entry KB sebagai `stale=True` bila `max_sdk_version < new_version`."""
        with self._lock:
            norm_lang = (language or "").strip().lower()
            new_nums = tuple(int(x) for x in re.findall(r"\d+", new_version or "")[:3])
            if not norm_lang or not new_nums:
                return []
            marked: list[str] = []
            changed = False
            for entry in self.entries:
                if str(entry.get("language", "")).lower() != norm_lang:
                    continue
                max_v = str(entry.get("max_sdk_version") or "").strip()
                if not max_v:
                    continue
                max_nums = tuple(int(x) for x in re.findall(r"\d+", max_v)[:3])
                if max_nums and new_nums > max_nums:
                    if not entry.get("stale"):
                        entry["stale"] = True
                        entry["stale_reason"] = f"SDK {norm_lang} naik ke {new_version} (> max_sdk_version {max_v})."
                        changed = True
                    marked.append(str(entry.get("id") or ""))
            if changed:
                self.data["entries"] = self.entries
                self._save_atomic()
                self._build_index()
            return marked
