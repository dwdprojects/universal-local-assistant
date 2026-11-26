"""Candidate Extractor dengan Proteksi Anti Self-Poisoning (Bagian 3.3).

Aturan ketat:
- Hanya membentuk kandidat entry KB dari:
  (a) koreksi / konfirmasi eksplisit dari user, ATAU
  (b) jawaban ber-feedback positif yang LULUS verifikasi deterministik (CodeVerifier / FactVerifier).
- DILARANG auto-belajar dari output model sendiri yang belum terverifikasi (`blocked_self_poisoning`).
"""

from __future__ import annotations

import re
from typing import Any

from knowledge_base import GENERIC_QUERY_STOPWORDS


class CandidateExtractor:
    """Membentuk kandidat entry KB terstruktur secara aman."""

    @staticmethod
    def _extract_keywords(question: str, language: str) -> list[str]:
        toks = re.findall(r"[a-zA-Z0-9_+#.-]{2,}", (question or "").lower())
        kws = [t for t in dict.fromkeys(toks) if t not in GENERIC_QUERY_STOPWORDS][:10]
        norm_lang = (language or "general").strip().lower()
        if norm_lang and norm_lang not in ("general", "unknown") and norm_lang not in kws:
            kws.append(norm_lang)
        return kws

    def build_candidate(
        self,
        question: str,
        answer: str,
        language: str = "general",
        intent: str = "general_qa",
        code_snippet: str = "",
        code_template: str = "",
        min_sdk_version: str = "",
        max_sdk_version: str = "",
        source_interaction_id: int | None = None,
        user_confirmed: bool = False,
        verified_passed: bool = False,
        is_model_self_output: bool = False,
    ) -> dict[str, Any]:
        """Membentuk kandidat entry atau memblokir jika melanggar aturan anti self-poisoning."""
        q_clean = (question or "").strip()
        a_clean = (answer or "").strip()
        if not q_clean or not a_clean:
            return {"ok": False, "reason": "Pertanyaan dan jawaban tidak boleh kosong."}

        # PROTEKSI ANTI SELF-POISONING: output model sendiri tanpa verifikasi & tanpa konfirmasi user WAJIB ditolak!
        if is_model_self_output and not verified_passed and not user_confirmed:
            return {
                "ok": False,
                "blocked_self_poisoning": True,
                "reason": (
                    "Diblokir (anti self-poisoning): output model sendiri yang belum lulus verifikasi "
                    "dan belum dikonfirmasi user tidak boleh masuk ke pipeline pembelajaran."
                ),
            }

        norm_lang = (language or "general").strip().lower()
        norm_intent = (intent or "general_qa").strip().lower()
        return {
            "ok": True,
            "candidate": {
                "language": norm_lang,
                "intent": norm_intent,
                "question": q_clean,
                "question_examples": [q_clean],
                "keywords": self._extract_keywords(q_clean, norm_lang),
                "answer": a_clean,
                "code_snippet": code_snippet or "",
                "code_template": code_template or "",
                "min_sdk_version": min_sdk_version or "",
                "max_sdk_version": max_sdk_version or "",
                "source_interaction_id": source_interaction_id,
                "user_confirmed": bool(user_confirmed),
            },
        }

