"""Evidence-Grounded Answering: Jawaban HANYA disusun dari bukti retrieved + sitasi versi SDK.

Aturan ketat (Bagian 1.2):
- Tidak pernah mengarang fakta atau API di luar bukti hasil `HybridRetriever`.
- Setiap jawaban menyertakan sitasi eksplisit `[Sumber: ... | SDK v...]`.
- Untuk kode: merender template deterministik (`TemplateEngine`) dengan penyisipan variabel aman
  (validasi regex identifier agar tidak menyisipkan sintaks rusak).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from accuracy.retriever import RetrievedEvidence
from template_engine import TemplateEngine


_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,60}$")


@dataclass
class GroundedAnswer:
    """Jawaban berbasis bukti yang terikat kuat pada sumber terindeks."""

    grounded: bool
    answer: str
    code: str
    code_language: str
    evidence_count: int
    top_score: float
    top_content_score: float
    citations: list[dict[str, Any]] = field(default_factory=list)
    deprecated_warnings: list[dict[str, str]] = field(default_factory=list)
    stale_warnings: list[str] = field(default_factory=list)
    primary_evidence_id: str = ""


class EvidenceGrounder:
    """Menyusun jawaban dan kode hanya dari bukti yang ditemukan HybridRetriever."""

    def __init__(self, templates: TemplateEngine) -> None:
        self.templates = templates

    @staticmethod
    def _sanitize_vars(raw_vars: dict[str, str] | None) -> dict[str, str]:
        safe: dict[str, str] = {}
        for k, v in (raw_vars or {}).items():
            val = str(v or "").strip()
            if not val:
                continue
            if k in ("class_name", "widget_name", "function_name", "feature_name", "model_name", "resource_name"):
                if _SAFE_IDENT_RE.match(val):
                    safe[k] = val
            elif len(val) <= 120 and "\n" not in val:
                safe[k] = val
        return safe

    def compose(
        self,
        evidence_list: list[RetrievedEvidence],
        extracted_vars: dict[str, str] | None = None,
        min_evidence_score: float = 0.26,
    ) -> GroundedAnswer:
        """Menyusun jawaban deterministik murni dari bukti teratas dengan sitasi eksplisit."""
        valid = [ev for ev in evidence_list if ev.score >= min_evidence_score and ev.content_score >= 0.16]
        if not valid:
            return GroundedAnswer(
                grounded=False,
                answer="",
                code="",
                code_language="plaintext",
                evidence_count=0,
                top_score=evidence_list[0].score if evidence_list else 0.0,
                top_content_score=evidence_list[0].content_score if evidence_list else 0.0,
            )

        primary = valid[0]
        safe_vars = self._sanitize_vars(extracted_vars)
        citations: list[dict[str, Any]] = []
        dep_warnings: list[dict[str, str]] = []
        stale_warnings: list[str] = []

        parts: list[str] = []
        ver_tag = f" | SDK v{primary.sdk_version}" if primary.sdk_version else ""
        parts.append(f"{primary.answer.strip()}\n\n*Sitasi bukti: [{primary.source_label}{ver_tag}]*")

        # Tambahkan bukti pendukung sekunder bila relevan tinggi & berbeda ID
        for sup in valid[1:3]:
            if sup.score >= 0.55 and sup.evidence_id != primary.evidence_id:
                s_ver = f" (SDK v{sup.sdk_version})" if sup.sdk_version else ""
                parts.append(f"- **Bukti pendukung** [{sup.source_label}{s_ver}]: {sup.answer.strip()[:220]}")

        for ev in valid[:3]:
            ver_suffix = f" [SDK {ev.sdk_version}]" if ev.sdk_version and ev.sdk_version not in ev.source_label else ""
            src_prefix = "" if ev.source_label.lower().startswith("sumber:") else "Sumber: "
            citations.append(
                {
                    "type": ev.source_type,
                    "evidence_id": ev.evidence_id,
                    "label": f"{src_prefix}{ev.source_label}{ver_suffix}",
                    "sdk_version": ev.sdk_version or None,
                    "score": round(ev.score, 4),
                    "verified": ev.verified,
                }
            )
            if ev.deprecated:
                sym_parts = ev.evidence_id.split(":")
                clean_sym = sym_parts[2] if len(sym_parts) >= 3 and sym_parts[0] == "sym" else ev.evidence_id
                dep_warnings.append(
                    {
                        "symbol": clean_sym,
                        "replacement": ev.deprecated_replacement or "Cek CHANGELOG SDK versi aktif.",
                        "source": ev.source_label,
                    }
                )
            if ev.version_stale and ev.stale_reason:
                stale_warnings.append(ev.stale_reason)

        # Kode: hanya dari template deterministik atau snippet terverifikasi di bukti utama
        code = ""
        code_lang = primary.language if primary.language not in ("", "general", "unknown") else "plaintext"
        if primary.code_template:
            try:
                rendered = self.templates.render(
                    primary.code_template,
                    variables=safe_vars,
                    language=primary.language if primary.language != "general" else None,
                )
                code = rendered["code"]
                code_lang = rendered["language"] or code_lang
            except Exception:
                code = primary.code_snippet
        elif primary.code_snippet:
            code = primary.code_snippet

        if stale_warnings:
            parts.append(f"\n> **Peringatan Versi SDK:** {stale_warnings[0]}")

        return GroundedAnswer(
            grounded=True,
            answer="\n\n".join(parts).strip(),
            code=code,
            code_language=code_lang,
            evidence_count=len(valid),
            top_score=primary.score,
            top_content_score=primary.content_score,
            citations=citations,
            deprecated_warnings=dep_warnings,
            stale_warnings=stale_warnings,
            primary_evidence_id=primary.evidence_id,
        )
