"""Feedback Capture Handler (Bagian 3.2): up / down / correct / confirm."""

from __future__ import annotations

from typing import Any

from learning.candidate_extractor import CandidateExtractor
from learning.interaction_log import InteractionLogDB
from learning.learner import SelfLearner
from verification.code_verifier import CodeVerifier


class FeedbackManager:
    """Memproses feedback pengguna (`/feedback`) dan mengalirkan kandidat aman ke SelfLearner."""

    def __init__(
        self,
        log_db: InteractionLogDB,
        extractor: CandidateExtractor,
        code_verifier: CodeVerifier,
        learner: SelfLearner,
    ) -> None:
        self.log_db = log_db
        self.extractor = extractor
        self.code_verifier = code_verifier
        self.learner = learner

    def submit_feedback(
        self,
        action: str,
        interaction_id: int | None = None,
        query: str = "",
        corrected_answer: str = "",
        corrected_code: str = "",
        language: str = "",
        intent: str = "",
        min_sdk_version: str = "",
        max_sdk_version: str = "",
        auto_promote: bool = False,
        active_sdk_versions: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Menangani rating `up` / `down`, `correct`, atau `confirm` dari UI / Command Palette."""
        act = (action or "").strip().lower()
        if act not in ("up", "down", "correct", "confirm"):
            return {"ok": False, "error": "Action feedback harus salah satu dari: up, down, correct, confirm."}

        inter = self.log_db.get_interaction(interaction_id) if interaction_id else None
        eff_query = (query or (inter or {}).get("query") or "").strip()
        eff_lang = (language or (inter or {}).get("language") or "general").strip().lower()
        eff_intent = (intent or (inter or {}).get("intent") or "general_qa").strip().lower()
        eff_answer = (corrected_answer or (inter or {}).get("answer") or "").strip()
        eff_code = corrected_code if corrected_code else str((inter or {}).get("code") or "")

        if interaction_id and inter:
            self.log_db.update_interaction_feedback(interaction_id, act, corrected_answer or corrected_code)

        if act == "down" and not corrected_answer and not corrected_code:
            self.log_db.log_event(
                event_type="feedback_down",
                summary=f"Feedback negatif untuk query '{eff_query[:70]}' (masuk antrian Active Learning).",
                details={"interaction_id": interaction_id, "language": eff_lang},
            )
            return {
                "ok": True,
                "action": "down",
                "message": "Feedback negatif dicatat dan dimasukkan ke antrian Active Learning untuk dikoreksi.",
                "candidate_id": None,
            }

        # Cek verifikasi kode deterministik sebelum membentuk kandidat
        code_res = self.code_verifier.verify(eff_code, eff_lang)
        user_confirmed = act in ("correct", "confirm")
        is_model_self = act == "up" and not corrected_answer and not corrected_code

        ext = self.extractor.build_candidate(
            question=eff_query,
            answer=eff_answer,
            language=eff_lang,
            intent=eff_intent,
            code_snippet=eff_code,
            min_sdk_version=min_sdk_version,
            max_sdk_version=max_sdk_version,
            source_interaction_id=interaction_id,
            user_confirmed=user_confirmed,
            verified_passed=(code_res.status == "passed"),
            is_model_self_output=is_model_self,
        )
        if not ext.get("ok"):
            return {
                "ok": True if ext.get("blocked_self_poisoning") else False,
                "action": act,
                "blocked_self_poisoning": bool(ext.get("blocked_self_poisoning")),
                "message": ext.get("reason", "Gagal membentuk kandidat."),
                "candidate_id": None,
            }

        cand = ext["candidate"]
        cand["verification_status"] = code_res.status
        cand["verification_log"] = f"[{code_res.tool}] {code_res.log}"
        cand["status"] = "pending"
        cand_id = self.log_db.add_candidate(cand)

        self.log_db.log_event(
            event_type=f"feedback_{act}",
            summary=f"Kandidat #{cand_id} dibuat dari feedback '{act}' ({eff_lang}): {eff_query[:70]}",
            details={"candidate_id": cand_id, "verification_status": code_res.status},
        )

        # Jika user eksplisit confirm/correct + auto_promote=True -> langsung jalankan PromotionGate!
        if auto_promote and user_confirmed:
            promo = self.learner.promote_candidate(
                candidate_id=cand_id,
                confirm=True,
                active_sdk_versions=active_sdk_versions,
            )
            return {
                "ok": True,
                "action": act,
                "candidate_id": cand_id,
                "promoted": bool(promo.get("promoted")),
                "promotion": promo,
                "message": (
                    f"Koreksi terverifikasi & dipromosikan ke Knowledge Base permanen (`{promo['entry']['id']}`)."
                    if promo.get("promoted")
                    else f"Kandidat #{cand_id} disimpan sebagai `{promo.get('status', 'pending')}`: {promo.get('reason', '')}"
                ),
            }

        return {
            "ok": True,
            "action": act,
            "candidate_id": cand_id,
            "promoted": False,
            "verification": code_res.to_dict(),
            "message": f"Kandidat #{cand_id} tersimpan di antrian pending (verifikasi kode: {code_res.status}). Gunakan `/promote` atau 'Confirm Pending Knowledge' untuk mempromosikan.",
        }

