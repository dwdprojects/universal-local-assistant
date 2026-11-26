"""Klien LLM Lokal/LAN Berstandar OpenAI-Compatible (LM Studio, llama.cpp, vLLM, Ollama LAN /v1).

Tahap 3: Memungkinkan pengguna tetap 100% lokal di komputer sendiri ATAU terhubung ke PC/Server GPU
di jaringan lokal (LAN) dengan kecepatan tinggi — plus mendukung endpoint OpenAI-compatible kustom
bila user mengisi API key pribadi secara eksplisit.
"""

from __future__ import annotations

import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from local_llm_client import is_casual_conversation, parse_llm_response


def _probe_json(url: str, headers: dict[str, str] | None = None, timeout: float = 0.8) -> tuple[bool, Any]:
    req = Request(url, headers=headers or {}, method="GET")
    try:
        with urlopen(req, timeout=timeout) as resp:
            return True, json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return False, None


def probe_local_llm_providers(
    ollama_url: str = "http://127.0.0.1:11434",
    custom_base_url: str = "",
    custom_api_key: str = "",
) -> list[dict[str, Any]]:
    """Mendeteksi server AI lokal yang aktif di komputer / jaringan lokal (Ollama, LM Studio, llama.cpp)."""
    providers: list[dict[str, Any]] = []

    # 1. Ollama Lokal
    ol_base = (ollama_url or "http://127.0.0.1:11434").rstrip("/")
    ok_ol, data_ol = _probe_json(f"{ol_base}/api/tags")
    ol_models = [str(m.get("name")) for m in (data_ol or {}).get("models", []) if m.get("name")] if ok_ol else []
    providers.append(
        {
            "id": "ollama_local",
            "name": "Ollama Lokal",
            "base_url": f"{ol_base}/v1",
            "running": ok_ol,
            "models": ol_models,
            "note": "Engine Ollama bawaan di komputer ini (100% lokal).",
        }
    )

    # 2. LM Studio Lokal (port standar 1234)
    ok_lm, data_lm = _probe_json("http://127.0.0.1:1234/v1/models")
    lm_models = [str(m.get("id")) for m in (data_lm or {}).get("data", []) if m.get("id")] if ok_lm else []
    providers.append(
        {
            "id": "lm_studio",
            "name": "LM Studio (Local Server)",
            "base_url": "http://127.0.0.1:1234/v1",
            "running": ok_lm,
            "models": lm_models,
            "note": "Server lokal LM Studio (GGUF / MLX berkecepatan tinggi).",
        }
    )

    # 3. llama.cpp / vLLM Lokal (port standar 8080)
    ok_lc, data_lc = _probe_json("http://127.0.0.1:8080/v1/models")
    lc_models = [str(m.get("id")) for m in (data_lc or {}).get("data", []) if m.get("id")] if ok_lc else []
    providers.append(
        {
            "id": "llamacpp_local",
            "name": "llama.cpp / vLLM Local",
            "base_url": "http://127.0.0.1:8080/v1",
            "running": ok_lc,
            "models": lc_models,
            "note": "Server inferensi C++ murni sangat cepat di CPU/GPU lokal.",
        }
    )

    # 4. Custom Local / LAN GPU / BYOK OpenAI-Compatible
    c_url = (custom_base_url or "").strip().rstrip("/")
    if c_url:
        hdrs = {"Authorization": f"Bearer {custom_api_key.strip()}"} if custom_api_key.strip() else {}
        models_ep = c_url if c_url.endswith("/models") else f"{c_url}/models"
        ok_c, data_c = _probe_json(models_ep, headers=hdrs, timeout=1.5)
        c_models = [str(m.get("id")) for m in (data_c or {}).get("data", []) if m.get("id")] if ok_c else []
        providers.append(
            {
                "id": "custom_openai_compat",
                "name": "Custom Local / LAN / OpenAI-Compat",
                "base_url": c_url,
                "running": ok_c,
                "models": c_models[:20],
                "note": "Endpoint kustom (PC GPU LAN / vLLM / API OpenAI-compatible).",
            }
        )

    return providers


class OpenAICompatibleLLMClient:
    """Klien universal `/v1/chat/completions` untuk LM Studio, llama.cpp, vLLM, Ollama LAN, & BYOK."""

    def __init__(self, timeout: int = 90) -> None:
        self.timeout = timeout

    def generate(
        self,
        user_message: str,
        base_url: str,
        model: str,
        api_key: str = "",
        rag_context: str = "",
        history: list[dict[str, str]] | None = None,
        max_tokens: int = 1024,
    ) -> dict[str, Any]:
        started = time.monotonic()
        clean_base = (base_url or "").strip().rstrip("/")
        if not clean_base:
            return {
                "ok": False,
                "available": False,
                "model": model,
                "latency_ms": 0,
                "error": (
                    "URL Server AI Lokal/LAN (`externalLlmUrl`) belum diisi. "
                    "Contoh: `http://127.0.0.1:1234/v1` (LM Studio), `http://127.0.0.1:8080/v1` (llama.cpp), "
                    "atau `http://192.168.x.x:11434/v1` (Ollama di PC GPU LAN)."
                ),
            }

        endpoint = clean_base if clean_base.endswith("/chat/completions") else f"{clean_base}/chat/completions"

        system_prompt = (
            "Kamu adalah Coding Agent lokal serba bisa berbahasa Indonesia yang teliti, cepat, dan terstruktur "
            "(seperti Antigravity). Gunakan FAKTA WORKSPACE, HASIL CLI, HASIL BROWSER AGENT, dan REFERENSI WEB LIVE "
            "bila tersedia sebagai dasar jawaban yang akurat. Jangan mengarang error/baris kode yang tidak ada. "
            "Untuk percakapan biasa atau penjelasan konsep, jawab dengan teks biasa rapi tanpa fence kode palsu. "
            "Hanya keluarkan blok kode pemrograman asli (mis. ```dart, ```python, ```html) jika memang diminta membuat/memperbaiki kode."
        )

        messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        for turn in (history or [])[-4:]:
            u_txt = str(turn.get("user") or "").strip()
            a_txt = str(turn.get("assistant") or "").strip()
            if u_txt:
                messages.append({"role": "user", "content": u_txt[:350]})
            if a_txt:
                messages.append({"role": "assistant", "content": a_txt[:420]})

        full_user = user_message
        if rag_context.strip() and not is_casual_conversation(user_message):
            full_user = (
                f"Konteks & bukti nyata dari tools lokal:\n"
                f"{rag_context[:6500]}\n\n"
                f"Permintaan pengguna:\n"
                f"{user_message}"
            )
        messages.append({"role": "user", "content": full_user})

        payload = {
            "model": model or "qwen2.5-coder:1.5b",
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": int(max(160, min(max_tokens, 4096))),
            "stream": False,
        }
        headers = {"Content-Type": "application/json"}
        if (api_key or "").strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"

        req = Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                choices = data.get("choices") or []
                content = str(((choices[0] if choices else {}).get("message") or {}).get("content") or "").strip()
                elapsed_ms = int((time.monotonic() - started) * 1000)
                clean_answer, extracted_code, extracted_lang = parse_llm_response(
                    content=content,
                    user_message=user_message,
                )
                return {
                    "ok": True,
                    "available": True,
                    "model": str(data.get("model") or model),
                    "latency_ms": elapsed_ms,
                    "answer": clean_answer,
                    "code": extracted_code,
                    "code_language": extracted_lang,
                    "raw_content": content,
                }
        except HTTPError as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="ignore")[:220]
            except Exception:
                pass
            return {
                "ok": False,
                "available": True,
                "model": model,
                "latency_ms": elapsed_ms,
                "error": f"Server OpenAI-compatible mengembalikan HTTP {exc.code} di `{endpoint}`: {detail or exc.reason}",
            }
        except URLError as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return {
                "ok": False,
                "available": False,
                "model": model,
                "latency_ms": elapsed_ms,
                "error": (
                    f"Server AI Lokal/LAN di `{clean_base}` belum aktif ({exc.reason}). "
                    "Pastikan LM Studio / llama.cpp / Ollama server menyala dan URL sudah benar."
                ),
            }
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return {
                "ok": False,
                "available": False,
                "model": model,
                "latency_ms": elapsed_ms,
                "error": f"Gagal memanggil server LLM `{clean_base}`: {exc}",
            }

