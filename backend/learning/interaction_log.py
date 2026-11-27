"""SQLite Interaction Log, Pending Candidates, Eval History, & Learning Events (Bagian 3.1)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class InteractionLogDB:
    """Database SQLite persisten untuk jejak interaksi, antrian pending, & tren evaluasi."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=20.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS interactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    query TEXT NOT NULL,
                    language TEXT DEFAULT 'unknown',
                    intent TEXT DEFAULT 'general_qa',
                    topic TEXT DEFAULT 'general',
                    retrieved_sources_json TEXT DEFAULT '[]',
                    answer TEXT DEFAULT '',
                    code TEXT DEFAULT '',
                    confidence REAL DEFAULT 0.0,
                    abstained INTEGER DEFAULT 0,
                    verified_status TEXT DEFAULT 'unverified',
                    verification_log TEXT DEFAULT '',
                    sdk_version TEXT DEFAULT '',
                    brain_mode TEXT DEFAULT 'from_scratch',
                    feedback_rating TEXT DEFAULT '',
                    feedback_correction TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_inter_abstain ON interactions(abstained);
                CREATE INDEX IF NOT EXISTS idx_inter_created ON interactions(created_at);

                CREATE TABLE IF NOT EXISTS pending_candidates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    status TEXT NOT NULL DEFAULT 'pending',
                    language TEXT NOT NULL,
                    intent TEXT NOT NULL DEFAULT 'general_qa',
                    question TEXT NOT NULL,
                    question_examples_json TEXT DEFAULT '[]',
                    keywords_json TEXT DEFAULT '[]',
                    answer TEXT NOT NULL,
                    code_snippet TEXT DEFAULT '',
                    code_template TEXT DEFAULT '',
                    min_sdk_version TEXT DEFAULT '',
                    max_sdk_version TEXT DEFAULT '',
                    source_interaction_id INTEGER,
                    verification_status TEXT DEFAULT 'not_testable',
                    verification_log TEXT DEFAULT '',
                    regression_report_json TEXT DEFAULT '{}',
                    user_confirmed INTEGER DEFAULT 0,
                    promoted_entry_id TEXT DEFAULT '',
                    rejection_reason TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pending_status ON pending_candidates(status);

                CREATE TABLE IF NOT EXISTS eval_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_at TEXT NOT NULL,
                    total_cases INTEGER DEFAULT 0,
                    precision_at_1 REAL DEFAULT 0.0,
                    recall_at_k REAL DEFAULT 0.0,
                    coverage REAL DEFAULT 0.0,
                    abstention_rate REAL DEFAULT 0.0,
                    abstain_accuracy REAL DEFAULT 0.0,
                    code_pass_rate REAL DEFAULT 0.0,
                    hallucination_rate REAL DEFAULT 0.0,
                    calibration_error REAL DEFAULT 0.0,
                    verified_entries_count INTEGER DEFAULT 0,
                    passed_gate INTEGER DEFAULT 1,
                    notes TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS learning_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    details_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                """
            )

    def log_interaction(
        self,
        session_id: str,
        query: str,
        language: str,
        intent: str,
        topic: str,
        retrieved_sources: list[dict[str, Any]],
        answer: str,
        code: str,
        confidence: float,
        abstained: bool,
        verified_status: str,
        verification_log: str = "",
        sdk_version: str = "",
        brain_mode: str = "from_scratch",
    ) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO interactions (
                    session_id, query, language, intent, topic,
                    retrieved_sources_json, answer, code, confidence,
                    abstained, verified_status, verification_log, sdk_version, brain_mode, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id or "default",
                    query[:1000],
                    language or "unknown",
                    intent or "general_qa",
                    topic or "general",
                    json.dumps(retrieved_sources[:5], ensure_ascii=False),
                    (answer or "")[:4000],
                    (code or "")[:4000],
                    round(float(confidence), 4),
                    1 if abstained else 0,
                    verified_status or "unverified",
                    (verification_log or "")[:600],
                    sdk_version or "",
                    brain_mode or "from_scratch",
                    utc_now_iso(),
                ),
            )
            return int(cur.lastrowid or 0)

    def get_interaction(self, interaction_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM interactions WHERE id = ?", (interaction_id,)).fetchone()
            return dict(row) if row else None

    def update_interaction_feedback(
        self, interaction_id: int, rating: str, correction: str = ""
    ) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE interactions SET feedback_rating = ?, feedback_correction = ? WHERE id = ?",
                (rating, correction[:4000], interaction_id),
            )
            return cur.rowcount > 0

    def add_candidate(self, cand: dict[str, Any]) -> int:
        now = utc_now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO pending_candidates (
                    status, language, intent, question, question_examples_json,
                    keywords_json, answer, code_snippet, code_template,
                    min_sdk_version, max_sdk_version, source_interaction_id,
                    verification_status, verification_log, regression_report_json,
                    user_confirmed, rejection_reason, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cand.get("status", "pending"),
                    cand.get("language", "general"),
                    cand.get("intent", "general_qa"),
                    cand.get("question", ""),
                    json.dumps(cand.get("question_examples") or [], ensure_ascii=False),
                    json.dumps(cand.get("keywords") or [], ensure_ascii=False),
                    cand.get("answer", ""),
                    cand.get("code_snippet", ""),
                    cand.get("code_template", ""),
                    cand.get("min_sdk_version", ""),
                    cand.get("max_sdk_version", ""),
                    cand.get("source_interaction_id"),
                    cand.get("verification_status", "not_testable"),
                    cand.get("verification_log", ""),
                    json.dumps(cand.get("regression_report") or {}, ensure_ascii=False),
                    1 if cand.get("user_confirmed") else 0,
                    cand.get("rejection_reason", ""),
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid or 0)

    def _hydrate_candidate(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["question_examples"] = json.loads(d.pop("question_examples_json") or "[]")
        d["keywords"] = json.loads(d.pop("keywords_json") or "[]")
        d["regression_report"] = json.loads(d.pop("regression_report_json") or "{}")
        d["user_confirmed"] = bool(d.get("user_confirmed"))
        return d

    def get_candidate(self, candidate_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM pending_candidates WHERE id = ?", (candidate_id,)).fetchone()
            return self._hydrate_candidate(row) if row else None

    def list_candidates(self, status: str | None = "pending", limit: int = 30) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM pending_candidates WHERE status = ? ORDER BY id DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM pending_candidates ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [self._hydrate_candidate(r) for r in rows]

    def update_candidate_status(
        self,
        candidate_id: int,
        status: str,
        promoted_entry_id: str = "",
        rejection_reason: str = "",
        regression_report: dict[str, Any] | None = None,
        user_confirmed: bool | None = None,
    ) -> None:
        with self.connect() as conn:
            fields = ["status = ?", "updated_at = ?"]
            vals: list[Any] = [status, utc_now_iso()]
            if promoted_entry_id:
                fields.append("promoted_entry_id = ?")
                vals.append(promoted_entry_id)
            if rejection_reason:
                fields.append("rejection_reason = ?")
                vals.append(rejection_reason[:500])
            if regression_report is not None:
                fields.append("regression_report_json = ?")
                vals.append(json.dumps(regression_report, ensure_ascii=False))
            if user_confirmed is not None:
                fields.append("user_confirmed = ?")
                vals.append(1 if user_confirmed else 0)
            vals.append(candidate_id)
            conn.execute(f"UPDATE pending_candidates SET {', '.join(fields)} WHERE id = ?", vals)

    def record_eval(self, eval_report: dict[str, Any], verified_entries_count: int, passed_gate: bool = True, notes: str = "") -> int:
        m = eval_report.get("metrics") or {}
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO eval_history (
                    run_at, total_cases, precision_at_1, recall_at_k, coverage,
                    abstention_rate, abstain_accuracy, code_pass_rate,
                    hallucination_rate, calibration_error, verified_entries_count,
                    passed_gate, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    utc_now_iso(),
                    int(eval_report.get("total_cases", 0)),
                    float(m.get("precision_at_1", 0.0)),
                    float(m.get("recall_at_k", 0.0)),
                    float(m.get("coverage", 0.0)),
                    float(m.get("abstention_rate", 0.0)),
                    float(m.get("abstain_accuracy", 0.0)),
                    float(m.get("code_pass_rate", 0.0)),
                    float(m.get("hallucination_rate", 0.0)),
                    float(m.get("calibration_error", 0.0)),
                    int(verified_entries_count),
                    1 if passed_gate else 0,
                    notes[:400],
                ),
            )
            return int(cur.lastrowid or 0)

    def get_eval_history(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM eval_history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    def log_event(self, event_type: str, summary: str, details: dict[str, Any] | None = None) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO learning_events (event_type, summary, details_json, created_at) VALUES (?, ?, ?, ?)",
                (event_type, summary[:400], json.dumps(details or {}, ensure_ascii=False), utc_now_iso()),
            )
            return int(cur.lastrowid or 0)

    def get_recent_events(self, days: int = 7, limit: int = 40) -> list[dict[str, Any]]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM learning_events WHERE created_at >= ? ORDER BY id DESC LIMIT ?",
                (cutoff, limit),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d.pop("details_json") or "{}")
                out.append(d)
            return out

    def get_interaction_stats(self) -> dict[str, Any]:
        with self.connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM interactions").fetchone()[0]
            abstained = conn.execute("SELECT COUNT(*) FROM interactions WHERE abstained = 1").fetchone()[0]
            up_cnt = conn.execute("SELECT COUNT(*) FROM interactions WHERE feedback_rating IN ('up','confirm')").fetchone()[0]
            down_cnt = conn.execute("SELECT COUNT(*) FROM interactions WHERE feedback_rating IN ('down','correct')").fetchone()[0]
            pending_cnt = conn.execute("SELECT COUNT(*) FROM pending_candidates WHERE status = 'pending'").fetchone()[0]
            promoted_cnt = conn.execute("SELECT COUNT(*) FROM pending_candidates WHERE status = 'promoted'").fetchone()[0]
            quarantined_cnt = conn.execute("SELECT COUNT(*) FROM pending_candidates WHERE status = 'quarantined'").fetchone()[0]
        return {
            "total_interactions": total,
            "abstained_count": abstained,
            "live_abstention_rate": round(abstained / total, 4) if total else 0.0,
            "positive_feedback": up_cnt,
            "negative_or_corrected_feedback": down_cnt,
            "pending_candidates": pending_cnt,
            "promoted_candidates": promoted_cnt,
            "quarantined_candidates": quarantined_cnt,
        }

    def checkpoint_wal(self, truncate: bool = True) -> dict[str, Any]:
        """Menjalankan WAL checkpoint agar file `learning.db-wal` tetap ramping."""
        mode = "TRUNCATE" if truncate else "PASSIVE"
        try:
            with self.connect() as conn:
                row = conn.execute(f"PRAGMA wal_checkpoint({mode});").fetchone()
            return {
                "ok": True,
                "mode": mode,
                "busy": int(row[0]) if row else 0,
                "log_frames": int(row[1]) if row else 0,
                "checkpointed_frames": int(row[2]) if row else 0,
            }
        except sqlite3.Error as exc:
            return {"ok": False, "mode": mode, "error": str(exc)}

    def prune_old_records(
        self,
        max_interactions: int = 5000,
        max_age_days: int = 90,
        max_events: int = 2000,
        max_eval_history: int = 200,
        vacuum: bool = False,
    ) -> dict[str, Any]:
        """Membersihkan baris lama di `learning.db` tanpa menghapus feedback/kandidat aktif.

        Aturan retensi aman:
        - `interactions` yang memiliki feedback/koreksi atau dirujuk `pending_candidates` dipertahankan.
        - `interactions` biasa di atas `max_age_days` atau di luar `max_interactions` terbaru dihapus.
        - `learning_events` dibatasi ke `max_events` baris terbaru.
        - `eval_history` dibatasi ke `max_eval_history` baris terbaru.
        - Kandidat `pending` & `quarantined` tidak pernah dihapus otomatis.
        """
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, int(max_age_days)))).isoformat()
        deleted_interactions = 0
        deleted_events = 0
        deleted_evals = 0

        with self.connect() as conn:
            # 1. Hapus interaksi lama tanpa feedback & tidak sedang dirujuk kandidat aktif
            cur1 = conn.execute(
                """
                DELETE FROM interactions
                WHERE created_at < ?
                  AND COALESCE(feedback_rating, '') = ''
                  AND COALESCE(feedback_correction, '') = ''
                  AND id NOT IN (
                      SELECT source_interaction_id FROM pending_candidates
                      WHERE source_interaction_id IS NOT NULL
                  )
                """,
                (cutoff,),
            )
            deleted_interactions += cur1.rowcount

            # 2. Batasi total jumlah baris interactions biasa ke max_interactions terbaru
            cur2 = conn.execute(
                """
                DELETE FROM interactions
                WHERE COALESCE(feedback_rating, '') = ''
                  AND COALESCE(feedback_correction, '') = ''
                  AND id NOT IN (
                      SELECT source_interaction_id FROM pending_candidates
                      WHERE source_interaction_id IS NOT NULL
                  )
                  AND id NOT IN (
                      SELECT id FROM interactions ORDER BY id DESC LIMIT ?
                  )
                """,
                (max(100, int(max_interactions)),),
            )
            deleted_interactions += cur2.rowcount

            # 3. Pangkas learning_events berlebih
            cur3 = conn.execute(
                """
                DELETE FROM learning_events
                WHERE id NOT IN (
                    SELECT id FROM learning_events ORDER BY id DESC LIMIT ?
                )
                """,
                (max(100, int(max_events)),),
            )
            deleted_events = cur3.rowcount

            # 4. Pangkas eval_history berlebih
            cur4 = conn.execute(
                """
                DELETE FROM eval_history
                WHERE id NOT IN (
                    SELECT id FROM eval_history ORDER BY id DESC LIMIT ?
                )
                """,
                (max(20, int(max_eval_history)),),
            )
            deleted_evals = cur4.rowcount

        total_deleted = deleted_interactions + deleted_events + deleted_evals
        if vacuum and total_deleted > 0:
            try:
                conn = self.connect()
                try:
                    conn.execute("VACUUM;")
                finally:
                    conn.close()
            except sqlite3.Error:
                pass
        wal_res = self.checkpoint_wal(truncate=True)
        return {
            "deleted_interactions": deleted_interactions,
            "deleted_events": deleted_events,
            "deleted_eval_history": deleted_evals,
            "total_deleted": total_deleted,
            "wal_checkpoint": wal_res,
        }

