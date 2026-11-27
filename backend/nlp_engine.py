"""Mesin NLP lokal dari nol menggunakan scikit-learn (TfidfVectorizer + MultinomialNB).

Mendeteksi 3 dimensi utama dari teks pertanyaan user:
1. Intent   : http_request, file_io, create_ui, create_class, create_function,
              concurrency, explain_error, testing, database, create_project,
              run_file, general_qa, dll.
2. Language : dart, python, javascript, typescript, go, rust, java, cpp, php,
              kotlin, swift, atau bahasa tambahan apapun di `knowledge_base.json`.
3. Topic    : networking, file_io, ui, state_management, concurrency, oop_types,
              error_handling, testing, project_setup, database, general.

Juga mengekstrak variabel dinamis (class_name, function_name, package_name,
file_path, endpoint_url) menggunakan regex untuk mengisi template Jinja2.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.naive_bayes import MultinomialNB
from sklearn.pipeline import Pipeline

from knowledge_base import KnowledgeBase
from language_detector import LanguageDetectionResult, LanguageDetector


@dataclass
class NLPAnalysis:
    """Hasil analisis lengkap dari satu pesan user."""

    intent: str
    intent_confidence: float
    language: str
    language_confidence: float
    language_source: str
    topic: str
    topic_confidence: float
    extracted_vars: dict[str, str] = field(default_factory=dict)
    intent_alternatives: list[tuple[str, float]] = field(default_factory=list)
    language_alternatives: list[str] = field(default_factory=list)


class NLPEngine:
    """Pipeline NLP 100% lokal (TF-IDF + Multinomial Naive Bayes + Regex)."""

    def __init__(
        self,
        knowledge_base: KnowledgeBase,
        confidence_threshold: float = 0.28,
    ) -> None:
        self.kb = knowledge_base
        self.confidence_threshold = confidence_threshold
        self._lock = threading.RLock()
        self.language_detector = LanguageDetector(self.kb.get_languages())
        self.intent_pipeline: Pipeline | None = None
        self.is_trained = False
        self.trained_sample_count = 0
        self.train()

    def train(self) -> dict[str, Any]:
        """Melatih ulang klasifikator intent (TfidfVectorizer + MultinomialNB) secara atomic & thread-safe.

        Sumber data latih:
        1. `intent_seeds` di knowledge_base.json
        2. Seluruh `question_examples` dan kombinasi `keywords` dari `entries`
           (termasuk entry baru dari fitur Self-Learning `/learn`).
        """
        languages = self.kb.get_languages()

        texts: list[str] = []
        labels: list[str] = []

        # 1. Data seed intent dasar dari JSON
        for intent_name, examples in self.kb.get_intent_seeds().items():
            for ex in examples:
                cleaned = self._normalize_text(ex)
                if cleaned:
                    texts.append(cleaned)
                    labels.append(intent_name)

        # 2. Data dari seluruh entry knowledge_base.json (manual + self-learned)
        for entry in self.kb.get_all_entries():
            intent_name = str(entry.get("intent", "general_qa")).strip().lower()
            for ex in entry.get("question_examples", []):
                cleaned = self._normalize_text(str(ex))
                if cleaned:
                    texts.append(cleaned)
                    labels.append(intent_name)

            keywords = entry.get("keywords", [])
            if keywords:
                kw_doc = self._normalize_text(" ".join(str(k) for k in keywords))
                if kw_doc:
                    texts.append(kw_doc)
                    labels.append(intent_name)

        if not texts or len(set(labels)) < 1:
            with self._lock:
                self.language_detector.reload(languages)
                self.intent_pipeline = None
                self.is_trained = False
                self.trained_sample_count = 0
            return {"trained": False, "samples": 0, "classes": 0}

        # Gunakan TfidfVectorizer (word unigram+bigram) + MultinomialNB
        new_pipeline = Pipeline(
            steps=[
                (
                    "tfidf",
                    TfidfVectorizer(
                        lowercase=True,
                        ngram_range=(1, 2),
                        sublinear_tf=True,
                        token_pattern=r"(?u)\b[a-zA-Z0-9_+#.-]{2,}\b",
                    ),
                ),
                ("clf", MultinomialNB(alpha=0.35)),
            ]
        )
        new_pipeline.fit(texts, labels)
        with self._lock:
            self.language_detector.reload(languages)
            self.intent_pipeline = new_pipeline
            self.is_trained = True
            self.trained_sample_count = len(texts)

        return {
            "trained": True,
            "samples": len(texts),
            "classes": len(set(labels)),
        }

    @staticmethod
    def _normalize_text(text: str) -> str:
        """Membersihkan spasi berlebih sambil mempertahankan simbol penting kode."""
        return re.sub(r"\s+", " ", (text or "").strip().lower())

    def _predict_intent(self, text_norm: str) -> tuple[str, float, list[tuple[str, float]]]:
        """Memprediksi intent menggunakan MultinomialNB + aturan penguat ringan."""
        with self._lock:
            pipeline = self.intent_pipeline
            is_trained = self.is_trained
        if not is_trained or pipeline is None:
            return "general_qa", 0.0, []

        probas = pipeline.predict_proba([text_norm])[0]
        classes = list(pipeline.classes_)
        scored = dict(zip(classes, [float(p) for p in probas]))

        # Penguat pola eksplisit agar intent teknis kritis tetap akurat meski kelas banyak
        boost_rules: list[tuple[str, str, float]] = [
            (r"\b(error|exception|crash|null check|nullpointerexception|elvis|borrow checker|panic|bug|gagal|kenapa)\b", "explain_error", 0.18),
            (r"\b(http|rest api|fetch|endpoint|dio|axios|reqwest|retrofit|ktor|get request|post request)\b", "http_request", 0.18),
            (r"\b(baca file|tulis file|read file|write file|file json|parse json|pathlib|os\.readfile|readtext)\b", "file_io", 0.20),
            (r"\b(widget|stateful|stateless|composable|jetpack compose|tampilan|screen|halaman|tombol|form ui)\b", "create_ui", 0.18),
            (r"\b(goroutine|channel|async|await|future|promise|asyncio|coroutine|coroutines|stateflow|suspend|paralel|worker pool)\b", "concurrency", 0.16),
            (r"\b(pytest|unit test|testing|unittest|mock|assert)\b", "testing", 0.18),
            (r"\b(sqlite|database|sql|query|crud|tabel|postgres)\b", "database", 0.18),
            (r"\b(buat project|create project|project baru|inisialisasi proyek)\b", "create_project", 0.20),
            (r"\b(jalankan file|run file|eksekusi file)\b", "run_file", 0.20),
            (r"\b(buat class|buat struct|dataclass|data class|sealed class|sealed interface|methodchannel|flutteractivity|trait|interface|impl)\b", "create_class", 0.15),
        ]

        for pattern, target_intent, bonus in boost_rules:
            if target_intent in scored and re.search(pattern, text_norm):
                scored[target_intent] = min(0.99, scored[target_intent] + bonus)

        ranked = sorted(scored.items(), key=lambda x: x[1], reverse=True)
        top_intent, top_conf = ranked[0]
        alternatives = [(k, round(v, 4)) for k, v in ranked[1:4]]
        return top_intent, round(top_conf, 4), alternatives

    def _detect_topic(self, text_norm: str) -> tuple[str, float]:
        """Mendeteksi topik teknis berdasarkan daftar topik di knowledge_base.json."""
        topics_map = self.kb.get_topics()
        tokens = re.findall(r"[a-z0-9_+#.-]{2,}", text_norm)

        best_topic = "general"
        best_score = 0.0

        for topic_name, keywords in topics_map.items():
            score = 0.0
            for kw in keywords:
                kw_l = str(kw).lower()
                if kw_l in text_norm:
                    score += 1.5 if " " in kw_l else 1.0
                elif len(kw_l) >= 5 and tokens:
                    max_r = max(fuzz.ratio(kw_l, t) for t in tokens)
                    if max_r >= 88:
                        score += 0.7

            if score > best_score:
                best_score = score
                best_topic = topic_name

        if best_score <= 0:
            return "general", 0.2
        conf = min(0.95, 0.45 + best_score * 0.15)
        return best_topic, round(conf, 3)

    def extract_template_variables(self, raw_text: str) -> dict[str, str]:
        """Mengekstrak nama class/widget/fungsi/package/path dari teks user via regex."""
        extracted: dict[str, str] = {}
        text = raw_text or ""

        # Nama class / widget / struct (mis. "buat class UserProfile" atau "widget bernama LoginCard")
        class_match = re.search(
            r"\b(?:class|kelas|widget|struct|interface|model)\s+(?:bernama\s+)?([A-Z][A-Za-z0-9_]*)",
            text,
        )
        if class_match:
            extracted["class_name"] = class_match.group(1)

        # Nama fungsi / method (mis. "fungsi baca_config" atau "fungsi baca file json bernama LoadSettings")
        reserved_fn = {
            "baca", "tulis", "buat", "untuk", "dengan", "di", "ke", "yang",
            "dari", "file", "json", "baru", "ini", "secara", "dan", "bernama",
        }
        named_match = re.search(
            r"\b(?:bernama|named|dengan\s+nama)\s+([a-zA-Z_][a-zA-Z0-9_]*)",
            text,
            re.IGNORECASE,
        )
        if named_match:
            cand = named_match.group(1)
            if cand.lower() not in reserved_fn:
                if re.search(r"\b(?:class|kelas|widget|struct|interface|model)\b", text, re.IGNORECASE) and "class_name" not in extracted:
                    extracted["class_name"] = cand
                else:
                    extracted["function_name"] = cand

        if "function_name" not in extracted:
            fn_match = re.search(
                r"\b(?:fungsi|function|func|method|def)\s+([a-zA-Z_][a-zA-Z0-9_]*)",
                text,
                re.IGNORECASE,
            )
            if fn_match:
                candidate = fn_match.group(1)
                if candidate.lower() not in reserved_fn:
                    extracted["function_name"] = candidate

        # Nama package / module / project
        pkg_match = re.search(
            r"\b(?:package|paket|module|modul|project|proyek)\s+(?:bernama\s+)?([a-zA-Z_][a-zA-Z0-9_-]*)",
            text,
            re.IGNORECASE,
        )
        if pkg_match:
            candidate = pkg_match.group(1)
            if candidate.lower() not in {"baru", "ini", "di", "untuk"}:
                extracted["package_name"] = candidate

        # Path file data (mis. config.json, data/users.json)
        file_match = re.search(r"([a-zA-Z0-9_./-]+\.(?:json|txt|csv|yaml|yml|toml))", text)
        if file_match:
            extracted["file_path"] = file_match.group(1)

        # Path file kode target untuk fitur proposal file baru / edit (mis. MainActivity.kt, lib/app.dart, main.go)
        code_file_match = re.search(
            r"([a-zA-Z0-9_./-]+\.(?:dart|kt|kts|py|js|mjs|ts|tsx|jsx|go|rs|java|cpp|c|h|php|swift|ex|html|css))",
            text,
        )
        if code_file_match:
            extracted["target_file"] = code_file_match.group(1)

        # URL endpoint (jika user menyebutkan contoh URL lokal/API)
        url_match = re.search(r"(https?://[^\s'\"`]+)", text)
        if url_match:
            extracted["endpoint_url"] = url_match.group(1)

        return extracted

    def analyze(
        self,
        text: str,
        context: dict[str, Any] | None = None,
        override_language: str | None = None,
    ) -> NLPAnalysis:
        """Menjalankan deteksi penuh: intent + bahasa + topik + ekstraksi variabel."""
        text_norm = self._normalize_text(text)

        lang_res: LanguageDetectionResult = self.language_detector.detect(
            text=text,
            context=context,
            override_language=override_language,
        )
        intent, intent_conf, intent_alts = self._predict_intent(text_norm)
        topic, topic_conf = self._detect_topic(text_norm)
        extracted_vars = self.extract_template_variables(text)

        return NLPAnalysis(
            intent=intent,
            intent_confidence=intent_conf,
            language=lang_res.language,
            language_confidence=lang_res.confidence,
            language_source=lang_res.source,
            topic=topic,
            topic_confidence=topic_conf,
            extracted_vars=extracted_vars,
            intent_alternatives=intent_alts,
            language_alternatives=lang_res.alternatives,
        )
