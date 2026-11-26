"""Evaluation Harness & Metrics Calculator (Bagian 4.2).

Menghitung metrik terukur pada `golden_set.json`:
- precision@1: proporsi kasus terjawab yang rank #1-nya persis cocok `expected_entry_id`.
- recall@k (k=3): proporsi kasus in-domain yang `expected_entry_id`-nya masuk top-k.
- abstention_rate: proporsi total kasus yang diputuskan ABSTAIN.
- abstain_accuracy: ketepatan ABSTAIN pada kasus `should_abstain=true`.
- code_pass_rate: proporsi kode testable yang LULUS `CodeVerifier`.
- hallucination_rate: proporsi kasus `should_abstain=true` yang tetap dijawab tanpa bukti valid.
- calibration_error: Expected Calibration Error (ECE).
- coverage: proporsi kasus in-domain yang berhasil dijawab (tidak abstain).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from accuracy.calibration import ConfidenceCalibrator
from accuracy.grounding import EvidenceGrounder
from accuracy.retriever import HybridRetriever
from verification.code_verifier import CodeVerifier


class EvaluationRunner:
    """Menjalankan evaluasi menyeluruh terhadap Golden Set lokal."""

    def __init__(
        self,
        retriever: HybridRetriever,
        grounder: EvidenceGrounder,
        calibrator: ConfidenceCalibrator,
        code_verifier: CodeVerifier,
        golden_set_path: str | Path,
    ) -> None:
        self.retriever = retriever
        self.grounder = grounder
        self.calibrator = calibrator
        self.code_verifier = code_verifier
        self.golden_set_path = Path(golden_set_path)

    def load_cases(self, language_filter: str | None = None) -> list[dict[str, Any]]:
        if not self.golden_set_path.exists():
            return []
        raw = json.loads(self.golden_set_path.read_text(encoding="utf-8"))
        cases = list(raw.get("cases", []))
        if language_filter:
            lf = language_filter.strip().lower()
            cases = [c for c in cases if str(c.get("language", "")).lower() == lf]
        return cases

    def run(
        self,
        language_filter: str | None = None,
        top_k: int = 3,
        verify_code: bool = True,
        active_sdk_versions: dict[str, str] | None = None,
        fit_calibrator: bool = False,
    ) -> dict[str, Any]:
        """Menjalankan eval pada golden set dan mengembalikan metrik lengkap + rincian per bahasa."""
        started = time.monotonic()
        cases = self.load_cases(language_filter=language_filter)
        if not cases:
            return {"ok": False, "error": "Golden set kosong atau tidak ditemukan.", "total_cases": 0}

        total = len(cases)
        in_domain_total = 0
        should_abstain_total = 0
        answered_in_domain = 0
        correct_at_1 = 0
        recall_hits = 0
        abstained_total = 0
        abstain_correct = 0
        hallucinations = 0
        code_tested = 0
        code_passed = 0

        cal_raw_scores: list[float] = []
        cal_confidences: list[float] = []
        cal_correct_flags: list[int] = []
        per_lang: dict[str, dict[str, int]] = {}
        failures: list[dict[str, Any]] = []
        verified_code_cache: dict[tuple[str, str], str] = {}

        for case in cases:
            lang = str(case.get("language", "general")).lower()
            query = str(case.get("query", ""))
            expected_id = str(case.get("expected_entry_id", ""))
            should_abstain = bool(case.get("should_abstain", False))

            lang_stat = per_lang.setdefault(
                lang,
                {"total": 0, "in_domain": 0, "correct_at_1": 0, "abstained": 0, "hallucinations": 0},
            )
            lang_stat["total"] += 1

            ev_list = self.retriever.retrieve(
                query=query,
                language=lang,
                active_sdk_versions=active_sdk_versions,
                top_k=max(top_k, 3),
            )
            grounded = self.grounder.compose(ev_list)
            decision = self.calibrator.decide(
                raw_score=grounded.top_score,
                content_score=grounded.top_content_score,
                evidence_count=grounded.evidence_count,
                evidence_verified=bool(ev_list[0].verified) if ev_list else False,
                query=query,
            )

            top_ids = [ev.evidence_id for ev in ev_list[:top_k]]
            top1_id = grounded.primary_evidence_id if not decision.abstain else ""

            if decision.abstain:
                abstained_total += 1
                lang_stat["abstained"] += 1

            if should_abstain:
                should_abstain_total += 1
                if decision.abstain:
                    abstain_correct += 1
                    cal_raw_scores.append(grounded.top_score)
                    cal_confidences.append(decision.calibrated_confidence)
                    cal_correct_flags.append(0)
                else:
                    hallucinations += 1
                    lang_stat["hallucinations"] += 1
                    cal_raw_scores.append(grounded.top_score)
                    cal_confidences.append(decision.calibrated_confidence)
                    cal_correct_flags.append(0)
                    failures.append(
                        {
                            "case_id": case.get("id"),
                            "type": "hallucination_should_abstain",
                            "query": query,
                            "got_id": top1_id,
                            "confidence": decision.calibrated_confidence,
                        }
                    )
            else:
                in_domain_total += 1
                lang_stat["in_domain"] += 1
                if expected_id in top_ids:
                    recall_hits += 1
                is_right = (not decision.abstain) and (top1_id == expected_id)
                cal_raw_scores.append(grounded.top_score)
                cal_confidences.append(decision.calibrated_confidence)
                cal_correct_flags.append(1 if is_right else 0)

                if not decision.abstain:
                    answered_in_domain += 1
                    if is_right:
                        correct_at_1 += 1
                        lang_stat["correct_at_1"] += 1
                    else:
                        failures.append(
                            {
                                "case_id": case.get("id"),
                                "type": "wrong_top1",
                                "query": query,
                                "expected_id": expected_id,
                                "got_id": top1_id,
                                "confidence": decision.calibrated_confidence,
                            }
                        )
                    # Verifikasi kode deterministik (di-cache per entry_id agar super cepat!)
                    if verify_code and grounded.code.strip():
                        cache_key = (top1_id, grounded.code_language)
                        if cache_key not in verified_code_cache:
                            vres = self.code_verifier.verify(grounded.code, grounded.code_language)
                            verified_code_cache[cache_key] = vres.status
                        v_st = verified_code_cache[cache_key]
                        if v_st in ("passed", "failed"):
                            code_tested += 1
                            if v_st == "passed":
                                code_passed += 1
                else:
                    failures.append(
                        {
                            "case_id": case.get("id"),
                            "type": "unexpected_abstain",
                            "query": query,
                            "expected_id": expected_id,
                            "confidence": decision.calibrated_confidence,
                        }
                    )

        fit_info = None
        if fit_calibrator:
            fit_info = self.calibrator.fit(cal_raw_scores, cal_correct_flags)

        precision_at_1 = (correct_at_1 / answered_in_domain) if answered_in_domain else 0.0
        recall_at_k = (recall_hits / in_domain_total) if in_domain_total else 0.0
        coverage = (answered_in_domain / in_domain_total) if in_domain_total else 0.0
        abstention_rate = (abstained_total / total) if total else 0.0
        abstain_accuracy = (abstain_correct / should_abstain_total) if should_abstain_total else 1.0
        hallucination_rate = (hallucinations / should_abstain_total) if should_abstain_total else 0.0
        code_pass_rate = (code_passed / code_tested) if code_tested else 1.0
        ece = ConfidenceCalibrator.compute_ece(cal_confidences, cal_correct_flags)

        per_lang_summary = {
            lg: {
                **st,
                "precision_at_1": round(st["correct_at_1"] / max(1, st["in_domain"] - max(0, st["abstained"] - (st["total"] - st["in_domain"]))), 4),
            }
            for lg, st in per_lang.items()
        }

        return {
            "ok": True,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "total_cases": total,
            "in_domain_cases": in_domain_total,
            "should_abstain_cases": should_abstain_total,
            "metrics": {
                "precision_at_1": round(precision_at_1, 4),
                "recall_at_k": round(recall_at_k, 4),
                "coverage": round(coverage, 4),
                "abstention_rate": round(abstention_rate, 4),
                "abstain_accuracy": round(abstain_accuracy, 4),
                "code_pass_rate": round(code_pass_rate, 4),
                "hallucination_rate": round(hallucination_rate, 4),
                "calibration_error": round(ece, 4),
                "code_tested": code_tested,
                "code_passed": code_passed,
            },
            "per_language": per_lang_summary,
            "calibrator_fit": fit_info,
            "failures": failures[:15],
        }

