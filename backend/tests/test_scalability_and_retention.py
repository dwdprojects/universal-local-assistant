"""Unit tests khusus Paket A: Skalabilitas HybridRetriever, Thread-Safety, Log Rotation, & Disk Retention."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from logging.handlers import RotatingFileHandler
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from accuracy.retriever import HybridRetriever, _BM25Index
from brain_manager import BrainManager
from db_manager import IndexDatabase
from knowledge_base import KnowledgeBase
from learning.interaction_log import InteractionLogDB
from nlp_engine import NLPEngine
from online_docs import OnlineDocsFetcher
from task_executor import TaskExecutor


class ScalabilityAndRetentionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ula_pkg_a_"))
        self.kb_copy = self.tmp / "knowledge_base.json"
        shutil.copy2(BACKEND_DIR / "knowledge_base.json", self.kb_copy)
        src_shards = BACKEND_DIR / "knowledge"
        if src_shards.exists():
            shutil.copytree(src_shards, self.tmp / "knowledge")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_bm25_inverted_index_matches_and_scales(self) -> None:
        """_BM25Index menggunakan inverted posting list dan memberi skor akurat pada korpus besar."""
        bm25 = _BM25Index()
        corpus = [f"dokumen dummy nomor {i} tentang catatan harian umum" for i in range(600)]
        corpus[420] = "flutter bloc cubit emit state management async await stream"
        corpus[555] = "python asyncio gather coroutine task concurrency"
        bm25.fit(corpus)

        self.assertIn("cubit", bm25.postings)
        self.assertEqual(len(bm25.postings["cubit"]), 1)
        self.assertEqual(bm25.postings["cubit"][0][0], 420)

        sparse = bm25.score_sparse("flutter bloc cubit emit")
        self.assertIn(420, sparse)
        self.assertNotIn(0, sparse)
        self.assertGreater(sparse[420], 0.3)

        dense = bm25.score_all("python asyncio coroutine")
        self.assertEqual(len(dense), 600)
        self.assertEqual(max(range(len(dense)), key=lambda i: dense[i]), 555)

    def test_02_hybrid_retriever_two_stage_no_limit_400_and_thread_safe(self) -> None:
        """HybridRetriever mengindeks >400 docs SQLite, 2-stage rerank, dan aman saat rebuild paralel."""
        kb = KnowledgeBase(self.kb_copy)
        db = IndexDatabase(self.tmp / "index.db")

        # Sisipkan 450 dokumen lokal untuk membuktikan batas LIMIT 400 sudah dihapus
        for i in range(450):
            db.upsert_document(
                title=f"Local Guide #{i}" if i != 445 else "HyperNovaSpecialWidget Architecture",
                language="dart",
                source_name="Flutter SDK Docs",
                sdk_version="3.24.0",
                doc_type="sdk",
                file_path=f"/fake/sdk/doc_{i}.md",
                file_hash=f"hash_{i}",
                content=f"Panduan umum nomor {i}" if i != 445 else "HyperNovaSpecialWidget merender layout responsif 120fps di Flutter.",
                code_examples=[],
            )

        retriever = HybridRetriever(kb=kb, db=db, max_indexed_docs=5000, candidate_pool_size=80)
        hits = retriever.retrieve("HyperNovaSpecialWidget layout responsif", language="dart", top_k=3)
        self.assertTrue(hits)
        self.assertIn("HyperNovaSpecialWidget", hits[0].answer)

        # Uji thread-safety: concurrent retrieve() + rebuild() + NLPEngine train()/analyze()
        nlp = NLPEngine(kb)
        errors: list[Exception] = []

        def _reader() -> None:
            try:
                for _ in range(15):
                    retriever.retrieve("buat stateful widget flutter", language="dart", top_k=3)
                    nlp.analyze("cara buat http request di python")
            except Exception as exc:
                errors.append(exc)

        def _writer() -> None:
            try:
                for _ in range(4):
                    retriever.rebuild()
                    nlp.train()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_reader) for _ in range(3)] + [threading.Thread(target=_writer)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        self.assertEqual(errors, [], f"Concurrent access error: {errors}")

    def test_03_task_executor_uses_rotating_file_handler(self) -> None:
        """TaskExecutor menggunakan RotatingFileHandler dengan batas ukuran & backupCount."""
        logger_name = "universal_assistant.task_executor"
        import logging

        logger = logging.getLogger(logger_name)
        old_handlers = list(logger.handlers)
        for h in old_handlers:
            logger.removeHandler(h)
        try:
            executor = TaskExecutor(log_file=self.tmp / "execution.log", default_workspace=self.tmp)
            self.assertTrue(executor.logger.handlers)
            handler = executor.logger.handlers[0]
            self.assertIsInstance(handler, RotatingFileHandler)
            self.assertEqual(handler.maxBytes, 5 * 1024 * 1024)
            self.assertEqual(handler.backupCount, 3)
        finally:
            for h in list(logger.handlers):
                logger.removeHandler(h)
                h.close()
            for h in old_handlers:
                logger.addHandler(h)

    def test_04_interaction_log_prune_preserves_feedback_and_checkpoints_wal(self) -> None:
        """InteractionLogDB.prune_old_records menghapus baris tua biasa tetapi melindungi feedback & kandidat aktif."""
        ldb = InteractionLogDB(self.tmp / "learning.db")
        id_with_fb = ldb.log_interaction(
            session_id="s1",
            query="pertanyaan penting berfeedback",
            language="python",
            intent="general_qa",
            topic="general",
            retrieved_sources=[],
            answer="jawaban",
            code="",
            confidence=0.8,
            abstained=False,
            verified_status="verified",
        )
        ldb.update_interaction_feedback(id_with_fb, rating="up")

        # Sisipkan 120 interaksi biasa lalu pangkas ke max_interactions=100
        for i in range(120):
            ldb.log_interaction(
                session_id="s2",
                query=f"query rutin #{i}",
                language="python",
                intent="general_qa",
                topic="general",
                retrieved_sources=[],
                answer="ok",
                code="",
                confidence=0.7,
                abstained=False,
                verified_status="unverified",
            )
        # Buat satu baris berumur 180 hari lalu
        with ldb.connect() as conn:
            conn.execute(
                "UPDATE interactions SET created_at = '2020-01-01T00:00:00+00:00' WHERE id = ?",
                (id_with_fb,),
            )

        res = ldb.prune_old_records(max_interactions=100, max_age_days=30, max_events=100, max_eval_history=20)
        self.assertGreaterEqual(res["deleted_interactions"], 20)
        self.assertTrue(res["wal_checkpoint"]["ok"])
        # Interaksi yang diberi feedback tetap aman meski berumur tua!
        self.assertIsNotNone(ldb.get_interaction(id_with_fb))

    def test_05_web_cache_and_brain_auto_prune_and_wal_checkpoint(self) -> None:
        """OnlineDocsFetcher, BrainManager, & IndexDatabase membersihkan cache/artifak usang & WAL."""
        # 1. Web cache auto-prune TTL & max_files
        fetcher = OnlineDocsFetcher(self.tmp / "web_cache", ttl_seconds=60, max_cache_files=20)
        old_file = fetcher.cache_dir / "expired_dummy.json"
        old_file.write_text('{"cached_at": 1, "data": {}}', encoding="utf-8")
        os.utime(old_file, (time.time() - 3600, time.time() - 3600))
        for i in range(25):
            p = fetcher.cache_dir / f"fresh_{i}.json"
            p.write_text('{"cached_at": 9999999999, "data": {}}', encoding="utf-8")
        removed = fetcher.prune_expired_cache(max_files=20)
        self.assertGreaterEqual(removed, 6)
        self.assertFalse(old_file.exists())
        self.assertLessEqual(len(list(fetcher.cache_dir.glob("*.json"))), 20)

        # 2. BrainManager tracks recordings + artifacts & auto_prune trims overflow
        bm = BrainManager(self.tmp)
        for i in range(8):
            bm.record_turn(f"sess_{i}", f"halo {i}", f"jawab {i}", language="python")
        rec_dir = self.tmp / "browser_recordings"
        rec_dir.mkdir(parents=True, exist_ok=True)
        for i in range(8):
            (rec_dir / f"rec_{i}.webm").write_bytes(b"0" * 512)
        art_dir = self.tmp / "html_artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        for i in range(14):
            (art_dir / f"report_{i}.html").write_text("<html>ok</html>", encoding="utf-8")

        stats = bm.get_cache_stats()
        self.assertGreater(stats["recordings_bytes"], 0)
        self.assertGreater(stats["artifacts_bytes"], 0)

        prune_res = bm.auto_prune(max_sessions=5, max_recordings=5, max_artifacts=10, keep_session_id="sess_0")
        self.assertGreaterEqual(prune_res["pruned_sessions"], 2)
        self.assertEqual(prune_res["pruned_recordings"], 3)
        self.assertEqual(prune_res["pruned_artifacts"], 4)
        self.assertTrue((bm.brain_dir / "sess_0").exists())

        # 3. IndexDatabase WAL checkpoint
        db = IndexDatabase(self.tmp / "idx.db")
        wal_res = db.checkpoint_wal(truncate=True)
        self.assertTrue(wal_res["ok"])
        self.assertEqual(wal_res["mode"], "TRUNCATE")


if __name__ == "__main__":
    unittest.main(verbosity=2)

