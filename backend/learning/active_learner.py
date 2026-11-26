"""Active Learning Queue (Bagian 3.6): Prioritaskan item abstain / confidence rendah untuk Teach Me."""

from __future__ import annotations

from typing import Any

from learning.interaction_log import InteractionLogDB


class ActiveLearner:
    """Menyusun antrian prioritas pertanyaan yang sering abstain atau mendapat feedback negatif."""

    def __init__(self, log_db: InteractionLogDB) -> None:
        self.log_db = log_db

    def get_teach_queue(self, limit: int = 12) -> list[dict[str, Any]]:
        """Mengembalikan daftar pertanyaan prioritas tinggi yang perlu diajarkan/dikonfirmasi user."""
        with self.log_db.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    query,
                    language,
                    intent,
                    COUNT(*) AS ask_count,
                    SUM(abstained) AS abstain_count,
                    AVG(confidence) AS avg_confidence,
                    SUM(CASE WHEN feedback_rating = 'down' THEN 1 ELSE 0 END) AS down_count,
                    MAX(id) AS latest_interaction_id,
                    MAX(created_at) AS last_asked_at
                FROM interactions
                WHERE abstained = 1 OR confidence < 0.55 OR feedback_rating = 'down'
                GROUP BY lower(trim(query)), language
                ORDER BY (SUM(abstained) * 3 + SUM(CASE WHEN feedback_rating = 'down' THEN 4 ELSE 0 END) + COUNT(*)) DESC,
                         AVG(confidence) ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

        queue: list[dict[str, Any]] = []
        for r in rows:
            priority_score = int(r["abstain_count"] or 0) * 3 + int(r["down_count"] or 0) * 4 + int(r["ask_count"] or 0)
            queue.append(
                {
                    "query": r["query"],
                    "language": r["language"],
                    "intent": r["intent"],
                    "ask_count": int(r["ask_count"] or 0),
                    "abstain_count": int(r["abstain_count"] or 0),
                    "down_count": int(r["down_count"] or 0),
                    "avg_confidence": round(float(r["avg_confidence"] or 0.0), 4),
                    "priority_score": priority_score,
                    "latest_interaction_id": int(r["latest_interaction_id"] or 0),
                    "last_asked_at": r["last_asked_at"],
                }
            )
        return queue

