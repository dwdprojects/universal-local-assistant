"""Promotion Gate: Dedupe + Code/Fact Verification + Golden-Set Regression Gate (Bagian 3.4)."""

from __future__ import annotations

import time
from typing import Any

from rapidfuzz import fuzz

from eval.regression_gate import RegressionGate
from knowledge_base import KnowledgeBase
from verification.code_verifier import CodeVerifier
from verification.fact_verifier import FactVerifier


class PromotionGate:
    """Memvalidasi kandidat sebelum diizinkan masuk permanen ke `knowledge_base.json`."""

    def __init__(
        self,
        kb: KnowledgeBase,
        code_verifier: CodeVerifier,
        fact_verifier: FactVerifier,
        regression_gate: RegressionGate,
        dedupe_threshold: float = 92.0,
    ) -> None:
        self.kb = kb
        self.code_verifier = code_verifier
        self.fact_verifier = fact_verifier
        self.regression_gate = regression_gate
        self.dedupe_threshold = dedupe_threshold

    def check_duplicate(self, question: str, language: str) -> dict[str, Any]:
        q_low = (question or "").strip().lower()
        norm_lang = (language or "").strip().lower()
        for entry in self.kb.get_all_entries():
            if str(entry.get("language", "")).lower() != norm_lang:
                continue
            for ex in entry.get("question_examples", []):
                sim = fuzz.ratio(q_low, str(ex).lower())
                if sim >= self.dedupe_threshold:
                    return {
                        "is_duplicate": True,
                        "duplicate_entry_id": entry.get("id", ""),
                        "similarity": round(sim, 1),
                    }
        return {"is_duplicate": False, "duplicate_entry_id": "", "similarity": 0.0}

    def evaluate(
        self,
        candidate: dict[str, Any],
        active_sdk_versions: dict[str, str] | None = None,
        allow_duplicate: bool = False,
    ) -> dict[str, Any]:
        """Menjalankan seluruh cek: Dedupe -> CodeVerifier -> FactVerifier -> RegressionGate."""
        q = str(candidate.get("question") or "")
        ans = str(candidate.get("answer") or "")
        lang = str(candidate.get("language") or "general")
        code = str(candidate.get("code_snippet") or "")
        user_confirmed = bool(candidate.get("user_confirmed", False))

        # 1. Dedupe
        dup = self.check_duplicate(q, lang)
        if dup["is_duplicate"] and not allow_duplicate:
            return {
                "approved": False,
                "target_status": "pending",
                "verification_status": "duplicate",
                "verification_log": f"Mirip ({dup['similarity']}%) dengan entry '{dup['duplicate_entry_id']}'.",
                "regression_report": {},
                "reason": f"Terdeteksi duplikat dengan entry `{dup['duplicate_entry_id']}` ({dup['similarity']}%).",
            }

        # 2. Code Verification
        code_res = self.code_verifier.verify(code, lang)
        if code_res.status == "failed":
            return {
                "approved": False,
                "target_status": "quarantined",
                "verification_status": "failed",
                "verification_log": f"[{code_res.tool}] {code_res.log}",
                "regression_report": {},
                "reason": f"Verifikasi kode GAGAL ({code_res.tool}): {code_res.log[:200]}",
            }

        # 3. Fact Verification
        fact_res = self.fact_verifier.verify(
            answer_text=ans,
            code=code,
            language=lang,
            min_sdk_version=str(candidate.get("min_sdk_version") or ""),
            max_sdk_version=str(candidate.get("max_sdk_version") or ""),
        )

        # Harus lulus verifikasi kode ATAU dikonfirmasi eksplisit oleh user (Bagian 2.3)
        if code_res.status != "passed" and not user_confirmed:
            return {
                "approved": False,
                "target_status": "pending",
                "verification_status": code_res.status,
                "verification_log": f"{code_res.log} | fact={fact_res.status}",
                "regression_report": {},
                "reason": "Menunggu konfirmasi eksplisit user karena potongan kode tidak dapat diverifikasi otomatis.",
            }

        # 4. Golden Set Regression Gate (shadow evaluation)
        shadow_entry = {
            "id": f"shadow_cand_{int(time.time())}",
            "language": lang,
            "intent": str(candidate.get("intent") or "general_qa"),
            "keywords": list(candidate.get("keywords") or []),
            "question_examples": list(candidate.get("question_examples") or [q]),
            "answer": ans,
            "code_template": str(candidate.get("code_template") or ""),
            "code_snippet": code,
            "tags": ["self_learned", "verified"],
            "min_sdk_version": str(candidate.get("min_sdk_version") or ""),
            "max_sdk_version": str(candidate.get("max_sdk_version") or ""),
            "verified": True,
            "source": "Self-Learned (Verified)",
        }
        reg = self.regression_gate.evaluate_candidate_batch(
            [shadow_entry],
            active_sdk_versions=active_sdk_versions,
        )
        if not reg.get("passed"):
            return {
                "approved": False,
                "target_status": "quarantined",
                "verification_status": "regression_failed",
                "verification_log": reg.get("summary", ""),
                "regression_report": reg,
                "reason": reg.get("summary", "Ditolak oleh Regression Gate."),
            }

        return {
            "approved": True,
            "target_status": "promoted",
            "verification_status": "passed" if code_res.status == "passed" else "user_confirmed",
            "verification_log": f"code={code_res.status} ({code_res.tool}) | fact={fact_res.status} | regression=passed",
            "regression_report": reg,
            "reason": "Lolos seluruh gerbang verifikasi & Regression Gate.",
        }

