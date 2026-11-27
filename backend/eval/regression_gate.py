"""Regression Gate (Bagian 4.3): Memblokir batch pembelajaran bila menurunkan akurasi Golden Set.

Menguji kandidat entry baru pada salinan bayangan (shadow KnowledgeBase) sebelum menyentuh
`knowledge_base.json` produksi:
- Jika `precision@1` turun > toleransi, ATAU `code_pass_rate` turun, ATAU `hallucination_rate` naik,
  ATAU `recall@k` turun > toleransi -> REJECT & KARANTINA batch + kembalikan laporan diff lengkap.
"""

from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path
from typing import Any

from accuracy.calibration import ConfidenceCalibrator
from accuracy.grounding import EvidenceGrounder
from accuracy.retriever import HybridRetriever
from db_manager import IndexDatabase
from eval.metrics import EvaluationRunner
from knowledge_base import KnowledgeBase
from template_engine import TemplateEngine
from verification.code_verifier import CodeVerifier


class RegressionGate:
    """Gerbang regresi otomatis berbasis Golden Set untuk melindungi kualitas KB lokal."""

    def __init__(
        self,
        kb: KnowledgeBase,
        db: IndexDatabase,
        templates: TemplateEngine,
        calibrator: ConfidenceCalibrator,
        code_verifier: CodeVerifier,
        golden_set_path: str | Path,
        max_drop_tolerance: float = 0.005,
    ) -> None:
        self.kb = kb
        self.db = db
        self.templates = templates
        self.calibrator = calibrator
        self.code_verifier = code_verifier
        self.golden_set_path = Path(golden_set_path)
        self.max_drop_tolerance = max_drop_tolerance

    def evaluate_candidate_batch(
        self,
        candidate_entries: list[dict[str, Any]],
        active_sdk_versions: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Membandingkan metrik baseline vs shadow KB (+ candidate_entries) pada Golden Set."""
        # 1. Baseline pada KB aktif saat ini
        base_ret = HybridRetriever(self.kb, self.db)
        base_grounder = EvidenceGrounder(self.templates)
        base_runner = EvaluationRunner(
            retriever=base_ret,
            grounder=base_grounder,
            calibrator=self.calibrator,
            code_verifier=self.code_verifier,
            golden_set_path=self.golden_set_path,
        )
        baseline_eval = base_runner.run(verify_code=True, active_sdk_versions=active_sdk_versions)
        base_m = baseline_eval.get("metrics") or {}

        # 2. Shadow KB di direktori temporer (tidak menyentuh knowledge_base.json/shards asli!)
        with tempfile.TemporaryDirectory(prefix="ula_shadow_kb_") as tmp_dir:
            shadow_path = Path(tmp_dir) / "shadow_kb.json"
            shadow_data = copy.deepcopy(self.kb.data)
            shadow_entries = copy.deepcopy(self.kb.get_all_entries())
            for cand in candidate_entries:
                shadow_entries.append(dict(cand))
            shadow_data["entries"] = shadow_entries
            shadow_path.write_text(json.dumps(shadow_data, indent=2, ensure_ascii=False), encoding="utf-8")

            shadow_kb = KnowledgeBase(shadow_path)
            shadow_ret = HybridRetriever(shadow_kb, self.db)
            shadow_runner = EvaluationRunner(
                retriever=shadow_ret,
                grounder=base_grounder,
                calibrator=self.calibrator,
                code_verifier=self.code_verifier,
                golden_set_path=self.golden_set_path,
            )
            cand_eval = shadow_runner.run(verify_code=True, active_sdk_versions=active_sdk_versions)
            cand_m = cand_eval.get("metrics") or {}

        reasons: list[str] = []
        tol = self.max_drop_tolerance

        # Cek kode tiap kandidat secara langsung juga
        for cand in candidate_entries:
            snippet = str(cand.get("code_snippet") or "").strip()
            lang = str(cand.get("language") or "plaintext")
            if snippet:
                cv = self.code_verifier.verify(snippet, lang)
                if cv.status == "failed":
                    reasons.append(
                        f"Kode kandidat '{cand.get('id', '?')}' gagal verifikasi ({cv.tool}): {cv.log[:160]}"
                    )

        p1_delta = round(cand_m.get("precision_at_1", 0.0) - base_m.get("precision_at_1", 0.0), 4)
        rec_delta = round(cand_m.get("recall_at_k", 0.0) - base_m.get("recall_at_k", 0.0), 4)
        code_delta = round(cand_m.get("code_pass_rate", 1.0) - base_m.get("code_pass_rate", 1.0), 4)
        hal_delta = round(cand_m.get("hallucination_rate", 0.0) - base_m.get("hallucination_rate", 0.0), 4)

        if p1_delta < -tol:
            reasons.append(
                f"precision@1 turun dari {base_m.get('precision_at_1')} menjadi {cand_m.get('precision_at_1')} (delta {p1_delta})."
            )
        if rec_delta < -tol:
            reasons.append(
                f"recall@k turun dari {base_m.get('recall_at_k')} menjadi {cand_m.get('recall_at_k')} (delta {rec_delta})."
            )
        if code_delta < -tol:
            reasons.append(
                f"code_pass_rate turun dari {base_m.get('code_pass_rate')} menjadi {cand_m.get('code_pass_rate')} (delta {code_delta})."
            )
        if hal_delta > tol:
            reasons.append(
                f"hallucination_rate naik dari {base_m.get('hallucination_rate')} menjadi {cand_m.get('hallucination_rate')} (delta +{hal_delta})."
            )

        passed = len(reasons) == 0
        return {
            "passed": passed,
            "baseline_metrics": base_m,
            "candidate_metrics": cand_m,
            "deltas": {
                "precision_at_1": p1_delta,
                "recall_at_k": rec_delta,
                "code_pass_rate": code_delta,
                "hallucination_rate": hal_delta,
            },
            "reasons": reasons,
            "summary": (
                "LOLOS Regression Gate — tidak ada penurunan akurasi pada Golden Set."
                if passed
                else "DITOLAK / DIKARANTINA oleh Regression Gate: " + " | ".join(reasons)
            ),
        }

