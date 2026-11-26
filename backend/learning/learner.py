"""Self-Learner: Commit ke knowledge_base.json, Re-index BM25/TF-IDF, Retrain Classifier, & Stale Hook (Bagian 3.5)."""

from __future__ import annotations

from typing import Any

from accuracy.retriever import HybridRetriever
from knowledge_base import KnowledgeBase
from learning.interaction_log import InteractionLogDB
from learning.promotion_gate import PromotionGate
from nlp_engine import NLPEngine


class SelfLearner:
    """Mengelola promosi kandidat terverifikasi ke KB permanen & sinkronisasi versi SDK."""

    def __init__(
        self,
        kb: KnowledgeBase,
        nlp: NLPEngine,
        retriever: HybridRetriever,
        log_db: InteractionLogDB,
        promotion_gate: PromotionGate,
    ) -> None:
        self.kb = kb
        self.nlp = nlp
        self.retriever = retriever
        self.log_db = log_db
        self.promotion_gate = promotion_gate

    def promote_candidate(
        self,
        candidate_id: int,
        confirm: bool = True,
        active_sdk_versions: dict[str, str] | None = None,
        allow_duplicate: bool = False,
    ) -> dict[str, Any]:
        """Menjalankan PromotionGate pada kandidat; bila lulus -> tulis ke KB + re-index + retrain."""
        cand = self.log_db.get_candidate(candidate_id)
        if not cand:
            return {"ok": False, "error": f"Kandidat #{candidate_id} tidak ditemukan."}
        if cand["status"] == "promoted":
            return {"ok": True, "already_promoted": True, "entry_id": cand.get("promoted_entry_id", "")}

        if confirm:
            cand["user_confirmed"] = True

        gate_res = self.promotion_gate.evaluate(
            cand,
            active_sdk_versions=active_sdk_versions,
            allow_duplicate=allow_duplicate,
        )

        if not gate_res["approved"]:
            self.log_db.update_candidate_status(
                candidate_id=candidate_id,
                status=gate_res["target_status"],
                rejection_reason=gate_res["reason"],
                regression_report=gate_res.get("regression_report"),
                user_confirmed=cand["user_confirmed"],
            )
            self.log_db.log_event(
                event_type=f"candidate_{gate_res['target_status']}",
                summary=f"Kandidat #{candidate_id} ({cand['language']}) -> {gate_res['target_status']}: {gate_res['reason']}",
                details={"candidate_id": candidate_id, "gate": gate_res},
            )
            return {
                "ok": False,
                "promoted": False,
                "status": gate_res["target_status"],
                "candidate_id": candidate_id,
                "reason": gate_res["reason"],
                "regression_report": gate_res.get("regression_report", {}),
            }

        entry = self.kb.add_entry(
            question=cand["question"],
            answer=cand["answer"],
            language=cand["language"],
            intent=cand["intent"],
            keywords=cand.get("keywords") or None,
            code_snippet=cand.get("code_snippet") or "",
            code_template=cand.get("code_template") or "",
            tags=["self_learned", "verified"],
            question_examples=cand.get("question_examples") or [cand["question"]],
            min_sdk_version=cand.get("min_sdk_version") or "",
            max_sdk_version=cand.get("max_sdk_version") or "",
            verified=True,
            source="Self-Learned Knowledge Base (Verified)",
        )
        indexed_docs = self.retriever.rebuild()
        train_info = self.nlp.train()

        self.log_db.update_candidate_status(
            candidate_id=candidate_id,
            status="promoted",
            promoted_entry_id=entry["id"],
            regression_report=gate_res.get("regression_report"),
            user_confirmed=cand["user_confirmed"],
        )
        self.log_db.log_event(
            event_type="candidate_promoted",
            summary=f"Promoted #{candidate_id} -> `{entry['id']}` ({cand['language']}): {cand['question'][:70]}",
            details={"candidate_id": candidate_id, "entry_id": entry["id"], "indexed_docs": indexed_docs},
        )
        return {
            "ok": True,
            "promoted": True,
            "status": "promoted",
            "candidate_id": candidate_id,
            "entry": entry,
            "reindexed_docs": indexed_docs,
            "retrain": train_info,
            "regression_report": gate_res.get("regression_report", {}),
        }

    def mark_stale_on_sdk_change(self, language: str, new_version: str) -> dict[str, Any]:
        """Hook ke version_tracker: tandai entry usang saat versi SDK naik, lalu re-index."""
        stale_ids = self.kb.mark_stale_for_sdk_version(language, new_version)
        indexed_docs = self.retriever.rebuild()
        self.nlp.train()
        if stale_ids:
            self.log_db.log_event(
                event_type="sdk_stale_marked",
                summary=f"SDK {language} naik ke {new_version}: {len(stale_ids)} entry ditandai stale.",
                details={"language": language, "new_version": new_version, "stale_ids": stale_ids},
            )
        return {
            "language": language,
            "new_version": new_version,
            "stale_ids": stale_ids,
            "reindexed_docs": indexed_docs,
        }

