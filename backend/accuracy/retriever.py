"""Hybrid Retrieval + Rerank (Exact SDK Symbol + BM25 + TF-IDF Cosine + Fuzzy RRF).

Menggabungkan empat sinyal lokal 100% from-scratch (tanpa model pre-trained):
1. Exact symbol match pada tabel `symbols` SQLite hasil Local Knowledge Sync.
2. Okapi BM25 murni (k1=1.5, b=0.75) atas Knowledge Base & dokumen lokal terindeks.
3. TF-IDF cosine similarity (`scikit-learn`).
4. Fuzzy token similarity (`rapidfuzz`).

Kemudian melakukan Reciprocal Rank Fusion (RRF) + rerank berbasis:
- Otoritas sumber: SDK resmi (1.25x) > Docs package (1.12x) > KB terverifikasi (1.08x) > Entry user (1.00x).
- Kesesuaian versi SDK aktif (menurunkan skor & menandai `version_stale=True` bila usang).
- Kesesuaian bahasa & intent (hanya jika ada kecocokan konten nyata).
"""

from __future__ import annotations

import math
import re
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from accuracy.query_expansion import expand_query_acronyms
from db_manager import IndexDatabase
from knowledge_base import GENERIC_QUERY_STOPWORDS, KnowledgeBase
from native_bridge import create_rust_bm25


_LANG_AND_FILLER_TOKENS: set[str] = {
    "dart", "flutter", "python", "py", "javascript", "js", "nodejs", "node",
    "typescript", "ts", "go", "golang", "rust", "rs", "kotlin", "kt", "java",
    "swift", "html", "css", "php", "ruby", "cpp", "csharp",
    "cara", "memakai", "pakai", "gunakan", "menggunakan", "membuat", "buat",
    "buatkan", "bikin", "contoh", "sintaks", "kode", "code", "fungsi", "function",
    "class", "kelas", "bernama", "named", "nama",
    "modul", "module", "paket", "package", "library", "crate", "versi", "version",
    "pada", "untuk", "dengan", "dari", "dalam", "yang", "apa", "itu", "adalah",
    "bagaimana", "jelaskan", "jelasin", "tentang", "seputar", "mengenai", "soal",
    "bahasa", "pemrograman", "tulis", "tolong", "coba", "fiktif",
}

_USER_VAR_CONTEXT_RE = re.compile(
    r"\b(?:bernama|named|class|kelas|widget|fungsi|function|file|dari|from|ke)\s+([a-zA-Z0-9_.-]{3,})",
    re.IGNORECASE,
)


def _tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-zA-Z0-9_+#.-]{2,}", (text or "").lower())]


def _content_tokens(text: str) -> list[str]:
    toks = _tokenize(text)
    filtered = [t for t in toks if t not in GENERIC_QUERY_STOPWORDS]
    return filtered or toks


def _topic_tokens(text: str) -> list[str]:
    toks = _tokenize(text)
    return [t for t in toks if t not in GENERIC_QUERY_STOPWORDS and t not in _LANG_AND_FILLER_TOKENS]


def _parse_ver_tuple(ver: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", ver or "")
    return tuple(int(n) for n in nums[:3]) if nums else ()


def is_version_compatible(active_ver: str, min_ver: str = "", max_ver: str = "") -> tuple[bool, str]:
    """Mengecek apakah active_ver memenuhi rentang [min_ver, max_ver]."""
    av = _parse_ver_tuple(active_ver)
    if not av:
        return True, ""
    if min_ver:
        mv = _parse_ver_tuple(min_ver)
        if mv and av < mv:
            return False, f"Membutuhkan SDK >= {min_ver} (terpasang {active_ver})."
    if max_ver:
        xv = _parse_ver_tuple(max_ver)
        if xv and av > xv:
            return False, f"Entri usang: berlaku hingga SDK <= {max_ver} (terpasang {active_ver})."
    return True, ""


@dataclass
class RetrievedEvidence:
    """Satu kandidat bukti hasil Hybrid Retrieval + Rerank."""

    evidence_id: str
    source_type: str  # 'sdk_symbol' | 'package_doc' | 'verified_kb' | 'user_kb'
    source_label: str
    authority_weight: float
    language: str
    intent: str
    score: float
    content_score: float
    answer: str
    code_template: str = ""
    code_snippet: str = ""
    sdk_version: str = ""
    min_sdk_version: str = ""
    max_sdk_version: str = ""
    deprecated: bool = False
    deprecated_replacement: str = ""
    verified: bool = True
    version_stale: bool = False
    stale_reason: str = ""
    signals: dict[str, float] = field(default_factory=dict)
    entry: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "source_type": self.source_type,
            "source_label": self.source_label,
            "authority_weight": self.authority_weight,
            "language": self.language,
            "intent": self.intent,
            "score": round(self.score, 4),
            "content_score": round(self.content_score, 4),
            "sdk_version": self.sdk_version,
            "deprecated": self.deprecated,
            "verified": self.verified,
            "version_stale": self.version_stale,
            "stale_reason": self.stale_reason,
            "signals": {k: round(v, 4) for k, v in self.signals.items()},
        }


class _BM25Index:
    """Indeks Okapi BM25 berbasis Inverted Posting List (akselerasi native Rust PyO3 + fallback Python)."""

    def __init__(self, k1: float = 1.5, b: float = 0.75, *, force_python: bool = False) -> None:
        self.k1 = k1
        self.b = b
        self._rust = None if force_python else create_rust_bm25(k1, b)
        self.doc_freqs: Counter[str] = Counter()
        self._py_postings: dict[str, list[tuple[int, int]]] = {}
        self.doc_lens: list[int] = []
        self.avg_dl: float = 1.0
        self.n_docs: int = 0

    @property
    def using_rust(self) -> bool:
        return self._rust is not None

    @property
    def postings(self) -> dict[str, list[tuple[int, int]]]:
        if self._rust is not None:
            return dict(self._rust.postings_map())
        return self._py_postings

    @postings.setter
    def postings(self, value: dict[str, list[tuple[int, int]]]) -> None:
        self._py_postings = value

    def fit(self, corpus: list[str]) -> None:
        if self._rust is not None:
            self._rust.fit(corpus)
            self.n_docs = int(self._rust.n_docs)
            self.avg_dl = float(self._rust.avg_dl)
            return

        self.doc_freqs.clear()
        postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        doc_lens: list[int] = []
        for idx, doc in enumerate(corpus):
            toks = _tokenize(doc)
            tf = Counter(toks)
            doc_lens.append(len(toks))
            for term, freq in tf.items():
                self.doc_freqs[term] += 1
                postings[term].append((idx, freq))
        self._py_postings = dict(postings)
        self.doc_lens = doc_lens
        self.n_docs = len(corpus)
        self.avg_dl = (sum(self.doc_lens) / self.n_docs) if self.n_docs else 1.0

    def score_sparse(self, query: str) -> dict[int, float]:
        """Menghitung skor BM25 hanya pada dokumen yang muncul di posting list query."""
        if self.n_docs == 0:
            return {}
        q_toks = _topic_tokens(query)
        if not q_toks:
            return {}
        if self._rust is not None:
            return dict(self._rust.score_sparse_tokens(q_toks))

        scores: dict[int, float] = {}
        avg_dl = max(1.0, self.avg_dl)
        k1 = self.k1
        b = self.b
        for term in q_toks:
            posting = self._py_postings.get(term)
            if not posting:
                continue
            df = len(posting)
            idf = math.log(1.0 + (self.n_docs - df + 0.5) / (df + 0.5))
            for idx, f in posting:
                dl = self.doc_lens[idx]
                denom = f + k1 * (1.0 - b + b * (dl / avg_dl))
                scores[idx] = scores.get(idx, 0.0) + idf * ((f * (k1 + 1.0)) / max(1e-9, denom))
        if not scores:
            return {}
        # Normalisasi absolut berbasis panjang topik query (bukan s / max_s agar 1 kata lemah tidak jadi 1.0!)
        ceiling = max(3.6, min(len(q_toks), 4) * 2.15)
        return {idx: min(1.0, s / ceiling) for idx, s in scores.items()}

    def score_all(self, query: str) -> list[float]:
        if self.n_docs == 0:
            return []
        if self._rust is not None:
            q_toks = _topic_tokens(query)
            if not q_toks:
                return [0.0] * self.n_docs
            return list(self._rust.score_all_tokens(q_toks))

        sparse = self.score_sparse(query)
        if not sparse:
            return [0.0] * self.n_docs
        out = [0.0] * self.n_docs
        for idx, val in sparse.items():
            out[idx] = val
        return out


AUTHORITY_WEIGHTS: dict[str, float] = {
    "sdk_symbol": 1.25,
    "sdk_doc": 1.15,
    "package_doc": 1.10,
    "verified_kb": 1.06,
    "user_kb": 1.00,
}


class HybridRetriever:
    """Mesin Hybrid Retrieval (Exact Symbol + Inverted BM25 + TF-IDF + 2-Stage Fuzzy/RRF Rerank)."""

    def __init__(
        self,
        kb: KnowledgeBase,
        db: IndexDatabase,
        max_indexed_docs: int = 5000,
        candidate_pool_size: int = 120,
    ) -> None:
        self.kb = kb
        self.db = db
        self.max_indexed_docs = max(100, int(max_indexed_docs))
        self.candidate_pool_size = max(40, int(candidate_pool_size))
        self._lock = threading.RLock()
        self._corpus_items: list[dict[str, Any]] = []
        self._bm25 = _BM25Index()
        self._vectorizer: TfidfVectorizer | None = None
        self._tfidf_matrix: Any = None
        self.rebuild()

    def rebuild(self) -> int:
        """Membangun ulang indeks BM25 & TF-IDF secara atomic dan thread-safe."""
        items: list[dict[str, Any]] = []

        # 1. Knowledge Base entries
        for entry in self.kb.get_all_entries():
            is_user = "self_learned" in (entry.get("tags") or []) and not entry.get("verified", False)
            src_type = "user_kb" if is_user else "verified_kb"
            examples = " ".join(str(x) for x in entry.get("question_examples", []))
            keywords = " ".join(str(x) for x in entry.get("keywords", []))
            tags = " ".join(str(x) for x in entry.get("tags", []))
            doc_text = f"{examples} {examples} {keywords} {keywords} {entry.get('language', '')} {entry.get('intent', '')} {tags} {entry.get('answer', '')}"
            items.append(
                {
                    "id": str(entry.get("id") or f"kb_{len(items)}"),
                    "source_type": src_type,
                    "source_label": str(entry.get("source") or "Knowledge Base Lokal"),
                    "language": str(entry.get("language") or "general").lower(),
                    "intent": str(entry.get("intent") or "general_qa").lower(),
                    "answer": str(entry.get("answer") or ""),
                    "code_template": str(entry.get("code_template") or ""),
                    "code_snippet": str(entry.get("code_snippet") or ""),
                    "sdk_version": str(entry.get("min_sdk_version") or ""),
                    "min_sdk_version": str(entry.get("min_sdk_version") or ""),
                    "max_sdk_version": str(entry.get("max_sdk_version") or ""),
                    "verified": bool(entry.get("verified", not is_user)),
                    "stale": bool(entry.get("stale", False)),
                    "keywords": [str(k).lower() for k in entry.get("keywords", [])],
                    "examples": [str(q).lower() for q in entry.get("question_examples", [])],
                    "doc_text": doc_text,
                    "entry": entry,
                }
            )

        # 2. Dokumen lokal SDK / package terindeks di SQLite (tanpa batas 400 baris statis)
        try:
            with self.db.connect() as conn:
                rows = conn.execute(
                    "SELECT id, title, language, source_name, sdk_version, doc_type, content "
                    "FROM documents ORDER BY updated_at DESC LIMIT ?",
                    (self.max_indexed_docs,),
                ).fetchall()
            for r in rows:
                src_name = str(r["source_name"] or "Local Docs")
                src_type = "sdk_doc" if "sdk" in src_name.lower() or r["doc_type"] == "sdk" else "package_doc"
                snippet_txt = str(r["content"] or "")[:700].strip()
                items.append(
                    {
                        "id": f"doc_{r['id']}",
                        "source_type": src_type,
                        "source_label": f"Docs Lokal: {r['title']} ({src_name})",
                        "language": str(r["language"] or "general").lower(),
                        "intent": "general_qa",
                        "answer": snippet_txt,
                        "code_template": "",
                        "code_snippet": "",
                        "sdk_version": str(r["sdk_version"] or ""),
                        "min_sdk_version": "",
                        "max_sdk_version": "",
                        "verified": True,
                        "stale": False,
                        "keywords": _content_tokens(str(r["title"] or ""))[:8],
                        "examples": [str(r["title"] or "").lower()],
                        "doc_text": f"{r['title']} {r['title']} {src_name} {snippet_txt}",
                        "entry": {},
                    }
                )
        except Exception:
            pass

        corpus = [it["doc_text"] for it in items]
        new_bm25 = _BM25Index()
        new_bm25.fit(corpus)
        if corpus:
            new_vec = TfidfVectorizer(
                lowercase=True,
                ngram_range=(1, 2),
                sublinear_tf=True,
                token_pattern=r"(?u)\b[a-zA-Z0-9_+#.-]{2,}\b",
            )
            new_matrix = new_vec.fit_transform(corpus)
        else:
            new_vec = None
            new_matrix = None

        # Atomic swap di bawah RLock agar request retrieve() paralel tidak pernah membaca indeks separuh jadi
        with self._lock:
            self._corpus_items = items
            self._bm25 = new_bm25
            self._vectorizer = new_vec
            self._tfidf_matrix = new_matrix
        return len(items)

    def _query_exact_symbols(self, query: str, language: str | None) -> list[RetrievedEvidence]:
        """Exact & case-insensitive symbol lookup pada indeks SDK SQLite."""
        tokens = [t for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", query or "") if t.lower() not in GENERIC_QUERY_STOPWORDS]
        if not tokens:
            return []
        found: list[RetrievedEvidence] = []
        norm_lang = (language or "").lower().strip()
        try:
            with self.db.connect() as conn:
                for tok in list(dict.fromkeys(tokens))[:5]:
                    if norm_lang and norm_lang != "unknown":
                        rows = conn.execute(
                            """
                            SELECT symbol_name, kind, language, sdk_version, source_name,
                                   file_path, line_number, doc_comment, signature,
                                   deprecated, deprecated_replacement
                            FROM symbols
                            WHERE lower(symbol_name) = lower(?) AND lower(language) = ?
                            LIMIT 3
                            """,
                            (tok, norm_lang),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            """
                            SELECT symbol_name, kind, language, sdk_version, source_name,
                                   file_path, line_number, doc_comment, signature,
                                   deprecated, deprecated_replacement
                            FROM symbols
                            WHERE lower(symbol_name) = lower(?)
                            LIMIT 3
                            """,
                            (tok,),
                        ).fetchall()
                    for r in rows:
                        dep_note = (
                            f" [DEPRECATED: {r['deprecated_replacement']}]"
                            if r["deprecated"]
                            else ""
                        )
                        sig = r["signature"] or f"{r['kind']} {r['symbol_name']}"
                        doc_c = (r["doc_comment"] or "").strip()
                        sdk_ver_lbl = f" {r['sdk_version']}" if r["sdk_version"] else ""
                        ans = f"Simbol SDK **`{r['symbol_name']}`** (`{r['kind']}`): `{sig}`.{dep_note}"
                        if doc_c:
                            ans += f"\n{doc_c[:360]}"
                        found.append(
                            RetrievedEvidence(
                                evidence_id=f"sym:{r['language']}:{r['symbol_name']}:{r['line_number']}",
                                source_type="sdk_symbol",
                                source_label=f"{r['source_name']}{sdk_ver_lbl} - {r['file_path']} (baris {r['line_number']})",
                                authority_weight=AUTHORITY_WEIGHTS["sdk_symbol"],
                                language=str(r["language"]).lower(),
                                intent="general_qa",
                                score=0.92 if not r["deprecated"] else 0.78,
                                content_score=0.90,
                                answer=ans,
                                code_snippet=sig,
                                sdk_version=str(r["sdk_version"] or ""),
                                deprecated=bool(r["deprecated"]),
                                deprecated_replacement=str(r["deprecated_replacement"] or ""),
                                verified=True,
                                signals={"exact_symbol": 1.0, "bm25": 0.0, "tfidf": 0.0, "fuzzy": 1.0},
                            )
                        )
        except Exception:
            return []
        return found

    def _fuzzy_score(self, query_lower: str, q_tokens: list[str], item: dict[str, Any]) -> float:
        kws = [k for k in item["keywords"] if k not in GENERIC_QUERY_STOPWORDS and k not in _LANG_AND_FILLER_TOKENS and k != item["language"]]
        kw_hits = 0.0
        for kw in kws:
            if kw in query_lower:
                kw_hits += 1.0
            elif q_tokens:
                best = max(fuzz.ratio(kw, t) for t in q_tokens)
                if best >= 86:
                    kw_hits += 0.7
        kw_ratio = min(1.0, kw_hits / max(1, min(len(kws), 4)))

        clean_q = " ".join(q_tokens) if q_tokens else query_lower
        ex_ratio = 0.0
        if item["examples"] and clean_q:
            ex_clean = [" ".join(_topic_tokens(ex)) for ex in item["examples"]]
            ex_clean = [e for e in ex_clean if e]
            if ex_clean:
                ex_ratio = max(fuzz.token_set_ratio(clean_q, e) for e in ex_clean) / 100.0
        if kw_hits == 0:
            ex_ratio *= 0.35
        return 0.60 * kw_ratio + 0.40 * ex_ratio

    def retrieve(
        self,
        query: str,
        language: str | None = None,
        intent: str | None = None,
        active_sdk_versions: dict[str, str] | None = None,
        top_k: int = 5,
        language_source: str = "",
    ) -> list[RetrievedEvidence]:
        """Menjalankan Hybrid Retrieval (Exact Symbol + BM25 + TF-IDF + Fuzzy) lalu RRF + Rerank."""
        q_clean = (query or "").strip()
        if not q_clean:
            return []
        q_expanded, acronym_pairs = expand_query_acronyms(q_clean)
        q_low = q_expanded.lower()
        q_orig_low = q_clean.lower()
        q_toks = _content_tokens(q_low)
        norm_lang = language.lower().strip() if language and language != "unknown" else None
        norm_intent = intent.lower().strip() if intent else None
        sdk_map = {k.lower(): v for k, v in (active_sdk_versions or {}).items()}

        results: list[RetrievedEvidence] = []

        # 1. Exact SDK Symbol matches
        results.extend(self._query_exact_symbols(q_clean, norm_lang))

        # 2. Stage-1 Fast Candidate Recall (Inverted BM25 + Sparse TF-IDF) -> Stage-2 Fuzzy + RRF Rerank
        with self._lock:
            corpus_items = self._corpus_items
            bm25 = self._bm25
            vectorizer = self._vectorizer
            tfidf_matrix = self._tfidf_matrix

        if corpus_items and vectorizer is not None and tfidf_matrix is not None:
            topic_toks = _topic_tokens(q_low)
            orig_topic_toks = _topic_tokens(q_orig_low)
            topic_query = " ".join(topic_toks) if topic_toks else q_expanded
            bm25_sparse = bm25.score_sparse(q_expanded)
            tfidf_scores = cosine_similarity(vectorizer.transform([topic_query]), tfidf_matrix).flatten()

            n = len(corpus_items)
            if n <= self.candidate_pool_size:
                candidate_indices = list(range(n))
            else:
                half_pool = max(30, self.candidate_pool_size // 2)
                top_bm25 = sorted(bm25_sparse.keys(), key=lambda i: bm25_sparse[i], reverse=True)[:half_pool]
                # Ambil kandidat TF-IDF > 0 teratas menggunakan argpartition / sort ringan
                nonzero_tfidf = [int(i) for i in range(n) if float(tfidf_scores[i]) > 0.0]
                top_tfidf = sorted(nonzero_tfidf, key=lambda i: float(tfidf_scores[i]), reverse=True)[:half_pool]
                cand_set = dict.fromkeys(top_bm25 + top_tfidf)

                # Safety-net untuk query typo berat (bila exact BM25/TF-IDF sangat sedikit):
                # tambahkan kandidat yang cocok bahasanya hingga batas pool agar fuzzy tetap menangkap typo.
                if len(cand_set) < 20:
                    max_fallback = max(self.candidate_pool_size, 200)
                    for idx, it in enumerate(corpus_items):
                        if len(cand_set) >= max_fallback:
                            break
                        if not norm_lang or it["language"] in (norm_lang, "general"):
                            cand_set[idx] = None
                    if len(cand_set) < max_fallback:
                        for idx in range(min(n, max_fallback)):
                            cand_set[idx] = None
                candidate_indices = list(cand_set.keys())

            fuzzy_map: dict[int, float] = {
                idx: self._fuzzy_score(q_low, topic_toks or q_toks, corpus_items[idx])
                for idx in candidate_indices
            }

            # Hitung rank per metode pada kandidat Stage-2 untuk Reciprocal Rank Fusion (RRF, k=60)
            bm25_ranks = {
                idx: rank
                for rank, idx in enumerate(
                    sorted(candidate_indices, key=lambda i: bm25_sparse.get(i, 0.0), reverse=True),
                    start=1,
                )
            }
            tfidf_ranks = {
                idx: rank
                for rank, idx in enumerate(
                    sorted(candidate_indices, key=lambda i: float(tfidf_scores[i]), reverse=True),
                    start=1,
                )
            }
            fuzzy_ranks = {
                idx: rank
                for rank, idx in enumerate(
                    sorted(candidate_indices, key=lambda i: fuzzy_map[i], reverse=True),
                    start=1,
                )
            }

            user_var_toks = {m.group(1).lower() for m in _USER_VAR_CONTEXT_RE.finditer(q_clean)} if topic_toks else set()
            base_eval_source = orig_topic_toks or topic_toks
            eval_topics = ([tok for tok in base_eval_source if tok not in user_var_toks] or base_eval_source) if base_eval_source else []
            acronym_exp_map = {acr: _topic_tokens(exp) for acr, exp in acronym_pairs}

            for idx in candidate_indices:
                it = corpus_items[idx]
                b_sc = float(bm25_sparse.get(idx, 0.0))
                t_sc = float(tfidf_scores[idx])
                f_sc = float(fuzzy_map[idx])
                # Normalisasi RRF ke [0, 1] relatif terhadap rank #1 di ketiga sinyal
                rrf_raw = (1.0 / (60 + bm25_ranks[idx])) + (1.0 / (60 + tfidf_ranks[idx])) + (1.0 / (60 + fuzzy_ranks[idx]))
                rrf_norm = rrf_raw / (3.0 / 61.0)

                # Weighted content score (ketat agar query out-of-domain tetap rendah -> Abstain!)
                content_sc = 0.35 * t_sc + 0.30 * b_sc + 0.35 * f_sc
                if max(t_sc, f_sc) < 0.16 and b_sc < 0.35:
                    content_sc *= 0.45

                # Guard out-of-domain & unknown technical entity (OOV):
                # Bila query menyebut entitas/API asing (df==0, mis. 'quantumdb' / 'AstroBladeX')
                # bukan nama variabel kustom user (`bernama X`, `class X`, `dari X.json`)
                # dan kecocokan topik lemah -> turunkan skor agar gerbang ABSTAIN bekerja jujur!
                if eval_topics:
                    doc_low = it["doc_text"].lower()
                    matched_topics = [
                        tok
                        for tok in eval_topics
                        if tok in doc_low
                        or any(exp_t in doc_low for exp_t in acronym_exp_map.get(tok, ()))
                    ]
                    topic_cov = len(matched_topics) / len(eval_topics)
                    unknown_entities = [
                        tok
                        for tok in eval_topics
                        if bm25.doc_freqs.get(tok, 0) == 0
                        and len(tok) >= 6
                        and tok not in doc_low
                        and not any(exp_t in doc_low for exp_t in acronym_exp_map.get(tok, ()))
                    ]
                    if len(matched_topics) == 0 and b_sc <= 0.0 and t_sc < 0.14:
                        content_sc *= 0.18
                    elif unknown_entities and (len(matched_topics) <= 1 or topic_cov <= 0.45):
                        content_sc *= 0.32

                # Gabungkan content score + RRF nhẹ
                fused = 0.82 * content_sc + 0.18 * (rrf_norm * content_sc)

                # Rerank: otoritas sumber
                auth_w = AUTHORITY_WEIGHTS.get(it["source_type"], 1.0)
                score = fused * (0.90 + 0.10 * auth_w)

                # Rerank: kesesuaian bahasa & intent (hanya jika content_sc bermakna)
                lang_match = bool(norm_lang and it["language"] == norm_lang)
                intent_match = bool(norm_intent and it["intent"] == norm_intent)
                is_soft_lang_hint = language_source in ("active_file", "brain_memory", "default")
                if norm_lang:
                    if lang_match and content_sc >= 0.22:
                        score += min(0.16, 0.30 * content_sc)
                    elif not lang_match and it["language"] != "general":
                        # Jika bahasa hanya berasal dari tab editor aktif (bukan disebut user) dan bukti lain
                        # cocok kuat (mis. tanya MDN Fetch API / nginx / Docker saat tab .dart terbuka),
                        # gunakan tie-breaker ringan (0.86x) alih-alih membunuh skor (0.35x)!
                        if is_soft_lang_hint and content_sc >= 0.42:
                            score *= 0.86
                        else:
                            score *= 0.35
                if norm_intent and intent_match and content_sc >= 0.22:
                    score += min(0.08, 0.16 * content_sc)

                # Rerank: kesesuaian versi SDK & stale check
                active_v = sdk_map.get(it["language"], "")
                ver_ok, ver_reason = is_version_compatible(active_v, it["min_sdk_version"], it["max_sdk_version"])
                is_stale = bool(it["stale"] or not ver_ok)
                if is_stale:
                    score *= 0.62

                results.append(
                    RetrievedEvidence(
                        evidence_id=it["id"],
                        source_type=it["source_type"],
                        source_label=it["source_label"],
                        authority_weight=auth_w,
                        language=it["language"],
                        intent=it["intent"],
                        score=round(min(1.0, max(0.0, score)), 4),
                        content_score=round(min(1.0, max(0.0, content_sc)), 4),
                        answer=it["answer"],
                        code_template=it["code_template"],
                        code_snippet=it["code_snippet"],
                        sdk_version=active_v or it["sdk_version"],
                        min_sdk_version=it["min_sdk_version"],
                        max_sdk_version=it["max_sdk_version"],
                        verified=it["verified"],
                        version_stale=is_stale,
                        stale_reason=ver_reason or ("Entri ditandai stale pasca update SDK." if it["stale"] else ""),
                        signals={
                            "exact_symbol": 0.0,
                            "bm25": b_sc,
                            "tfidf": t_sc,
                            "fuzzy": f_sc,
                            "rrf": rrf_norm,
                        },
                        entry=it["entry"],
                    )
                )

        results.sort(key=lambda r: (r.score, r.authority_weight), reverse=True)
        return results[:top_k]
