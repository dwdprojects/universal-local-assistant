"""Interface `BrainProvider` dan implementasi default `FromScratchProvider` (Bagian 5.1).

`FromScratchProvider` 100% bebas model pre-trained dan bebas koneksi jaringan AI:
- Mengandalkan bukti hasil `HybridRetriever` (exact symbol + BM25 + TF-IDF + rapidfuzz).
- Menyusun jawaban ketat dari bukti melalui `EvidenceGrounder` + sitasi versi SDK.
- Menerapkan gerbang ABSTAIN terkalibrasi via `ConfidenceCalibrator`.
- Menjalankan verifikasi deterministik via `CodeVerifier` & `FactVerifier`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from accuracy.calibration import ConfidenceCalibrator
from accuracy.grounding import EvidenceGrounder
from accuracy.retriever import RetrievedEvidence
from verification.code_verifier import CodeVerifier
from verification.fact_verifier import FactVerifier


@dataclass
class BrainAnswer:
    """Output standar dari setiap `BrainProvider.answer(query, context, evidence)`."""

    text: str
    code: str
    code_language: str
    confidence: float
    raw_score: float
    sources: list[dict[str, Any]] = field(default_factory=list)
    abstained: bool = False
    verified_status: str = "unverified"  # 'verified' | 'unverified' | 'abstained'
    reason: str = ""
    deprecated_warnings: list[dict[str, str]] = field(default_factory=list)
    stale_warnings: list[str] = field(default_factory=list)
    primary_evidence_id: str = ""
    verification: dict[str, Any] = field(default_factory=dict)
    provider_mode: str = "from_scratch"
    model_used: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "code": self.code,
            "code_language": self.code_language,
            "confidence": round(self.confidence, 4),
            "raw_score": round(self.raw_score, 4),
            "sources": self.sources,
            "abstained": self.abstained,
            "verified_status": self.verified_status,
            "reason": self.reason,
            "deprecated_warnings": self.deprecated_warnings,
            "stale_warnings": self.stale_warnings,
            "primary_evidence_id": self.primary_evidence_id,
            "verification": self.verification,
            "provider_mode": self.provider_mode,
            "model_used": self.model_used,
        }


class BrainProvider(ABC):
    """Kontrak antarmuka untuk semua implementasi penyusun jawaban (otak)."""

    @property
    @abstractmethod
    def mode_name(self) -> str:
        """Nama mode penyedia (`from_scratch` atau `local_llm`)."""

    @property
    @abstractmethod
    def uses_pretrained_model(self) -> bool:
        """True hanya untuk penyedia yang memakai bobot pre-trained."""

    @abstractmethod
    def answer(
        self,
        query: str,
        context: dict[str, Any],
        evidence: list[RetrievedEvidence],
    ) -> BrainAnswer:
        """Menghasilkan jawaban berbasis bukti `evidence` hasil HybridRetriever."""


class FromScratchProvider(BrainProvider):
    """Penyedia jawaban default 100% from-scratch (retrieval + template + grounding + abstain)."""

    def __init__(
        self,
        grounder: EvidenceGrounder,
        calibrator: ConfidenceCalibrator,
        code_verifier: CodeVerifier,
        fact_verifier: FactVerifier,
    ) -> None:
        self.grounder = grounder
        self.calibrator = calibrator
        self.code_verifier = code_verifier
        self.fact_verifier = fact_verifier

    @property
    def mode_name(self) -> str:
        return "from_scratch"

    @property
    def uses_pretrained_model(self) -> bool:
        return False

    def answer(
        self,
        query: str,
        context: dict[str, Any],
        evidence: list[RetrievedEvidence],
    ) -> BrainAnswer:
        extracted_vars = context.get("extracted_vars") or {}
        active_sdk_version = str(context.get("active_sdk_version") or "").strip()
        language_hint = str(context.get("language") or "plaintext").strip() or "plaintext"

        grounded = self.grounder.compose(
            evidence_list=evidence,
            extracted_vars=extracted_vars,
        )
        primary_verified = bool(evidence[0].verified) if evidence else False
        decision = self.calibrator.decide(
            raw_score=grounded.top_score,
            content_score=grounded.top_content_score,
            evidence_count=grounded.evidence_count,
            evidence_verified=primary_verified,
            query=query,
        )

        if decision.abstain or not grounded.grounded:
            return BrainAnswer(
                text=decision.abstain_message or "Saya belum punya data terverifikasi untuk ini.",
                code="",
                code_language=language_hint if language_hint != "unknown" else "plaintext",
                confidence=decision.calibrated_confidence,
                raw_score=decision.raw_score,
                sources=[],
                abstained=True,
                verified_status="abstained",
                reason=decision.reason,
                provider_mode=self.mode_name,
            )

        # Jalankan verifikasi deterministik (CodeVerifier + FactVerifier) pada hasil grounded
        code_res = self.code_verifier.verify(grounded.code, grounded.code_language)
        primary_ev = evidence[0] if evidence else None
        fact_res = self.fact_verifier.verify(
            answer_text=grounded.answer,
            code=grounded.code,
            language=grounded.code_language,
            min_sdk_version=primary_ev.min_sdk_version if primary_ev else "",
            max_sdk_version=primary_ev.max_sdk_version if primary_ev else "",
        )

        dep_warnings = list(grounded.deprecated_warnings)
        existing_dep_syms = {d.get("symbol") for d in dep_warnings}
        for dep in fact_res.deprecated_symbols:
            if dep.get("symbol") not in existing_dep_syms:
                dep_warnings.append(
                    {
                        "symbol": str(dep.get("symbol", "")),
                        "replacement": str(dep.get("replacement", "")),
                        "source": str(dep.get("source", "SDK Index")),
                    }
                )

        verified_status = decision.verified_status
        final_text = grounded.answer
        if code_res.status == "failed":
            verified_status = "unverified"
            final_text += (
                f"\n\n⚠️ **Peringatan Verifikasi Kode (`{code_res.tool}`)**: "
                f"Snippet gagal lolos pengecekan sintaks otomatis (`{code_res.log[:160]}`)."
            )
        elif code_res.status == "passed" and primary_verified:
            verified_status = "verified"

        return BrainAnswer(
            text=final_text,
            code=grounded.code,
            code_language=grounded.code_language,
            confidence=decision.calibrated_confidence,
            raw_score=decision.raw_score,
            sources=grounded.citations,
            abstained=False,
            verified_status=verified_status,
            reason=decision.reason,
            deprecated_warnings=dep_warnings,
            stale_warnings=grounded.stale_warnings,
            primary_evidence_id=grounded.primary_evidence_id,
            verification={
                "code": code_res.to_dict(),
                "facts": fact_res.to_dict(),
            },
            provider_mode=self.mode_name,
        )

