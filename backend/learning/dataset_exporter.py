"""Fine-Tuning Dataset Exporter (ChatML / Alpaca JSONL + Ollama Modelfile) dari Knowledge Base Terverifikasi.

Mengubah seluruh pengetahuan terverifikasi di `knowledge_base.json` + shard `backend/knowledge/*.jsonl`
menjadi dataset pelatihan standar siap LoRA Fine-Tuning (Unsloth / TRL / Axolotl / LLaMA-Factory
di Google Colab atau Kaggle GPU gratis), lalu menghasilkan template `Modelfile` untuk `ollama create`.

100% Python stdlib — tidak memuat library ML pre-trained apa pun.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from knowledge_base import KnowledgeBase
from template_engine import TemplateEngine

DEFAULT_SYSTEM_PROMPT = (
    "Anda adalah Universal Local Coding Assistant, asisten pemrograman ahli berbahasa Indonesia "
    "yang menjawab secara akurat, ringkas, terstruktur, lengkap dengan contoh kode valid dan sitasi sumber."
)


def _compose_assistant_output(entry: dict[str, Any], templates: TemplateEngine | None) -> str:
    answer = str(entry.get("answer") or "").strip()
    lang = str(entry.get("language") or "plaintext").strip().lower() or "plaintext"
    code = str(entry.get("code_snippet") or "").strip()
    if not code and entry.get("code_template") and templates is not None:
        try:
            code = templates.render(str(entry["code_template"]), {}).strip()
        except Exception:
            code = ""

    parts: list[str] = []
    if answer:
        parts.append(answer)
    if code:
        parts.append(f"```{lang}\n{code}\n```")
    source = str(entry.get("source") or "").strip()
    if source and source.lower() not in answer.lower():
        parts.append(f"*Sumber: {source}*")
    return "\n\n".join(parts).strip()


def _build_ollama_modelfile(gguf_filename: str = "./universal-coder-q4_k_m.gguf") -> str:
    return (
        f"# Ollama Modelfile untuk model hasil LoRA Fine-Tuning Universal Local Assistant\n"
        f"# 1. Latih LoRA memakai dataset JSONL (Unsloth/TRL di Colab/Kaggle) lalu export ke GGUF Q4_K_M\n"
        f"# 2. Jalankan: ollama create universal-coder -f Modelfile.universal-coder\n"
        f"FROM {gguf_filename}\n\n"
        f"PARAMETER temperature 0.25\n"
        f"PARAMETER num_ctx 4096\n"
        f"PARAMETER top_p 0.9\n\n"
        f'SYSTEM """{DEFAULT_SYSTEM_PROMPT}"""\n'
    )


def export_finetune_dataset(
    kb: KnowledgeBase,
    templates: TemplateEngine | None = None,
    output_path: str | Path | None = None,
    fmt: str = "chatml",
    verified_only: bool = True,
    languages: list[str] | None = None,
    max_examples_per_entry: int = 3,
    write_modelfile: bool = True,
) -> dict[str, Any]:
    """Mengekspor seluruh entri KB + shard `knowledge/*.jsonl` ke dataset JSONL siap LoRA fine-tuning."""
    norm_fmt = fmt.strip().lower() if fmt else "chatml"
    if norm_fmt not in ("chatml", "alpaca"):
        return {"ok": False, "error": f"Format tidak didukung: '{fmt}'. Gunakan 'chatml' atau 'alpaca'."}

    target = Path(output_path) if output_path else (BACKEND_DIR / "data" / "finetune" / f"ula_{norm_fmt}.jsonl")
    lang_filter = {x.strip().lower() for x in (languages or []) if x.strip()} or None

    records: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    langs_covered: set[str] = set()
    entries_exported = 0

    for entry in kb.get_all_entries():
        if entry.get("stale"):
            continue
        if verified_only and not entry.get("verified", True):
            continue
        lang = str(entry.get("language") or "general").strip().lower()
        if lang_filter and lang not in lang_filter:
            continue

        output_txt = _compose_assistant_output(entry, templates)
        if len(output_txt) < 30:
            continue

        q_examples = [str(q).strip() for q in (entry.get("question_examples") or []) if str(q).strip()]
        if not q_examples:
            fallback_q = f"Jelaskan tentang {entry.get('id', 'topik')} di {lang}"
            q_examples = [fallback_q]

        added_for_entry = False
        for q_text in q_examples[: max(1, int(max_examples_per_entry))]:
            dedup_key = (q_text.lower(), str(entry.get("id") or ""))
            if dedup_key in seen_pairs:
                continue
            seen_pairs.add(dedup_key)

            meta = {
                "entry_id": str(entry.get("id") or ""),
                "language": lang,
                "intent": str(entry.get("intent") or "general_qa"),
                "source": str(entry.get("source") or "Knowledge Base Lokal"),
            }
            if norm_fmt == "chatml":
                records.append(
                    {
                        "messages": [
                            {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
                            {"role": "user", "content": q_text},
                            {"role": "assistant", "content": output_txt},
                        ],
                        "metadata": meta,
                    }
                )
            else:
                records.append(
                    {
                        "instruction": q_text,
                        "input": f"Bahasa pemrograman target: {lang}" if lang != "general" else "",
                        "output": output_txt,
                        "metadata": meta,
                    }
                )
            added_for_entry = True

        if added_for_entry:
            entries_exported += 1
            langs_covered.add(lang)

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_suffix(".jsonl.tmp")
    lines = [json.dumps(rec, ensure_ascii=False) for rec in records]
    tmp_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    os.replace(tmp_path, target)

    modelfile_path = ""
    if write_modelfile:
        mf_target = target.parent / "Modelfile.universal-coder"
        mf_target.write_text(_build_ollama_modelfile(), encoding="utf-8")
        modelfile_path = str(mf_target)

    return {
        "ok": True,
        "format": norm_fmt,
        "output_path": str(target),
        "modelfile_path": modelfile_path,
        "entries_exported": entries_exported,
        "samples_count": len(records),
        "languages_covered": sorted(langs_covered),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Export KB Terverifikasi ke Dataset LoRA/GGUF JSONL")
    parser.add_argument("--format", choices=["chatml", "alpaca"], default="chatml", help="Format dataset output")
    parser.add_argument("--output", type=str, default="", help="Path file output .jsonl")
    parser.add_argument("--languages", type=str, default="", help="Filter bahasa dipisah koma (opsional)")
    parser.add_argument("--include-unverified", action="store_true", help="Sertakan entri belum terverifikasi")
    args = parser.parse_args()

    kb = KnowledgeBase(BACKEND_DIR / "knowledge_base.json")
    templates = TemplateEngine(BACKEND_DIR / "templates")
    langs = [x.strip().lower() for x in args.languages.split(",") if x.strip()] or None
    res = export_finetune_dataset(
        kb=kb,
        templates=templates,
        output_path=args.output or None,
        fmt=args.format,
        verified_only=not args.include_unverified,
        languages=langs,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

