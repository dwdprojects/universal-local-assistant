"""Active Learning Queue (Bagian 3.6): Prioritaskan item abstain / confidence rendah untuk Teach Me & CI Harvester."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from accuracy.query_expansion import expand_search_query_for_web
from learning.interaction_log import InteractionLogDB

_PRIVATE_PATH_RE = re.compile(r"(?:[A-Za-z]:\\[^\s]+|/(?:home|Users|var|etc|tmp|root)/[^\s]+)")
_CRED_TOKEN_RE = re.compile(r"\b(?:password|passwd|secret|token|api[_-]?key)\s*[:=]\s*\S+", re.IGNORECASE)
_URL_STRIP_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def _sanitize_topic_query(raw_query: str) -> str:
    """Membersihkan path privat, URL, & token sensitif sebelum diekspor ke `active_learning_topics.json`."""
    cleaned = _CRED_TOKEN_RE.sub("", raw_query or "")
    cleaned = _PRIVATE_PATH_RE.sub("", cleaned)
    cleaned = _URL_STRIP_RE.sub("", cleaned)
    cleaned = re.sub(
        r"\b(apakah\s+tau|apakah\s+tahu|apa\s+itu|jelaskan|jelasin|tolong|coba|tentang|bagaimana\s+cara)\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"[?!.,;:\"'()\[\]{}]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) < 3:
        return ""
    return expand_search_query_for_web(cleaned)[:120]


class ActiveLearner:
    """Menyusun antrian prioritas pertanyaan yang sering abstain/feedback negatif & ekspor ke CI Harvester."""

    def __init__(
        self,
        log_db: InteractionLogDB,
        topics_export_path: str | Path | None = None,
    ) -> None:
        self.log_db = log_db
        self.topics_export_path = Path(topics_export_path) if topics_export_path else None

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

    def export_active_topics(
        self,
        output_path: str | Path | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Mengekspor topik prioritas (abstain/thumbs-down) secara atomic untuk dipanen GitHub Actions Harvester."""
        target = Path(output_path) if output_path else self.topics_export_path
        if target is None:
            return {"ok": False, "exported_count": 0, "path": ""}

        raw_queue = self.get_teach_queue(limit=max(limit * 2, 20))
        exported: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        for item in raw_queue:
            topic_q = _sanitize_topic_query(str(item.get("query") or ""))
            if not topic_q:
                continue
            lang = str(item.get("language") or "general").lower().strip()
            dedup_key = (topic_q.lower(), lang)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            exported.append(
                {
                    "query": topic_q,
                    "language": lang,
                    "intent": str(item.get("intent") or "general_qa"),
                    "priority_score": int(item.get("priority_score") or 1),
                    "abstain_count": int(item.get("abstain_count") or 0),
                    "ask_count": int(item.get("ask_count") or 1),
                    "last_asked_at": item.get("last_asked_at") or "",
                }
            )
            if len(exported) >= limit:
                break

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = target.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(exported, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp_path, target)
            return {"ok": True, "exported_count": len(exported), "path": str(target), "topics": exported}
        except OSError as exc:
            return {"ok": False, "exported_count": 0, "path": str(target), "error": str(exc)}
