"""Learning Scheduler & Laporan Mingguan 'Apa yang Dipelajari' (Bagian 3.7)."""

from __future__ import annotations

from typing import Any

from eval.metrics import EvaluationRunner
from knowledge_base import KnowledgeBase
from learning.active_learner import ActiveLearner
from learning.interaction_log import InteractionLogDB
from learning.learner import SelfLearner


class LearningScheduler:
    """Mengorkestrasi re-index saat versi SDK berubah, eval berkala, & laporan pembelajaran."""

    def __init__(
        self,
        kb: KnowledgeBase,
        log_db: InteractionLogDB,
        learner: SelfLearner,
        eval_runner: EvaluationRunner,
        active_learner: ActiveLearner,
    ) -> None:
        self.kb = kb
        self.log_db = log_db
        self.learner = learner
        self.eval_runner = eval_runner
        self.active_learner = active_learner

    def count_verified_entries(self) -> int:
        return sum(
            1
            for e in self.kb.get_all_entries()
            if bool(e.get("verified", True)) and not bool(e.get("stale", False))
        )

    def run_evaluation(
        self,
        language_filter: str | None = None,
        active_sdk_versions: dict[str, str] | None = None,
        fit_calibrator: bool = False,
        notes: str = "Manual / Scheduled Evaluation",
    ) -> dict[str, Any]:
        report = self.eval_runner.run(
            language_filter=language_filter,
            verify_code=True,
            active_sdk_versions=active_sdk_versions,
            fit_calibrator=fit_calibrator,
        )
        if report.get("ok"):
            ver_count = self.count_verified_entries()
            eval_id = self.log_db.record_eval(report, verified_entries_count=ver_count, passed_gate=True, notes=notes)
            report["eval_id"] = eval_id
            report["verified_entries_count"] = ver_count
        return report

    def on_sdk_versions_changed(
        self,
        changed_versions: dict[str, str],
        all_active_sdk_versions: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Hook otomatis saat `/sync` mendeteksi kenaikan versi SDK: tandai stale -> re-index -> eval ulang."""
        stale_results: list[dict[str, Any]] = []
        for lang, new_ver in changed_versions.items():
            stale_results.append(self.learner.mark_stale_on_sdk_change(lang, new_ver))

        eval_report = self.run_evaluation(
            active_sdk_versions=all_active_sdk_versions or changed_versions,
            notes=f"Auto re-eval setelah update SDK: {changed_versions}",
        )
        return {
            "stale_updates": stale_results,
            "eval_report": eval_report,
        }

    def generate_learning_report(self, days: int = 7) -> dict[str, Any]:
        """Menghasilkan laporan 'Apa yang Dipelajari' + tren akurasi & antrian Active Learning."""
        events = self.log_db.get_recent_events(days=days, limit=40)
        eval_hist = self.log_db.get_eval_history(limit=12)
        stats = self.log_db.get_interaction_stats()
        teach_queue = self.active_learner.get_teach_queue(limit=8)
        pending = self.log_db.list_candidates(status="pending", limit=15)
        quarantined = self.log_db.list_candidates(status="quarantined", limit=10)
        stale_entries = [e.get("id") for e in self.kb.get_all_entries() if e.get("stale")]

        promoted_events = [ev for ev in events if ev["event_type"] == "candidate_promoted"]
        rejected_events = [ev for ev in events if ev["event_type"] in ("candidate_quarantined", "candidate_pending")]

        trend_note = "Belum ada riwayat evaluasi (jalankan `/eval` untuk baseline pertama)."
        if len(eval_hist) >= 2:
            latest = eval_hist[0]
            oldest = eval_hist[-1]
            dp1 = round(latest["precision_at_1"] - oldest["precision_at_1"], 4)
            de = latest["verified_entries_count"] - oldest["verified_entries_count"]
            trend_note = (
                f"precision@1: {oldest['precision_at_1']} -> {latest['precision_at_1']} ({dp1:+.4f}) | "
                f"Entry terverifikasi: {oldest['verified_entries_count']} -> {latest['verified_entries_count']} ({de:+d})"
            )
        elif len(eval_hist) == 1:
            latest = eval_hist[0]
            trend_note = (
                f"Baseline terbaru: precision@1={latest['precision_at_1']}, "
                f"code_pass_rate={latest['code_pass_rate']}, hallucination_rate={latest['hallucination_rate']}, "
                f"entry terverifikasi={latest['verified_entries_count']}."
            )

        return {
            "period_days": days,
            "verified_entries_count": self.count_verified_entries(),
            "stale_entries_count": len(stale_entries),
            "stale_entry_ids": stale_entries,
            "promoted_recent_count": len(promoted_events),
            "quarantined_or_pending_recent_count": len(rejected_events),
            "interaction_stats": stats,
            "accuracy_trend": trend_note,
            "eval_history": eval_hist,
            "pending_candidates": pending,
            "quarantined_candidates": quarantined,
            "active_learning_queue": teach_queue,
            "recent_events": events[:20],
        }

