"""Konektor Opsional Local LLM via Ollama (100% di localhost, Flag-Controlled).

PENTING:
- Modul ini HANYA dipanggil bila user secara eksplisit mengaktifkan flag
  `engine_mode = "hybrid_llm"` atau `engine_mode = "compare"`.
- Saat `engine_mode = "classic"`, modul ini TIDAK pernah dipanggil (0% LLM).
- Hanya berkomunikasi ke Ollama lokal (`http://127.0.0.1:11434`), bukan AI cloud.
- Dioptimalkan untuk laptop CPU-only (context window & max token ringkas agar respons cepat).
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import time
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

try:
    from PIL import Image as _PILImage
except ImportError:  # pragma: no cover
    _PILImage = None  # type: ignore[assignment]

from domain_prompts import build_domain_system_prompt


LANG_ALIASES: dict[str, str] = {
    "kt": "kotlin",
    "kts": "kotlin",
    "py": "python",
    "py3": "python",
    "js": "javascript",
    "mjs": "javascript",
    "ts": "typescript",
    "flutter": "dart",
    "golang": "go",
    "htm": "html",
    "yml": "yaml",
    "rs": "rust",
    "cs": "csharp",
    "rb": "ruby",
    "ex": "elixir",
    "exs": "elixir",
    "c++": "cpp",
}

STAGEABLE_CODE_LANGS: set[str] = {
    "dart",
    "kotlin",
    "java",
    "python",
    "javascript",
    "typescript",
    "tsx",
    "jsx",
    "html",
    "css",
    "scss",
    "go",
    "rust",
    "php",
    "c",
    "cpp",
    "csharp",
    "swift",
    "ruby",
    "sql",
    "yaml",
    "json",
    "xml",
    "gradle",
    "groovy",
    "elixir",
}

PROSE_FENCE_LANGS: set[str] = {
    "",
    "bahasa",
    "indonesia",
    "indonesian",
    "id",
    "en",
    "english",
    "text",
    "txt",
    "plaintext",
    "plain",
    "markdown",
    "md",
    "output",
    "console",
    "log",
    "response",
    "jawaban",
    "chat",
}

SHELL_LANGS: set[str] = {"sh", "bash", "zsh", "shell", "cmd", "powershell", "ps1"}

_CODE_SYNTAX_HINT_RE = re.compile(
    r"(;|=>|->|\{\s*$|\bfun\b|\bdef\b|\bclass\b|\bimport\b|\bpackage\b|\bfunc\b|"
    r"\bconst\b|\bfinal\b|\bvar\b|\blet\b|\breturn\b|</?[a-zA-Z][\w-]*[^>]*>|@[A-Za-z]+)",
    re.MULTILINE,
)

_CASUAL_CHAT_RE = re.compile(
    r"^\s*(hai|halo|hello|hi|hey|selamat\s+(pagi|siang|sore|malam)|"
    r"apa\s+kabar|terima\s+kasih|makasih|thanks|ok|oke|siap|test|tes|"
    r"(halo|hello|hai)?\s*,?\s*apakah\s+(kamu\s+)?bisa\s+bahasa\s+indonesia|"
    r"bisa\s+bahasa\s+indonesia|siapa\s+kamu|kamu\s+siapa|kamu\s+bisa\s+apa)\s*[?!.]*\s*$",
    re.IGNORECASE,
)


def is_casual_conversation(message: str) -> bool:
    """Deteksi sapaan/percakapan ringan agar tidak salah membuat file kode baru."""
    return bool(_CASUAL_CHAT_RE.match((message or "").strip()))


def _clean_truncated_markdown(text: str) -> str:
    """Merapikan akhir respons yang terpotong batas token (`done_reason == 'length'`) agar tidak menyisakan `• **P`."""
    raw = (text or "").rstrip()
    if not raw:
        return ""
    # Jika di dalam blok kode yang belum ditutup, tutup bersih agar Markdown tidak rusak
    if raw.count("```") % 2 == 1:
        return raw + "\n```"
    lines = raw.splitlines()
    # Buang baris terakhir bila terlalu pendek/terputus di tengah token Markdown (mis. "- **P", "* **", "3. ")
    while len(lines) > 1:
        last = lines[-1].strip()
        if (
            len(last) <= 18
            and (last.startswith(("-", "*", "•")) or last.count("**") % 2 == 1 or not last.endswith((".", "!", "?", "`", ")")))
        ):
            lines.pop()
            continue
        if last.count("**") % 2 == 1 or last.count("`") % 2 == 1:
            lines.pop()
            continue
        break
    cleaned = "\n".join(lines).rstrip()
    if cleaned and not cleaned.endswith((".", "!", "?", "`", "```", ")")):
        cleaned += "..."
    return cleaned


def parse_llm_response(content: str, user_message: str = "") -> tuple[str, str, str]:
    """Memisahkan penjelasan dan blok kode asli dari output LLM.

    - Membuka (unwrap) blok palsu seperti ```bahasa atau ```text agar tampil sebagai teks biasa.
    - Tidak mengekstrak kode bila pertanyaan hanyalah sapaan biasa atau isi blok bukan sintaks kode.
    - Membiarkan perintah terminal (```bash/```sh) tetap di chat kecuali user minta skrip .sh.
    """
    raw = (content or "").strip()
    if not raw:
        return "", "", ""

    # 1. Unwrap semua blok non-kode (seperti ```bahasa ... ``` yang sering ditulis model kecil)
    def _unwrap_prose(match: re.Match[str]) -> str:
        tag = (match.group(1) or "").strip().lower()
        body = (match.group(2) or "").strip()
        if tag in PROSE_FENCE_LANGS:
            return body
        return match.group(0)

    normalized_text = re.sub(
        r"```([a-zA-Z0-9_+-]*)[ \t]*\r?\n(.*?)```",
        _unwrap_prose,
        raw,
        flags=re.DOTALL,
    ).strip()

    # 2. Jika percakapan/sapaan santai, jangan pernah staging file baru ke editor
    if is_casual_conversation(user_message):
        # Buka semua fence tersisa bila model masih membungkus balasan sapaan
        plain = re.sub(
            r"```[a-zA-Z0-9_+-]*[ \t]*\r?\n(.*?)```",
            lambda m: (m.group(1) or "").strip(),
            normalized_text,
            flags=re.DOTALL,
        ).strip()
        return plain, "", ""

    wants_shell_script = bool(
        re.search(r"\b(\.sh|script\s+bash|skrip\s+bash|buat\s+script\s+shell)\b", user_message, re.IGNORECASE)
    )

    # 3. Cari blok kode pemrograman asli pertama yang layak masuk editor
    extracted_code = ""
    extracted_lang = ""
    clean_answer = normalized_text

    for m in re.finditer(r"```([a-zA-Z0-9_+-]+)[ \t]*\r?\n(.*?)```", normalized_text, re.DOTALL):
        raw_tag = (m.group(1) or "").strip().lower()
        body = (m.group(2) or "").strip()
        norm_lang = LANG_ALIASES.get(raw_tag, raw_tag)

        if not body:
            continue
        if norm_lang in SHELL_LANGS and not wants_shell_script:
            continue
        if norm_lang not in STAGEABLE_CODE_LANGS and not (norm_lang in SHELL_LANGS and wants_shell_script):
            continue
        # Pastikan benar-benar terlihat seperti kode (bukan 1 kalimat bahasa alami)
        if len(body.splitlines()) == 1 and not _CODE_SYNTAX_HINT_RE.search(body):
            continue

        extracted_code = body
        extracted_lang = norm_lang
        clean_answer = (normalized_text[: m.start()] + normalized_text[m.end() :]).strip()
        clean_answer = re.sub(r"\n{3,}", "\n\n", clean_answer).strip()
        break

    if extracted_code and not clean_answer:
        clean_answer = f"Berikut kode `{extracted_lang}` yang disiapkan:"

    return clean_answer or normalized_text, extracted_code, extracted_lang


_VISION_MODEL_HINTS = ("vl", "vision", "llava", "moondream", "minicpm-v", "bakllava", "gemma3")
_VISION_MODEL_PRIORITY = ("qwen2.5vl", "llama3.2-vision", "gemma3", "minicpm-v", "llava", "moondream", "bakllava")


def is_vision_model(model_name: str) -> bool:
    """Mendeteksi apakah nama model Ollama mendukung input gambar langsung (multimodal)."""
    low = (model_name or "").lower()
    return any(hint in low for hint in _VISION_MODEL_HINTS)


def list_installed_ollama_models(
    ollama_url: str = "http://127.0.0.1:11434",
    timeout: float = 2.0,
) -> list[str]:
    """Mengambil daftar nama model yang sudah terinstall di Ollama lokal (`GET /api/tags`)."""
    endpoint = f"{ollama_url.rstrip('/')}/api/tags"
    try:
        req = Request(endpoint, method="GET")
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            models = data.get("models") or []
            return [str(m.get("name") or "").strip() for m in models if isinstance(m, dict) and m.get("name")]
    except Exception:
        return []


def pick_installed_vision_model(
    installed_models: list[str] | None = None,
    ollama_url: str = "http://127.0.0.1:11434",
) -> str | None:
    """Memilih model Vision lokal terbaik yang sudah terinstall di Ollama (prioritas akurasi UI/foto)."""
    models = installed_models if installed_models is not None else list_installed_ollama_models(ollama_url)
    vision_candidates = [m for m in models if is_vision_model(m)]
    if not vision_candidates:
        return None
    for pref in _VISION_MODEL_PRIORITY:
        for cand in vision_candidates:
            if pref in cand.lower():
                return cand
    return vision_candidates[0]


def pick_fast_cpu_helper_model(
    requested_model: str,
    installed_models: list[str] | None = None,
    ollama_url: str = "http://127.0.0.1:11434",
) -> str:
    """Memilih model 1.5B/2B ringan lokal (bila terinstall) untuk tugas translasi/ringkasan singkat di CPU (2.5x lebih cepat)."""
    low_req = (requested_model or "").lower()
    if any(tag in low_req for tag in (":0.5b", ":1b", ":1.5b", ":2b")):
        return requested_model
    models = installed_models if installed_models is not None else list_installed_ollama_models(ollama_url)
    for pref in ("qwen2.5-coder:1.5b", "qwen2.5:1.5b", "llama3.2:1b", "gemma2:2b"):
        for cand in models:
            if cand.lower().startswith(pref):
                return cand
    return requested_model


def _downscale_image_b64_for_vision(raw_b64: str, max_side: int = 768) -> str:
    """Memperkecil gambar resolusi tinggi (mis. 4 MB) ke maks 768px JPEG agar Vision LLM jauh lebih cepat di CPU."""
    clean = raw_b64.split(",", 1)[1] if "," in raw_b64 else raw_b64
    clean = clean.strip()
    if not clean or _PILImage is None:
        return clean
    try:
        raw_bytes = base64.b64decode(clean)
        with _PILImage.open(io.BytesIO(raw_bytes)) as im:
            rgb = im.convert("RGB")
            w, h = rgb.size
            if max(w, h) > max_side:
                resample = getattr(_PILImage, "Resampling", _PILImage).LANCZOS
                rgb.thumbnail((max_side, max_side), resample)
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=82, optimize=True)
            return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return clean


class LocalOllamaClient:
    """Klien ringan untuk Ollama lokal (`127.0.0.1:11434`) dengan proteksi timeout."""

    def __init__(self, base_url: str = "http://127.0.0.1:11434", timeout: int = 120) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def describe_images_with_vision(
        self,
        images_base64: list[str],
        vision_model: str,
        user_question: str = "",
        ollama_url: str | None = None,
    ) -> dict[str, Any]:
        """Tahap 1 Vision Eye: meminta model Vision lokal (mis. moondream/qwen2.5vl) mendeskripsikan isi gambar."""
        started = time.monotonic()
        is_moondream = "moondream" in (vision_model or "").lower()
        # Resolusi native encoder SigLIP moondream2 adalah 378x378; 384px jauh lebih cepat di CPU tanpa turun akurasi
        target_side = 384 if is_moondream else 768
        cleaned_imgs = [
            _downscale_image_b64_for_vision(b64, max_side=target_side)
            for b64 in (images_base64 or [])[:2]
            if b64 and b64.strip()
        ]
        if not cleaned_imgs:
            return {"ok": False, "error": "Tidak ada data gambar untuk diproses Vision LLM."}

        endpoint = f"{(ollama_url or self.base_url).rstrip('/')}/api/chat"
        # moondream2 sangat sensitif terhadap prompt panjang / kata "Question:" (bisa keluar token mentah "!!!IMAGE!!!")
        if is_moondream:
            vision_prompt = "Describe this image briefly and accurately."
        else:
            vision_prompt = (
                "Describe factually what you see in this image: main objects, scene, colors, "
                "UI layout/components (if it is an app or website screenshot), and any visible text."
            )
            if user_question.strip():
                safe_q = user_question.strip().replace("Question:", "").replace("question:", "")[:120]
                vision_prompt += f" Focus: {safe_q}"

        body = json.dumps(
            {
                "model": vision_model,
                "stream": False,
                "keep_alive": "15m",
                "messages": [
                    {
                        "role": "user",
                        "content": vision_prompt,
                        "images": cleaned_imgs,
                    }
                ],
                "options": {
                    "temperature": 0.1,
                    "num_ctx": 1024 if is_moondream else 2048,
                    "num_predict": 115 if is_moondream else 200,
                },
            }
        ).encode("utf-8")

        req = Request(
            endpoint,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                desc = ((data.get("message") or {}).get("content") or "").strip()
                elapsed_ms = int((time.monotonic() - started) * 1000)
                cleaned_alpha = re.sub(r"[^a-zA-Z0-9]+", "", desc)
                if not desc or "!!!IMAGE!!!" in desc or len(cleaned_alpha) < 12:
                    return {
                        "ok": False,
                        "vision_model": vision_model,
                        "error": f"Vision model `{vision_model}` mengembalikan respons tidak valid ({desc[:40]!r}).",
                    }
                return {
                    "ok": True,
                    "vision_model": vision_model,
                    "description": desc,
                    "latency_ms": elapsed_ms,
                }
        except Exception as exc:
            return {
                "ok": False,
                "vision_model": vision_model,
                "error": f"Gagal memanggil Vision model `{vision_model}`: {exc}",
            }

    def resolve_model_for_request(
        self,
        requested_model: str,
        has_images: bool = False,
        ollama_url: str | None = None,
        installed_models: list[str] | None = None,
    ) -> tuple[str, bool]:
        """Memilih model Ollama otomatis: tetap pakai model coder untuk teks, auto-switch ke model Vision lokal bila ada gambar."""
        if not has_images or is_vision_model(requested_model):
            return requested_model, is_vision_model(requested_model)
        vision_hit = pick_installed_vision_model(
            installed_models=installed_models,
            ollama_url=(ollama_url or self.base_url),
        )
        if vision_hit:
            return vision_hit, True
        return requested_model, False

    def generate(
        self,
        user_message: str,
        model: str = "qwen2.5-coder:1.5b",
        rag_context: str = "",
        ollama_url: str | None = None,
        history: list[dict[str, str]] | None = None,
        num_ctx: int = 2048,
        num_predict: int = 512,
        images_base64: list[str] | None = None,
        language_hint: str = "",
    ) -> dict[str, Any]:
        """Meminta penalaran dari model Ollama lokal dengan prompt domain (Flutter/Web/API) + RAG."""
        started = time.monotonic()
        endpoint = f"{(ollama_url or self.base_url).rstrip('/')}/api/chat"

        system_prompt = build_domain_system_prompt(
            message=user_message,
            language=language_hint,
            compact=num_ctx < 4096,
        )

        # Jaga memori percakapan lintas giliran agar tetap nyambung tanpa membebani CPU
        max_turns = 4 if num_ctx >= 4096 else 3
        u_cap = 320 if num_ctx >= 4096 else 200
        a_cap = 380 if num_ctx >= 4096 else 220

        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for turn in (history or [])[-max_turns:]:
            u_txt = str(turn.get("user") or "").strip()
            a_txt = str(turn.get("assistant") or "").strip()
            if u_txt:
                messages.append({"role": "user", "content": u_txt[:u_cap]})
            if a_txt:
                messages.append({"role": "assistant", "content": a_txt[:a_cap]})

        full_user = user_message
        rag_limit = 5500 if num_ctx >= 4096 else 1800
        if rag_context.strip() and not is_casual_conversation(user_message):
            full_user = (
                f"Konteks lokal yang relevan:\n"
                f"{rag_context[:rag_limit]}\n\n"
                f"Pertanyaan pengguna:\n"
                f"{user_message}"
            )

        user_msg_obj: dict[str, Any] = {"role": "user", "content": full_user}
        # Jika model Ollama mendukung Vision (mis. moondream, qwen2.5vl, llava, llama3.2-vision),
        # kirim juga gambar base64 mentah langsung lewat API multimodal Ollama!
        if images_base64 and is_vision_model(model):
            cleaned_imgs = [
                _downscale_image_b64_for_vision(b64, max_side=768)
                for b64 in images_base64[:2]
                if b64 and b64.strip()
            ]
            if cleaned_imgs:
                user_msg_obj["images"] = cleaned_imgs

        messages.append(user_msg_obj)

        # Optimasi kecepatan CPU: gunakan jumlah core fisik (~logical/2) agar tidak contention memory bandwidth
        logical_cpus = os.cpu_count() or 4
        cpu_threads = max(2, min(8, logical_cpus // 2 if logical_cpus >= 4 else logical_cpus))
        options: dict[str, Any] = {
            "temperature": 0.2,
            "num_ctx": int(max(1024, min(num_ctx, 16384))),
            "num_predict": int(max(220, min(num_predict, 4096))),
        }
        if num_ctx < 4096:
            options["num_thread"] = cpu_threads

        body = json.dumps(
            {
                "model": model,
                "stream": False,
                "keep_alive": "30m",
                "messages": messages,
                "options": options,
            }
        ).encode("utf-8")

        req = Request(
            endpoint,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                content = ((data.get("message") or {}).get("content") or "").strip()
                done_reason = str(data.get("done_reason") or "").strip().lower()
                elapsed_ms = int((time.monotonic() - started) * 1000)

                if done_reason == "length" and content:
                    content = _clean_truncated_markdown(content)

                clean_answer, extracted_code, extracted_lang = parse_llm_response(
                    content=content,
                    user_message=user_message,
                )

                return {
                    "ok": True,
                    "available": True,
                    "model": model,
                    "latency_ms": elapsed_ms,
                    "answer": clean_answer,
                    "code": extracted_code,
                    "code_language": extracted_lang,
                    "raw_content": content,
                }
        except URLError as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return {
                "ok": False,
                "available": False,
                "model": model,
                "latency_ms": elapsed_ms,
                "error": (
                    f"Ollama lokal tidak aktif di `{ollama_url or self.base_url}` ({exc.reason}).\n"
                    f"Jalankan di terminal: `ollama serve` lalu `ollama pull {model}`."
                ),
            }
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            err_txt = str(exc)
            if "timed out" in err_txt.lower() or isinstance(exc, TimeoutError):
                return {
                    "ok": False,
                    "available": True,
                    "model": model,
                    "latency_ms": elapsed_ms,
                    "error": (
                        f"Ollama model `{model}` melebihi batas waktu ({self.timeout} dtk) di CPU. "
                        "Biasanya terjadi saat model baru pertama kali dimuat ke RAM (cold-start) atau CPU sedang padat. "
                        "Coba kirim ulang sekali lagi (model kini sudah hangat di RAM), atau gunakan mode `Classic` untuk respons instan."
                    ),
                }
            return {
                "ok": False,
                "available": False,
                "model": model,
                "latency_ms": elapsed_ms,
                "error": f"Gagal memanggil Ollama model `{model}`: {exc}",
            }

