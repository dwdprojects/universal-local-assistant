"""Opt-in `LocalLLMProvider` (Bagian 5.2) — DEFAULT OFF.

Aturan ketat:
- Hanya diaktifkan secara eksplisit melalui `brain.mode = "local_llm"` (via `/brain-mode`
  atau command VS Code "Toggle Brain Mode").
- Hanya memanggil server LLM open-weight LOKAL/LAN (Ollama di `127.0.0.1:11434` atau
  llama.cpp server OpenAI-compatible di `127.0.0.1:8080/v1`). Menolak host cloud AI publik
  agar 100% offline/lokal.
- Sistem from-scratch (`HybridRetriever`, `CodeVerifier`, `FactVerifier`, `InteractionLogDB`)
  TETAP menjadi lapisan RAG, memori, dan verifikasi; LLM hanya generator di atas bukti.
- Output LLM yang gagal lolos `CodeVerifier` ditandai `unverified` dan TIDAK pernah
  dipromosikan otomatis ke knowledge permanen tanpa konfirmasi user.
"""

from __future__ import annotations

import ipaddress
import time
from typing import Any
from urllib.parse import urlparse

from accuracy.retriever import RetrievedEvidence
from brain.provider import BrainAnswer, BrainProvider, FromScratchProvider
from local_llm_client import LocalOllamaClient
from remote_llm_client import OpenAICompatibleLLMClient
from verification.code_verifier import CodeVerifier
from verification.fact_verifier import FactVerifier


RECOMMENDED_OPEN_WEIGHT_CODER_MODELS: list[dict[str, str]] = [
    {
        "backend": "ollama",
        "model": "qwen2.5-coder:1.5b",
        "ram_needed": "4-8 GB RAM (CPU ramah)",
        "install_cmd": "ollama pull qwen2.5-coder:1.5b",
    },
    {
        "backend": "ollama",
        "model": "qwen2.5-coder:7b",
        "ram_needed": "12-16 GB RAM / GPU 6-8 GB VRAM",
        "install_cmd": "ollama pull qwen2.5-coder:7b",
    },
    {
        "backend": "ollama",
        "model": "deepseek-coder-v2:16b-lite-instruct-q4_0",
        "ram_needed": "16+ GB RAM / GPU 12 GB VRAM",
        "install_cmd": "ollama pull deepseek-coder-v2:16b-lite-instruct-q4_0",
    },
    {
        "backend": "llama_cpp",
        "model": "qwen2.5-coder-7b-instruct-q4_k_m.gguf",
        "ram_needed": "8-12 GB RAM (llama-server --port 8080)",
        "install_cmd": "llama-server -m qwen2.5-coder-7b-instruct-q4_k_m.gguf --host 127.0.0.1 --port 8080",
    },
]

_BLOCKED_CLOUD_HOSTS = {
    "api.openai.com",
    "api.anthropic.com",
    "generativelanguage.googleapis.com",
    "api.groq.com",
    "api.together.xyz",
    "openrouter.ai",
    "api.mistral.ai",
    "api.deepseek.com",
}


def is_local_or_lan_url(url: str) -> bool:
    """Memastikan URL LLM benar-benar menunjuk ke localhost atau jaringan LAN privat (bukan AI cloud)."""
    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").strip().lower()
        if not host or host in _BLOCKED_CLOUD_HOSTS:
            return False
        if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
            return True
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


class LocalLLMProvider(BrainProvider):
    """Generator berbasis LLM open-weight lokal (Ollama / llama.cpp) di atas bukti terindeks."""

    def __init__(
        self,
        fallback_provider: FromScratchProvider,
        code_verifier: CodeVerifier,
        fact_verifier: FactVerifier,
        backend: str = "ollama",
        model: str = "qwen2.5-coder:1.5b",
        base_url: str = "http://127.0.0.1:11434",
    ) -> None:
        self.fallback_provider = fallback_provider
        self.code_verifier = code_verifier
        self.fact_verifier = fact_verifier
        self.backend = backend if backend in ("ollama", "llama_cpp") else "ollama"
        self.model = model or "qwen2.5-coder:1.5b"
        self.base_url = base_url or (
            "http://127.0.0.1:8080/v1" if self.backend == "llama_cpp" else "http://127.0.0.1:11434"
        )
        self._ollama = LocalOllamaClient()
        self._openai_compat = OpenAICompatibleLLMClient()

    @property
    def mode_name(self) -> str:
        return "local_llm"

    @property
    def uses_pretrained_model(self) -> bool:
        return True

    @staticmethod
    def _format_evidence_rag(evidence: list[RetrievedEvidence]) -> str:
        if not evidence:
            return "Tidak ada bukti lokal yang cocok di Knowledge Base maupun indeks SDK."
        lines: list[str] = ["Bukti Terindeks Lokal (WAJIB dijadikan dasar jawaban + cantumkan sumber):"]
        for idx, ev in enumerate(evidence[:4], 1):
            ver_tag = f" [SDK v{ev.sdk_version}]" if ev.sdk_version else ""
            lines.append(
                f"{idx}. [{ev.source_label}{ver_tag}] (skor={ev.score:.2f}, verified={ev.verified}): "
                f"{ev.answer[:320]}"
            )
            if ev.code_snippet:
                lines.append(f"   Contoh kode terindeks:\n```\n{ev.code_snippet[:400]}\n```")
        return "\n".join(lines)

    def answer(
        self,
        query: str,
        context: dict[str, Any],
        evidence: list[RetrievedEvidence],
    ) -> BrainAnswer:
        # 1. Validasi URL wajib lokal/LAN — tolak layanan AI cloud publik
        if not is_local_or_lan_url(self.base_url):
            fb = self.fallback_provider.answer(query, context, evidence)
            fb.text = (
                f"{fb.text}\n\n⚠️ **Guard LocalLLMProvider**: URL `{self.base_url}` ditolak karena bukan "
                "host lokal/LAN (cloud AI tidak diizinkan). Kembali ke jawaban `from_scratch`."
            ).strip()
            return fb

        rag_parts: list[str] = [self._format_evidence_rag(evidence)]
        extra_rag = str(context.get("extra_rag") or "").strip()
        if extra_rag:
            rag_parts.append(extra_rag)
        rag_context = "\n\n".join(rag_parts)

        lang_hint = str(context.get("language") or "general").strip()
        history = context.get("history") or []
        num_ctx = int(context.get("num_ctx") or 2048)
        num_predict = int(context.get("num_predict") or 512)
        images_b64 = context.get("images_base64") or []

        started = time.monotonic()
        if self.backend == "llama_cpp":
            res = self._openai_compat.generate(
                user_message=query,
                base_url=self.base_url,
                model=self.model,
                rag_context=rag_context,
                history=history,
                max_tokens=num_predict,
                language_hint=lang_hint,
            )
        else:
            eff_vis_model, _is_vis = self._ollama.resolve_model_for_request(
                requested_model=self.model,
                has_images=bool(images_b64),
                ollama_url=self.base_url,
            )
            res = self._ollama.generate(
                user_message=query,
                model=eff_vis_model,
                rag_context=rag_context,
                ollama_url=self.base_url,
                history=history,
                num_ctx=num_ctx,
                num_predict=num_predict,
                images_base64=images_b64,
                language_hint=lang_hint,
            )

        if not res.get("ok"):
            fb = self.fallback_provider.answer(query, context, evidence)
            fb.text = (
                f"{fb.text}\n\n**Catatan LocalLLMProvider (`{self.backend}:{self.model}`)**: "
                f"{res.get('error', 'Server LLM lokal tidak aktif.')} Menggunakan fallback `from_scratch`."
            ).strip()
            return fb

        latency_ms = res.get("latency_ms") or int((time.monotonic() - started) * 1000)
        code = str(res.get("code") or "")
        code_lang = str(res.get("code_language") or lang_hint or "plaintext")
        active_sdk_version = str(context.get("active_sdk_version") or "").strip()

        # Verifikasi deterministik pada output LocalLLMProvider (lapisan verifikasi tetap aktif!)
        code_res = self.code_verifier.verify(code, code_lang)
        fact_res = self.fact_verifier.verify(
            answer_text=str(res.get("answer") or ""),
            code=code,
            language=code_lang,
        )

        # Output LLM hanya diberi label `verified` bila didukung bukti lokal DAN lolos verifikasi kode;
        # jika tidak ada bukti / verifikasi gagal -> `unverified` (anti self-poisoning!)
        has_strong_evidence = bool(evidence and evidence[0].score >= 0.45)
        if code_res.status == "failed":
            verified_status = "unverified"
        elif code_res.status == "passed" and has_strong_evidence:
            verified_status = "verified"
        else:
            verified_status = "unverified"

        sources: list[dict[str, Any]] = [
            {
                "type": "local_llm",
                "label": f"Sumber: LocalLLMProvider ({self.backend}: {self.model}, {latency_ms} ms, open-weight lokal)",
                "sdk_version": active_sdk_version or None,
                "score": 0.85 if has_strong_evidence else 0.65,
                "verified": verified_status == "verified",
            }
        ]
        for ev in evidence[:3]:
            if ev.score >= 0.30:
                sources.append(
                    {
                        "type": ev.source_type,
                        "evidence_id": ev.evidence_id,
                        "label": ev.source_label + (f" [SDK {ev.sdk_version}]" if ev.sdk_version else ""),
                        "sdk_version": ev.sdk_version or None,
                        "score": round(ev.score, 4),
                        "verified": ev.verified,
                    }
                )

        answer_text = str(res.get("answer") or "").strip()
        if code_res.status == "failed":
            answer_text += (
                f"\n\n⚠️ **Verifikasi Kode (`{code_res.tool}`) Gagal**: `{code_res.log[:160]}`. "
                "Tinjau atau koreksi sebelum digunakan."
            )

        top_raw = evidence[0].score if evidence else 0.35
        conf = 0.82 if verified_status == "verified" else (0.58 if has_strong_evidence else 0.42)

        return BrainAnswer(
            text=answer_text,
            code=code,
            code_language=code_lang,
            confidence=conf,
            raw_score=top_raw,
            sources=sources,
            abstained=False,
            verified_status=verified_status,
            reason="Generated by opt-in LocalLLMProvider grounded on local evidence.",
            deprecated_warnings=[
                {
                    "symbol": str(d.get("symbol", "")),
                    "replacement": str(d.get("replacement", "")),
                    "source": str(d.get("source", "SDK Index")),
                }
                for d in fact_res.deprecated_symbols
            ],
            primary_evidence_id=evidence[0].evidence_id if evidence else "",
            verification={
                "code": code_res.to_dict(),
                "facts": fact_res.to_dict(),
            },
            provider_mode=self.mode_name,
            model_used=self.model,
        )

