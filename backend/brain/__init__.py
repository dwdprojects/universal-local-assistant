"""Brain Provider Abstraction (Bagian 5): Slot otak modular dengan default `from_scratch`.

Aturan isolasi (Bagian 0.4 & 5.3):
- `FromScratchProvider` adalah implementasi default (0 model pre-trained, 0 panggilan jaringan AI).
- `LocalLLMProvider` TIDAK di-import di sini; hanya di-load secara lazy oleh `BrainProviderRegistry`
  jika dan hanya jika user secara eksplisit mengaktifkan `brain.mode = "local_llm"`.
"""

from brain.provider import BrainAnswer, BrainProvider, FromScratchProvider
from brain.registry import BrainProviderRegistry, FORBIDDEN_PRETRAINED_MODULES

__all__ = [
    "BrainAnswer",
    "BrainProvider",
    "FromScratchProvider",
    "BrainProviderRegistry",
    "FORBIDDEN_PRETRAINED_MODULES",
]

