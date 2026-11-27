"""Conversation Context Resolver — Kontinuitas Penalaran Lintas Giliran ("Nyambung").

Memastikan pertanyaan lanjutan pengguna di dalam satu sesi chat tetap tersambung dengan
giliran sebelumnya, baik pada mode `from_scratch` maupun opt-in `local_llm`:
- Mendeteksi pertanyaan lanjutan eksplisit/implisit (`lanjutkan`, `tambahkan`, `ubah jadi ...`,
  `bagaimana dengan ...`, `jelaskan bagian ...`, `yang tadi`, `contoh lainnya`).
- Memperkaya query retrieval dengan bahasa & topik/simbol kunci dari giliran sebelumnya HANYA
  ketika benar-benar lanjutan (tidak pernah mencemari pertanyaan baru/independen atau query
  out-of-domain agar gerbang ABSTAIN tetap jujur!).
- Menyediakan `previous_code_excerpt` + ringkasan giliran terakhir untuk lapisan RAG
  `LocalLLMProvider` agar penalaran lanjutan tetap koheren.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


_FOLLOWUP_TRIGGER_RE = re.compile(
    r"\b(?:lanjut(?:kan|in)?|terus(?:kan)?|tambahi?n?|tambahkan|ubah\s+jadi|ganti\s+jadi|"
    r"yang\s+tadi|sebelumnya|di\s+atas|kode\s+tadi|bagian\s+itu|bagian\s+tersebut|"
    r"pakai\s+(?:dio|bloc|cubit|async|await|provider|riverpod|fastapi|express|axios|fetch)|"
    r"contoh\s+lain(?:nya)?|jelaskan\s+(?:lebih|bagian|detail)|gimana\s+kalau|bagaimana\s+jika|"
    r"bisa\s+ditambah|sekalian|sama\s+validasi|error\s+handling(?:nya)?|unit\s+test(?:nya)?)\b",
    re.IGNORECASE,
)

_EXPLICIT_NEW_LANG_RE = re.compile(
    r"\b(?:dart|flutter|python|pytest|fastapi|django|javascript|nodejs|typescript|nextjs|react|"
    r"golang|\bgo\b|rust|kotlin|kmp|kmm|java|spring|swift|swiftui|elixir|php|laravel|html|css)\b",
    re.IGNORECASE,
)

_EXPLICIT_PREV_REF_RE = re.compile(
    r"\b(?:yang\s+tadi|sebelumnya|di\s+atas|kode\s+tadi|bagian\s+itu|bagian\s+tersebut|"
    r"ubah\s+jadi|ganti\s+jadi|konversi\s+ke|translate\s+ke)\b",
    re.IGNORECASE,
)

_CODE_SYMBOL_RE = re.compile(r"\b(?:class|def|func|fn|struct|interface|enum)\s+([A-Za-z_][A-Za-z0-9_]{2,40})")


@dataclass
class ResolvedTurnContext:
    """Hasil resolusi konteks percakapan multi-giliran."""

    is_followup: bool
    retrieval_query: str
    inherited_language: str | None
    previous_code_excerpt: str
    context_summary: str


class ConversationContextResolver:
    """Menyambungkan pertanyaan lanjutan dengan memori sesi `BrainManager` secara aman."""

    @staticmethod
    def _extract_key_symbols(code: str) -> list[str]:
        if not code:
            return []
        found = [m.group(1) for m in _CODE_SYMBOL_RE.finditer(code)]
        return list(dict.fromkeys(found))[:4]

    def resolve(
        self,
        message: str,
        session_mem: dict[str, Any],
        detected_language: str = "unknown",
    ) -> ResolvedTurnContext:
        raw = (message or "").strip()
        recent_msgs = list(session_mem.get("recent_messages") or [])
        last_lang = session_mem.get("last_language")
        last_topic = session_mem.get("last_topic")
        last_code = str(session_mem.get("last_code_excerpt") or "").strip()

        if not raw or not recent_msgs:
            return ResolvedTurnContext(
                is_followup=False,
                retrieval_query=raw,
                inherited_language=None,
                previous_code_excerpt="",
                context_summary="",
            )

        last_turn = recent_msgs[-1]
        last_user_q = str(last_turn.get("user") or "").strip()
        last_ans = str(last_turn.get("assistant") or "").strip()

        has_explicit_followup = bool(_FOLLOWUP_TRIGGER_RE.search(raw))
        has_prev_ref = bool(_EXPLICIT_PREV_REF_RE.search(raw))
        switched_language = bool(
            detected_language not in ("unknown", "general", "")
            and last_lang
            and last_lang not in ("unknown", "general", "")
            and detected_language != last_lang
        )
        has_new_lang = bool(_EXPLICIT_NEW_LANG_RE.search(raw)) or switched_language
        word_count = len(raw.split())

        # Jika user jelas berpindah bahasa pemrograman (mis. dari Dart -> Python pytest / Kotlin KMP)
        # tanpa merujuk eksplisit ke kode sebelumnya ("kode tadi", "ubah jadi"), perlakukan sebagai topik baru!
        if switched_language and not has_prev_ref:
            is_followup = False
        else:
            # Hanya anggap follow-up bila ada penanda lanjutan ATAU pesan sangat singkat (<= 5 kata)
            # tanpa menyebutkan bahasa baru dan masih berada pada konteks sesi yang sama.
            is_followup = has_explicit_followup or (
                word_count <= 5
                and not has_new_lang
                and detected_language in ("unknown", "general", last_lang)
                and bool(re.search(r"\b(?:nya|itu|ini|lagi|dong|aja|saja|detail|lengkap|validasi|test)\b", raw, re.IGNORECASE))
            )

        if not is_followup:
            return ResolvedTurnContext(
                is_followup=False,
                retrieval_query=raw,
                inherited_language=None,
                previous_code_excerpt=last_code[:600] if last_code else "",
                context_summary="",
            )

        inherited_lang = last_lang if (not has_new_lang and last_lang and last_lang != "unknown") else None
        key_syms = self._extract_key_symbols(last_code)

        # Perkaya query retrieval secara terukur (hanya bahasa + topik/simbol utama agar tidak noise)
        enrichment_tokens: list[str] = []
        if inherited_lang and inherited_lang.lower() not in raw.lower():
            enrichment_tokens.append(inherited_lang)
        if last_topic and last_topic not in ("general", "greeting", "utility") and last_topic.lower() not in raw.lower():
            enrichment_tokens.append(last_topic.replace("_", " "))
        for sym in key_syms[:2]:
            if sym.lower() not in raw.lower():
                enrichment_tokens.append(sym)
        # Jika query lanjutan sangat singkat ("lanjutkan", "contoh lainnya"), sertakan inti pertanyaan terakhir
        if word_count <= 4 and last_user_q:
            enrichment_tokens.append(last_user_q[:80])

        enriched_query = f"{raw} {' '.join(enrichment_tokens)}".strip() if enrichment_tokens else raw

        summary_lines = [
            f"Konteks Giliran Sebelumnya (agar jawaban nyambung):",
            f"- Pertanyaan sebelumnya: {last_user_q[:180]}",
            f"- Bahasa / Topik aktif: {inherited_lang or detected_language} / {last_topic or 'general'}",
        ]
        if last_ans:
            summary_lines.append(f"- Ringkasan jawaban sebelumnya: {last_ans[:240]}")
        if last_code:
            summary_lines.append(f"- Kode terakhir yang dihasilkan:\n```\n{last_code[:1000]}\n```")

        return ResolvedTurnContext(
            is_followup=True,
            retrieval_query=enriched_query,
            inherited_language=inherited_lang,
            previous_code_excerpt=last_code[:1200],
            context_summary="\n".join(summary_lines),
        )

