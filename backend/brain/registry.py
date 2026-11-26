"""Registry & Isolation Guard untuk `BrainProvider` (Bagian 5.3).

Menjaga aturan ketat:
- Default `brain.mode = "from_scratch"` (persisted di `data/brain_mode.json`).
- Saat `mode == "from_scratch"`:
  1. `LocalLLMProvider` TIDAK di-instansiasi dan tidak di-import.
  2. `check_from_scratch_isolation()` memverifikasi tidak ada library model pre-trained
     (`transformers`, `torch`, `llama_cpp`, `ctransformers`, `vllm`, `openai`, `anthropic`,
     `google.generativeai`) yang dimuat di `sys.modules` dan tidak ada provider pre-trained aktif.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from brain.provider import BrainProvider, FromScratchProvider


VALID_BRAIN_MODES = ("from_scratch", "local_llm")

FORBIDDEN_PRETRAINED_MODULES: tuple[str, ...] = (
    "transformers",
    "torch",
    "tensorflow",
    "llama_cpp",
    "ctransformers",
    "vllm",
    "gpt4all",
    "openai",
    "anthropic",
    "google.generativeai",
    "google.genai",
    "sentence_transformers",
)


class BrainProviderRegistry:
    """Mengelola konfigurasi `brain.mode` dan pergantian provider secara aman."""

    def __init__(
        self,
        from_scratch_provider: FromScratchProvider,
        config_path: str | Path | None = None,
    ) -> None:
        self.from_scratch_provider = from_scratch_provider
        self.config_path = Path(config_path) if config_path else None
        self._mode: str = "from_scratch"
        self._local_llm_backend: str = "ollama"
        self._local_llm_model: str = "qwen2.5-coder:1.5b"
        self._local_llm_url: str = "http://127.0.0.1:11434"
        self._local_llm_provider: BrainProvider | None = None
        self._load()

    @property
    def mode(self) -> str:
        return self._mode

    def _load(self) -> None:
        if not self.config_path or not self.config_path.exists():
            return
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            loaded_mode = str(data.get("mode") or "from_scratch").strip().lower()
            self._mode = loaded_mode if loaded_mode in VALID_BRAIN_MODES else "from_scratch"
            self._local_llm_backend = str(data.get("local_llm_backend") or "ollama").strip().lower()
            self._local_llm_model = str(data.get("local_llm_model") or "qwen2.5-coder:1.5b").strip()
            self._local_llm_url = str(data.get("local_llm_url") or "http://127.0.0.1:11434").strip()
        except Exception:
            self._mode = "from_scratch"

    def _save(self) -> None:
        if not self.config_path:
            return
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(
                json.dumps(
                    {
                        "mode": self._mode,
                        "local_llm_backend": self._local_llm_backend,
                        "local_llm_model": self._local_llm_model,
                        "local_llm_url": self._local_llm_url,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass

    def get_active_provider(self) -> BrainProvider:
        """Mengembalikan `FromScratchProvider` (default) atau `LocalLLMProvider` (hanya bila opt-in)."""
        if self._mode == "from_scratch":
            return self.from_scratch_provider

        # Lazy import hanya saat user eksplisit mengaktifkan `local_llm`
        if self._local_llm_provider is None:
            from brain.local_llm_provider import LocalLLMProvider

            self._local_llm_provider = LocalLLMProvider(
                fallback_provider=self.from_scratch_provider,
                code_verifier=self.from_scratch_provider.code_verifier,
                fact_verifier=self.from_scratch_provider.fact_verifier,
                backend=self._local_llm_backend,
                model=self._local_llm_model,
                base_url=self._local_llm_url,
            )
        return self._local_llm_provider

    def set_mode(
        self,
        mode: str,
        local_llm_backend: str | None = None,
        local_llm_model: str | None = None,
        local_llm_url: str | None = None,
    ) -> dict[str, Any]:
        norm = (mode or "").strip().lower()
        if norm not in VALID_BRAIN_MODES:
            return {
                "ok": False,
                "error": f"Mode tidak valid '{mode}'. Gunakan 'from_scratch' atau 'local_llm'.",
            }
        self._mode = norm
        if local_llm_backend:
            self._local_llm_backend = local_llm_backend.strip().lower()
        if local_llm_model:
            self._local_llm_model = local_llm_model.strip()
        if local_llm_url:
            self._local_llm_url = local_llm_url.strip()

        # Reset instance LLM lokal agar config baru dipakai atau memori dilepas saat kembali ke from_scratch
        self._local_llm_provider = None
        self._save()
        return {"ok": True, **self.get_status()}

    def check_from_scratch_isolation(self) -> dict[str, Any]:
        """Memverifikasi guard Bagian 5.3: zero pre-trained libraries & zero LLM provider saat from_scratch."""
        loaded_forbidden = [mod for mod in FORBIDDEN_PRETRAINED_MODULES if mod in sys.modules]
        active_provider = self.get_active_provider()
        is_isolated = (
            self._mode == "from_scratch"
            and not active_provider.uses_pretrained_model
            and self._local_llm_provider is None
            and len(loaded_forbidden) == 0
        )
        return {
            "mode": self._mode,
            "isolated": is_isolated,
            "uses_pretrained_model": active_provider.uses_pretrained_model,
            "local_llm_instantiated": self._local_llm_provider is not None,
            "loaded_pretrained_modules": loaded_forbidden,
        }

    def get_status(self) -> dict[str, Any]:
        active = self.get_active_provider()
        return {
            "mode": self._mode,
            "uses_pretrained_model": active.uses_pretrained_model,
            "local_llm": {
                "enabled": self._mode == "local_llm",
                "backend": self._local_llm_backend,
                "model": self._local_llm_model,
                "url": self._local_llm_url,
            },
            "isolation_guard": (
                self.check_from_scratch_isolation()
                if self._mode == "from_scratch"
                else {"mode": self._mode, "isolated": False, "note": "Opt-in local_llm mode active."}
            ),
            "notice": (
                "Mode default FROM-SCRATCH aktif (0 model pre-trained, 0 panggilan jaringan AI)."
                if self._mode == "from_scratch"
                else f"Mode OPT-IN LocalLLMProvider aktif ({self._local_llm_backend}:{self._local_llm_model}, lokal/offline — menggunakan bobot pre-trained open-weight)."
            ),
        }

