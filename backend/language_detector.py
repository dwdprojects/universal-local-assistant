"""Detektor bahasa pemrograman berbasis kata kunci, fuzzy matching, dan konteks VS Code.

Dirancang agar 100% EXTENSIBLE: seluruh daftar bahasa, kata kunci, ekstensi file,
alias, dan VS Code languageId dibaca langsung dari `knowledge_base.json`.
Menambah bahasa baru (mis. Elixir, Ruby, Zig) cukup dengan mengedit JSON tanpa
mengubah kode Python ini.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz


@dataclass
class LanguageDetectionResult:
    """Hasil deteksi bahasa pemrograman dari input user + konteks editor."""

    language: str
    confidence: float
    source: str  # "override" | "explicit_prompt" | "active_file" | "keywords" | "default"
    scores: dict[str, float] = field(default_factory=dict)
    alternatives: list[str] = field(default_factory=list)


class LanguageDetector:
    """Mendeteksi bahasa pemrograman target secara lokal tanpa AI eksternal."""

    def __init__(self, languages_config: dict[str, dict[str, Any]]) -> None:
        self.languages_config: dict[str, dict[str, Any]] = {}
        self.ext_to_lang: dict[str, str] = {}
        self.vscode_id_to_lang: dict[str, str] = {}
        self.alias_to_lang: dict[str, str] = {}
        self.reload(languages_config)

    def reload(self, languages_config: dict[str, dict[str, Any]]) -> None:
        """Memuat ulang konfigurasi bahasa dari knowledge_base.json."""
        self.languages_config = languages_config or {}
        self.ext_to_lang.clear()
        self.vscode_id_to_lang.clear()
        self.alias_to_lang.clear()

        for lang_key, meta in self.languages_config.items():
            norm_key = lang_key.strip().lower()
            self.alias_to_lang[norm_key] = norm_key

            # Peta ekstensi file -> bahasa (bisa string atau list)
            raw_ext = meta.get("file_ext", "")
            exts = raw_ext if isinstance(raw_ext, list) else [raw_ext]
            for ext in exts:
                if ext:
                    clean_ext = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
                    self.ext_to_lang[clean_ext] = norm_key

            # Peta VS Code languageId -> bahasa
            for vid in meta.get("vscode_ids", [norm_key]):
                if vid:
                    self.vscode_id_to_lang[str(vid).lower()] = norm_key

            # Peta alias bahasa -> bahasa kanonik
            for alias in meta.get("aliases", []):
                if alias:
                    self.alias_to_lang[str(alias).lower()] = norm_key

    def normalize_language(self, name: str | None) -> str | None:
        """Mengonversi alias atau VS Code languageId menjadi nama bahasa kanonik."""
        if not name:
            return None
        key = name.strip().lower()
        if key in self.languages_config:
            return key
        if key in self.vscode_id_to_lang:
            return self.vscode_id_to_lang[key]
        if key in self.alias_to_lang:
            return self.alias_to_lang[key]
        return None

    def detect_from_context(self, context: dict[str, Any] | None) -> str | None:
        """Mendeteksi bahasa dari konteks file aktif VS Code (languageId atau fileName)."""
        if not context:
            return None

        # 1. Cek languageId dari VS Code terlebih dahulu
        lang_id = context.get("languageId") or context.get("language_id")
        resolved = self.normalize_language(lang_id)
        if resolved:
            return resolved

        # 2. Fallback cek ekstensi fileName atau filePath
        for path_key in ("fileName", "filePath", "file_name", "file_path"):
            raw_path = context.get(path_key)
            if raw_path:
                ext = Path(str(raw_path)).suffix.lower()
                if ext in self.ext_to_lang:
                    return self.ext_to_lang[ext]
        return None

    def _detect_explicit_mention(
        self, text_lower: str, kw_scores: dict[str, float] | None = None
    ) -> tuple[str | None, float]:
        """Mendeteksi apakah user secara eksplisit menyebut nama bahasa pada prompt.

        Contoh: 'cara buat fungsi di go', 'pakai rust', 'dalam python', 'flutter widget'.
        Bila lebih dari satu bahasa disebut (mis. 'methodchannel kotlin untuk flutter'),
        skor kata kunci dipakai untuk memilih bahasa yang menjadi target kode utama.
        """
        candidates: dict[str, float] = {}

        # Kata petunjuk eksplisit (Indonesia & Inggris) sebelum nama bahasa
        prepositions = r"(?:di|dalam|pakai|dengan|untuk|bahasa|menggunakan|tentang|seputar|mengenai|soal|itu|in|using|with|for|about)"

        for alias, lang_key in self.alias_to_lang.items():
            escaped = re.escape(alias)
            # Hindari false positive pada kata sangat pendek seperti 'c' atau 'go' atau 'js'
            if len(alias) <= 2:
                pattern_prep = rf"\b{prepositions}\s+{escaped}\b"
                pattern_suffix = rf"\b{escaped}\s+(?:code|kode|lang|sdk|file|script|project)\b"
                if re.search(pattern_prep, text_lower) or re.search(pattern_suffix, text_lower):
                    candidates[lang_key] = max(candidates.get(lang_key, 0.0), 0.95)
            else:
                pattern_prep = rf"\b{prepositions}\s+{escaped}\b"
                pattern_word = rf"(?<![a-z0-9_]){escaped}(?![a-z0-9_])"
                if re.search(pattern_prep, text_lower):
                    candidates[lang_key] = max(candidates.get(lang_key, 0.0), 0.96)
                elif re.search(pattern_word, text_lower):
                    candidates[lang_key] = max(candidates.get(lang_key, 0.0), 0.88)

        if not candidates:
            return None, 0.0

        if len(candidates) == 1:
            lang, sc = next(iter(candidates.items()))
            return lang, sc

        # Multi-bahasa disebut bersamaan -> gabungkan dengan skor kata kunci agar akurat
        # (mis. "methodchannel kotlin untuk flutter" -> kotlin menang karena keyword methodchannel + kotlin)
        kw_map = kw_scores or {}
        best_lang = max(
            candidates.keys(),
            key=lambda l: (
                # Prioritaskan "di <lang>" / "pakai <lang>" dibanding "untuk/dari <lang>"
                (0.15 if re.search(rf"\b(?:di|dalam|pakai|dengan|bahasa|menggunakan|in|using)\s+{re.escape(l)}\b", text_lower) else 0.0)
                + kw_map.get(l, 0.0) * 0.25
                + candidates[l]
            ),
        )
        return best_lang, candidates[best_lang]

    def _score_keywords(self, text_lower: str) -> dict[str, float]:
        """Menghitung skor kecocokan kata kunci khas tiap bahasa (exact + fuzzy)."""
        tokens = re.findall(r"[a-z0-9_./+#:-]+", text_lower)
        scores: dict[str, float] = {}

        for lang_key, meta in self.languages_config.items():
            keywords = meta.get("keywords", [])
            if not keywords:
                scores[lang_key] = 0.0
                continue

            lang_score = 0.0
            for kw in keywords:
                kw_lower = str(kw).lower().strip()
                if not kw_lower:
                    continue

                # Pencocokan persis dengan batas kata / frasa
                pattern = rf"(?<![a-z0-9_]){re.escape(kw_lower)}(?![a-z0-9_])"
                if re.search(pattern, text_lower):
                    # Kata kunci multi-kata atau lebih panjang diberi bobot lebih tinggi
                    weight = 1.6 if (" " in kw_lower or len(kw_lower) >= 6) else 1.0
                    lang_score += weight
                    continue

                # Fuzzy matching untuk kata kunci >= 5 huruf (toleransi typo ringan)
                if len(kw_lower) >= 5 and " " not in kw_lower:
                    for token in tokens:
                        if abs(len(token) - len(kw_lower)) <= 2 and len(token) >= 5:
                            ratio = fuzz.ratio(token, kw_lower)
                            if ratio >= 86:
                                lang_score += 0.75 * (ratio / 100.0)
                                break

            scores[lang_key] = round(lang_score, 3)

        return scores

    def detect(
        self,
        text: str,
        context: dict[str, Any] | None = None,
        override_language: str | None = None,
    ) -> LanguageDetectionResult:
        """Mendeteksi bahasa terbaik dengan prioritas:
        1. Override manual dari user (command Switch Language Context).
        2. Penyebutan bahasa eksplisit di prompt user (mis. 'di rust', 'pakai flutter').
        3. Konteks file aktif dari VS Code (kecuali prompt punya sinyal bahasa lain yang sangat kuat).
        4. Kata kunci khas bahasa di teks prompt (exact + fuzzy matching).
        5. Fallback 'general' / bahasa pertama bila benar-benar tidak diketahui.
        """
        # 1. Override manual
        norm_override = self.normalize_language(override_language)
        if norm_override:
            return LanguageDetectionResult(
                language=norm_override,
                confidence=1.0,
                source="override",
                scores={norm_override: 1.0},
            )

        text_lower = (text or "").lower().strip()
        context_lang = self.detect_from_context(context)
        kw_scores = self._score_keywords(text_lower)
        explicit_lang, explicit_score = self._detect_explicit_mention(text_lower, kw_scores=kw_scores)

        # Urutkan kandidat berdasarkan skor kata kunci
        ranked = sorted(kw_scores.items(), key=lambda x: x[1], reverse=True)
        top_kw_lang, top_kw_score = ranked[0] if ranked else (None, 0.0)
        alternatives = [lang for lang, sc in ranked[:3] if sc > 0]

        # 2. Penyebutan bahasa eksplisit di prompt selalu menang
        if explicit_lang:
            return LanguageDetectionResult(
                language=explicit_lang,
                confidence=explicit_score,
                source="explicit_prompt",
                scores=kw_scores,
                alternatives=[a for a in alternatives if a != explicit_lang],
            )

        # 3. Prioritaskan bahasa file aktif dari VS Code (sesuai Bagian 3.1)
        #    Kecuali prompt memiliki sinyal kata kunci yang sangat kuat untuk bahasa lain (>= 2.5)
        #    dan 0 kecocokan untuk bahasa file aktif.
        if context_lang:
            context_kw_score = kw_scores.get(context_lang, 0.0)
            if top_kw_lang and top_kw_lang != context_lang and top_kw_score >= 2.5 and context_kw_score == 0.0:
                conf = min(0.92, 0.60 + top_kw_score * 0.08)
                return LanguageDetectionResult(
                    language=top_kw_lang,
                    confidence=round(conf, 3),
                    source="keywords",
                    scores=kw_scores,
                    alternatives=[context_lang],
                )
            return LanguageDetectionResult(
                language=context_lang,
                confidence=0.90 if context_kw_score > 0 else 0.85,
                source="active_file",
                scores=kw_scores,
                alternatives=[a for a in alternatives if a != context_lang],
            )

        # 4. Deteksi murni dari kata kunci prompt
        if top_kw_lang and top_kw_score > 0:
            total_positive = sum(sc for _, sc in ranked if sc > 0)
            dominance = top_kw_score / total_positive if total_positive > 0 else 0.0
            conf = min(0.95, 0.45 + 0.35 * dominance + min(0.15, top_kw_score * 0.05))
            return LanguageDetectionResult(
                language=top_kw_lang,
                confidence=round(conf, 3),
                source="keywords",
                scores=kw_scores,
                alternatives=[a for a in alternatives if a != top_kw_lang],
            )

        # 5. Tidak terdeteksi bahasa spesifik
        return LanguageDetectionResult(
            language="unknown",
            confidence=0.0,
            source="default",
            scores=kw_scores,
            alternatives=[],
        )

