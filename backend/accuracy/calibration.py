"""Kalibrasi Skor Keyakinan (Platt Sigmoid / Isotonic) & Gerbang ABSTAIN Ketat.

Tujuan (Bagian 1.3):
- Mengkalibrasi skor mentah retrieval/classifier agar merepresentasikan probabilitas kebenaran nyata.
- Menolak menjawab (ABSTAIN) ketika confidence < ambang ATAU bukti kurang — mencegah halusinasi
  di mode from-scratch, lalu menawarkan mode Teach / Confirm ke user.
- Menghitung Expected Calibration Error (ECE), coverage, dan abstention_rate.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class CalibrationDecision:
    """Keputusan akhir gerbang keyakinan (Jawab Terverifikasi vs ABSTAIN)."""

    raw_score: float
    calibrated_confidence: float
    abstain: bool
    verified_status: str  # 'verified' | 'unverified' | 'abstained'
    reason: str
    abstain_message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_score": round(self.raw_score, 4),
            "calibrated_confidence": round(self.calibrated_confidence, 4),
            "abstain": self.abstain,
            "verified_status": self.verified_status,
            "reason": self.reason,
        }


class ConfidenceCalibrator:
    """Kalibrator Platt-scaling ringan + penyimpanan parameter kalibrasi ke disk."""

    def __init__(
        self,
        state_path: str | Path | None = None,
        abstain_threshold: float = 0.48,
        min_content_score: float = 0.20,
    ) -> None:
        self.state_path = Path(state_path) if state_path else None
        self.abstain_threshold = abstain_threshold
        self.min_content_score = min_content_score
        # Parameter Platt sigmoid: p = 1 / (1 + exp(-(a * raw + b)))
        self.slope: float = 6.2
        self.intercept: float = -2.35
        self.fitted_samples: int = 0
        self._load()

    def _load(self) -> None:
        if self.state_path and self.state_path.exists():
            try:
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                self.slope = float(data.get("slope", self.slope))
                self.intercept = float(data.get("intercept", self.intercept))
                self.fitted_samples = int(data.get("fitted_samples", 0))
            except Exception:
                pass

    def _save(self) -> None:
        if not self.state_path:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps(
                    {
                        "slope": round(self.slope, 6),
                        "intercept": round(self.intercept, 6),
                        "fitted_samples": self.fitted_samples,
                        "abstain_threshold": self.abstain_threshold,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass

    def calibrate(self, raw_score: float) -> float:
        """Memetakan skor mentah [0, 1] ke probabilitas terkalibrasi [0, 1]."""
        x = max(0.0, min(1.0, float(raw_score)))
        z = max(-20.0, min(20.0, self.slope * x + self.intercept))
        return round(1.0 / (1.0 + math.exp(-z)), 4)

    def fit(self, raw_scores: list[float], labels: list[int]) -> dict[str, Any]:
        """Melatih parameter Platt scaling (logistic 1D via gradient descent deterministik)."""
        if len(raw_scores) < 6 or len(raw_scores) != len(labels) or len(set(labels)) < 2:
            return {"fitted": False, "samples": len(raw_scores), "slope": self.slope, "intercept": self.intercept}

        a, b = self.slope, self.intercept
        lr = 0.25
        n = len(raw_scores)
        for _ in range(250):
            grad_a = 0.0
            grad_b = 0.0
            for x, y in zip(raw_scores, labels):
                z = max(-20.0, min(20.0, a * x + b))
                p = 1.0 / (1.0 + math.exp(-z))
                diff = p - float(y)
                grad_a += diff * x
                grad_b += diff
            a -= lr * (grad_a / n + 0.01 * a)
            b -= lr * (grad_b / n)
        # Jaga agar kurva tetap monoton naik
        self.slope = max(1.0, min(14.0, a))
        self.intercept = max(-8.0, min(2.0, b))
        self.fitted_samples = n
        self._save()
        return {"fitted": True, "samples": n, "slope": round(self.slope, 4), "intercept": round(self.intercept, 4)}

    def decide(
        self,
        raw_score: float,
        content_score: float,
        evidence_count: int,
        evidence_verified: bool = True,
        query: str = "",
    ) -> CalibrationDecision:
        """Menentukan apakah sistem layak menjawab atau WAJIB ABSTAIN."""
        cal_conf = self.calibrate(raw_score)

        if evidence_count <= 0 or content_score < self.min_content_score:
            return CalibrationDecision(
                raw_score=raw_score,
                calibrated_confidence=min(cal_conf, 0.25),
                abstain=True,
                verified_status="abstained",
                reason="Bukti terindeks tidak mencukupi (content_score di bawah ambang).",
                abstain_message=(
                    "Saya belum punya data terverifikasi untuk ini.\n\n"
                    f"Pertanyaan `{query[:100]}` belum memiliki bukti yang cukup kuat di Knowledge Base lokal "
                    "maupun indeks SDK Anda (agar tidak mengarang jawaban, saya memilih **ABSTAIN**).\n\n"
                    "**Langkah selanjutnya:** Klik **Koreksi / Ajari Bot** (`/feedback` atau `/learn`) untuk "
                    "memberikan jawaban & kode yang benar agar diverifikasi lalu dipelajari secara permanen."
                ),
            )

        if cal_conf < self.abstain_threshold:
            return CalibrationDecision(
                raw_score=raw_score,
                calibrated_confidence=cal_conf,
                abstain=True,
                verified_status="abstained",
                reason=f"Confidence terkalibrasi ({cal_conf:.2f}) < ambang ({self.abstain_threshold:.2f}).",
                abstain_message=(
                    "Saya belum punya data terverifikasi untuk ini "
                    f"(keyakinan bukti hanya `{int(cal_conf * 100)}%`, di bawah ambang `{int(self.abstain_threshold * 100)}%`).\n\n"
                    "Silakan klik **Koreksi / Ajari Bot** untuk mengonfirmasi jawaban yang tepat."
                ),
            )

        return CalibrationDecision(
            raw_score=raw_score,
            calibrated_confidence=cal_conf,
            abstain=False,
            verified_status="verified" if evidence_verified else "unverified",
            reason="Lolos ambang kalibrasi dan memiliki bukti terindeks.",
        )

    @staticmethod
    def compute_ece(confidences: list[float], accuracies: list[int], n_bins: int = 5) -> float:
        """Menghitung Expected Calibration Error (ECE) pada [0, 1]."""
        if not confidences or len(confidences) != len(accuracies):
            return 0.0
        n = len(confidences)
        ece = 0.0
        for b in range(n_bins):
            lo = b / n_bins
            hi = (b + 1) / n_bins
            bucket = [
                (c, a)
                for c, a in zip(confidences, accuracies)
                if (lo <= c <= hi if b == n_bins - 1 else lo <= c < hi)
            ]
            if not bucket:
                continue
            avg_c = sum(c for c, _ in bucket) / len(bucket)
            avg_a = sum(a for _, a in bucket) / len(bucket)
            ece += (len(bucket) / n) * abs(avg_a - avg_c)
        return round(ece, 4)

