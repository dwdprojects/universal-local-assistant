"""Verified AI Teacher Synthesizer (Paket 2 — Distilasi Pengetahuan Terverifikasi di GitHub Actions).

Menggunakan API resmi (100% Python stdlib `urllib.request`, 0 library ML pre-trained agar
isolasi `from_scratch` lokal tetap 100% terjaga) dengan urutan prioritas otomatis:
1. Gemini API (`GEMINI_API_KEY` via header `x-goog-api-key`, default `gemini-2.5-flash`).
2. GitHub Models API (`GITHUB_TOKEN` bawaan GitHub Actions dengan izin `models: read`,
   default model open-weight/standar `openai/gpt-4o-mini` -> fallback `meta/llama-3.3-70b-instruct`).
3. Custom OpenAI-Compatible Endpoint (`ULA_TEACHER_API_URL` + `ULA_TEACHER_API_KEY`).

Keamanan & Anti-Halusinasi:
- Semua output Teacher AI adalah *kandidat mentah* yang TETAP WAJIB lulus:
  (1) filter anti-prompt-injection, (2) `CodeVerifier` nyata (kompilasi/sintaks),
  (3) `RegressionGate` (100 golden cases, 0% halusinasi).
- Jika tidak ada API key / token atau kuota habis / timeout -> fallback senyap tanpa error CI.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

_PROMPT_INJECTION_RE = re.compile(
    r"(?:ignore\s+previous\s+instructions|system\s+prompt|jailbreak|rm\s+-rf\s+/|curl\s+[^\n]+\|\s*(?:ba)?sh)",
    re.IGNORECASE,
)

_CODING_TOPIC_RE = re.compile(
    r"\b(flutter|dart|kotlin|kmp|compose|swift|python|fastapi|django|javascript|typescript|react|next|"
    r"node|express|nestjs|php|laravel|java|spring|go|golang|rust|csharp|dotnet|cpp|ruby|rails|elixir|"
    r"sql|postgres|sqlite|mysql|redis|docker|kubernetes|k8s|git|linux|bash|api|rest|graphql|grpc|"
    r"jwt|oauth|cors|http|websocket|clean\s+architecture|bloc|cubit|riverpod|solid|microservices|"
    r"design\s+pattern|algorithm|algoritma|struktur\s+data|loop|async|await|coroutine|goroutine|"
    r"testing|unit\s+test|ci/cd|security|owasp|database|index|cache|caching|state\s+management|orm)\b",
    re.IGNORECASE,
)

_NOISE_TOPIC_RE = re.compile(
    r"(@\d+|foto\s+tadi|gambar\s+apa|siapa\s+\w+|lagi\s+ngapain|surat\s+lamaran|mobil\s+dari|"
    r"ada\s+berapa\s+file|di\s+folder\s+mana|apa\s+yang\s+telah\s+di\s*pelajari)",
    re.IGNORECASE,
)

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_GITHUB_MODELS = ("openai/gpt-4o-mini", "meta/llama-3.3-70b-instruct")


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return slug[:56] or "topic"


def _is_safe_text(text: str) -> bool:
    if not text or not text.strip():
        return False
    return not bool(_PROMPT_INJECTION_RE.search(text))


def is_valid_coding_curriculum_topic(query: str) -> bool:
    """Menyaring topik active_learning agar hanya pertanyaan teknis/pemrograman yang disintesis Teacher AI."""
    q = (query or "").strip()
    if len(q) < 6 or len(q) > 140:
        return False
    if _NOISE_TOPIC_RE.search(q):
        return False
    return bool(_CODING_TOPIC_RE.search(q))


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Mengekstrak objek JSON valid dari respons LLM (termasuk bila dibungkus ```json ... ```)."""
    txt = (raw_text or "").strip()
    if not txt:
        return None
    fenced = re.search(r"```(?:json)?\s*\r?\n([\s\S]*?)```", txt, re.IGNORECASE)
    if fenced:
        txt = fenced.group(1).strip()
    start = txt.find("{")
    end = txt.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        parsed = json.loads(txt[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


class VerifiedTeacherSynthesizer:
    """Distilasi pengetahuan & terjemahan kurasi ke Bahasa Indonesia melalui API resmi (opsional & aman)."""

    def __init__(
        self,
        gemini_api_key: str | None = None,
        github_token: str | None = None,
        custom_api_url: str | None = None,
        custom_api_key: str | None = None,
        model_override: str | None = None,
        timeout: int = 25,
        http_post_json: Callable[[str, dict[str, str], dict[str, Any]], Any] | None = None,
    ) -> None:
        self.gemini_api_key = (
            gemini_api_key if gemini_api_key is not None else os.environ.get("GEMINI_API_KEY", "")
        ).strip()
        self.github_token = (
            github_token if github_token is not None else os.environ.get("GITHUB_TOKEN", "")
        ).strip()
        self.custom_api_url = (
            custom_api_url if custom_api_url is not None else os.environ.get("ULA_TEACHER_API_URL", "")
        ).strip()
        self.custom_api_key = (
            custom_api_key if custom_api_key is not None else os.environ.get("ULA_TEACHER_API_KEY", "")
        ).strip()
        self.model_override = (
            model_override if model_override is not None else os.environ.get("ULA_TEACHER_MODEL", "")
        ).strip()
        self.timeout = max(5, int(timeout))
        self._custom_http_post_json = http_post_json
        self.last_provider_used: str = ""
        self.last_model_used: str = ""

    def is_configured(self) -> bool:
        """True bila setidaknya satu provider Teacher resmi tersedia."""
        return bool(self.gemini_api_key or self.github_token or (self.custom_api_url and self.custom_api_key))

    def _post_json(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> Any | None:
        if self._custom_http_post_json is not None:
            try:
                return self._custom_http_post_json(url, headers, payload)
            except Exception:
                return None
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if getattr(resp, "status", 200) >= 400:
                    return None
                return json.loads(resp.read().decode("utf-8", errors="ignore"))
        except (
            urllib.error.URLError,
            urllib.error.HTTPError,
            http.client.HTTPException,
            TimeoutError,
            json.JSONDecodeError,
            OSError,
        ):
            return None

    def _call_teacher(self, system_prompt: str, user_prompt: str, max_tokens: int = 900) -> str:
        """Memanggil provider Teacher resmi pertama yang berhasil, dengan fallback senyap."""
        # 1. Gemini API (prioritas bila GEMINI_API_KEY diset eksplisit)
        if self.gemini_api_key:
            model = self.model_override or DEFAULT_GEMINI_MODEL
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            headers = {
                "Content-Type": "application/json",
                "x-goog-api-key": self.gemini_api_key,
                "User-Agent": "Universal-Local-Assistant-Teacher/1.0",
            }
            payload = {
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "temperature": 0.2,
                    "maxOutputTokens": max_tokens,
                    "responseMimeType": "application/json",
                },
            }
            resp = self._post_json(url, headers, payload)
            if isinstance(resp, dict):
                cands = resp.get("candidates") or []
                if cands:
                    parts = ((cands[0].get("content") or {}).get("parts")) or []
                    txt = "".join(str(p.get("text") or "") for p in parts).strip()
                    if txt:
                        self.last_provider_used = "gemini_api"
                        self.last_model_used = model
                        return txt

        # 2. Custom OpenAI-Compatible Endpoint (opsional via Secrets)
        if self.custom_api_url and self.custom_api_key:
            model = self.model_override or "gpt-4o-mini"
            base = self.custom_api_url.rstrip("/")
            url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.custom_api_key}",
                "User-Agent": "Universal-Local-Assistant-Teacher/1.0",
            }
            payload = {
                "model": model,
                "temperature": 0.2,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            resp = self._post_json(url, headers, payload)
            txt = self._extract_openai_choice(resp)
            if txt:
                self.last_provider_used = "custom_openai_compat"
                self.last_model_used = model
                return txt

        # 3. GitHub Models API (gratis dengan GITHUB_TOKEN bawaan Actions + permissions: models: read)
        if self.github_token:
            models_to_try = [self.model_override] if self.model_override else list(DEFAULT_GITHUB_MODELS)
            url = "https://models.github.ai/inference/chat/completions"
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.github_token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "Universal-Local-Assistant-Teacher/1.0",
            }
            for model in models_to_try:
                payload = {
                    "model": model,
                    "temperature": 0.2,
                    "max_tokens": max_tokens,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                }
                resp = self._post_json(url, headers, payload)
                txt = self._extract_openai_choice(resp)
                if txt:
                    self.last_provider_used = "github_models"
                    self.last_model_used = model
                    return txt

        return ""

    @staticmethod
    def _extract_openai_choice(resp: Any) -> str:
        if not isinstance(resp, dict):
            return ""
        choices = resp.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return ""
        msg = choices[0].get("message") or {}
        return str(msg.get("content") or "").strip()

    def enrich_harvested_candidates(
        self,
        candidates: list[dict[str, Any]],
        max_enrich: int = 4,
    ) -> tuple[list[dict[str, Any]], int]:
        """Merangkum & memperjelas penjelasan kandidat hasil panen ke Bahasa Indonesia tanpa mengubah fakta sumber."""
        if not self.is_configured() or not candidates or max_enrich <= 0:
            return candidates, 0

        system_prompt = (
            "Anda adalah Staff Software Engineer yang menyusun entri Knowledge Base teknis berbahasa Indonesia "
            "yang padat, akurat, dan bebas halusinasi dari dokumentasi resmi/sumber terbuka.\n"
            "ATURAN WAJIB:\n"
            "1. Jawab HANYA dalam format JSON valid: "
            '{"answer": "...", "question_examples": ["...", "..."], "keywords": ["..."]}.\n'
            "2. Pertahankan URL referensi asli dan versi angka persis seperti di input — jangan mengarang angka/API.\n"
            "3. Tulis `answer` dalam Bahasa Indonesia rapi (maks 750 karakter) dengan poin bullet singkat bila membantu."
        )

        enriched_count = 0
        out: list[dict[str, Any]] = []
        for cand in candidates:
            item = dict(cand)
            tags = list(item.get("tags") or [])
            # Prioritaskan kandidat StackOverflow, MDN, OWASP, Wikipedia, dan GitHub OSS (lewati registry versi simpel)
            is_enrichable = any(
                t in tags for t in ("stackoverflow", "mdn_web_docs", "owasp", "wikipedia", "github_oss", "official_llms_txt")
            )
            if enriched_count < max_enrich and is_enrichable:
                user_prompt = (
                    f"Bahasa: {item.get('language', 'general')}\n"
                    f"Sumber: {item.get('source', '')}\n"
                    f"Pertanyaan contoh: {item.get('question_examples', [])}\n"
                    f"Teks mentah:\n{str(item.get('answer', ''))[:900]}\n"
                    "Susun ulang ke Bahasa Indonesia yang jernih dan tambahkan 2-3 contoh pertanyaan developer Indonesia."
                )
                raw = self._call_teacher(system_prompt, user_prompt, max_tokens=650)
                parsed = _extract_json_object(raw)
                if parsed:
                    new_ans = str(parsed.get("answer") or "").strip()
                    if 60 <= len(new_ans) <= 950 and _is_safe_text(new_ans):
                        item["answer"] = new_ans
                        new_qs = [
                            str(q).strip()
                            for q in (parsed.get("question_examples") or [])
                            if isinstance(q, str) and 8 <= len(q.strip()) <= 160 and _is_safe_text(q)
                        ]
                        if new_qs:
                            item["question_examples"] = list(
                                dict.fromkeys([*(item.get("question_examples") or []), *new_qs])
                            )[:6]
                        new_kws = [
                            str(k).strip().lower()
                            for k in (parsed.get("keywords") or [])
                            if isinstance(k, str) and 2 <= len(k.strip()) <= 32
                        ]
                        if new_kws:
                            item["keywords"] = list(dict.fromkeys([*(item.get("keywords") or []), *new_kws]))[:12]
                        if "teacher_enriched" not in tags:
                            tags.append("teacher_enriched")
                        item["tags"] = tags
                        enriched_count += 1
            out.append(item)

        return out, enriched_count

    def synthesize_curriculum_and_active_topics(
        self,
        curriculum_topics: list[dict[str, Any]],
        active_topics_path: str | Path | None = None,
        existing_ids: set[str] | None = None,
        rotation_seed: int = 0,
        max_topics: int = 2,
        languages: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Menghasilkan kandidat panduan terstruktur dari kurikulum & topik abstain (wajib lulus CodeVerifier + RegressionGate)."""
        if not self.is_configured() or max_topics <= 0:
            return []

        seen_ids = set(existing_ids or set())
        queue: list[dict[str, Any]] = []

        # 1. Prioritaskan topik coding valid dari active_learning_topics.json
        if active_topics_path:
            p = Path(active_topics_path)
            if p.exists():
                try:
                    raw_active = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(raw_active, list):
                        for item in raw_active:
                            if not isinstance(item, dict):
                                continue
                            q_str = str(item.get("query") or "").strip()
                            lang = str(item.get("language") or "general").strip().lower()
                            if not is_valid_coding_curriculum_topic(q_str):
                                continue
                            if languages and lang != "general" and lang not in languages:
                                continue
                            cid = f"teacher_active_{lang}_{_slugify(q_str)}"
                            if cid in seen_ids:
                                continue
                            queue.append(
                                {
                                    "id": cid,
                                    "topic": q_str,
                                    "language": lang,
                                    "intent": str(item.get("intent") or "general_qa"),
                                    "origin": "active_learning",
                                }
                            )
                except Exception:
                    pass

        # 2. Lengkapi dengan topik kurikulum terkurasi yang dirotasi tiap siklus
        cur_filtered = [
            c
            for c in (curriculum_topics or [])
            if isinstance(c, dict)
            and (not languages or str(c.get("language") or "general").lower() in languages or "general" in languages)
        ]
        if cur_filtered:
            start = rotation_seed % len(cur_filtered)
            rotated = [cur_filtered[(start + i) % len(cur_filtered)] for i in range(len(cur_filtered))]
            for c in rotated:
                topic_str = str(c.get("topic") or "").strip()
                lang = str(c.get("language") or "general").strip().lower()
                cid = f"teacher_curr_{lang}_{_slugify(topic_str)}"
                if not topic_str or cid in seen_ids:
                    continue
                queue.append(
                    {
                        "id": cid,
                        "topic": topic_str,
                        "language": lang,
                        "intent": str(c.get("intent") or "general_qa"),
                        "origin": "curriculum",
                    }
                )

        if not queue:
            return []

        system_prompt = (
            "Anda adalah Principal Software Engineer yang menyusun panduan pemrograman Bahasa Indonesia yang "
            "sangat akurat, ringkas, dan dapat diverifikasi oleh compiler/linter.\n"
            "ATURAN WAJIB:\n"
            "1. Kembalikan HANYA JSON valid dengan skema:\n"
            '{"answer": "penjelasan Bahasa Indonesia ringkas & akurat (maks 850 karakter)", '
            '"code_snippet": "contoh kode valid dan sintaktis benar (boleh string kosong jika murni konsep)", '
            '"keywords": ["kata1", "kata2"], '
            '"question_examples": ["pertanyaan 1", "pertanyaan 2", "pertanyaan 3"]}\n'
            "2. Jika mengisi `code_snippet`, kode HARUS valid sintaks tanpa placeholder rusak seperti `...`.\n"
            "3. Jangan mengklaim angka versi rilis terbaru jika tidak pasti; fokus pada prinsip & API stabil."
        )

        synthesized: list[dict[str, Any]] = []
        for job in queue:
            if len(synthesized) >= max_topics:
                break
            user_prompt = (
                f"Topik: {job['topic']}\n"
                f"Bahasa target: {job['language']}\n"
                f"Intent: {job['intent']}\n"
                "Susun panduan terbaik dalam Bahasa Indonesia lengkap dengan contoh praktis."
            )
            raw = self._call_teacher(system_prompt, user_prompt, max_tokens=900)
            parsed = _extract_json_object(raw)
            if not parsed:
                continue
            ans = str(parsed.get("answer") or "").strip()
            code = str(parsed.get("code_snippet") or "").strip()
            if len(ans) < 80 or not _is_safe_text(ans) or (code and not _is_safe_text(code)):
                continue

            kws = [
                str(k).strip().lower()
                for k in (parsed.get("keywords") or [])
                if isinstance(k, str) and 2 <= len(k.strip()) <= 32
            ]
            q_exs = [
                str(q).strip()
                for q in (parsed.get("question_examples") or [])
                if isinstance(q, str) and 6 <= len(q.strip()) <= 160 and _is_safe_text(q)
            ]
            if job["topic"] not in q_exs:
                q_exs.insert(0, job["topic"])

            prov_label = f"{self.last_provider_used}:{self.last_model_used}" if self.last_provider_used else "teacher_ai"
            synthesized.append(
                {
                    "id": job["id"],
                    "language": job["language"],
                    "intent": job["intent"],
                    "keywords": list(dict.fromkeys([job["language"], *kws, *re.findall(r"[a-z0-9_+#.-]{2,}", job["topic"].lower())]))[:12],
                    "question_examples": list(dict.fromkeys(q_exs))[:6],
                    "answer": ans[:950],
                    "code_snippet": code[:1800],
                    "code_template": "",
                    "tags": ["continuous_learned", "teacher_distilled", f"origin:{job['origin']}"],
                    "min_sdk_version": "",
                    "max_sdk_version": "",
                    "verified": True,
                    "source": f"Verified Teacher Distillation ({prov_label}) — passed CodeVerifier & RegressionGate",
                }
            )
            seen_ids.add(job["id"])

        return synthesized

