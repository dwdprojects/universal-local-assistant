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


class KnowledgeBase:
    """Penyimpanan dan mesin pencari pengetahuan lokal berbasis JSON + TF-IDF."""

    def __init__(self, json_path: str | Path) -> None:
        self.json_path = Path(json_path)
        self._lock = threading.RLock()
        self.data: dict[str, Any] = {}
        self.entries: list[dict[str, Any]] = []
        self.vectorizer: TfidfVectorizer | None = None
        self.tfidf_matrix: Any = None
        self.load()

    def load(self) -> None:
        """Memuat knowledge_base.json dari disk dan membangun matriks TF-IDF."""
        with self._lock:
            if not self.json_path.exists():
                raise FileNotFoundError(
                    f"File knowledge base tidak ditemukan: {self.json_path}"
                )
            with self.json_path.open("r", encoding="utf-8") as fh:
                self.data = json.load(fh)
            self.entries = list(self.data.get("entries", []))
            self._build_index()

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

            matches: list[KnowledgeMatch] = []
            for idx, entry in enumerate(self.entries):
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
            self.data["entries"] = self.entries
            self._save_atomic()
            self._build_index()
            return new_entry

    def _save_atomic(self) -> None:
        tmp_path = self.json_path.with_suffix(".json.tmp")
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2, ensure_ascii=False)
        tmp_path.replace(self.json_path)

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
