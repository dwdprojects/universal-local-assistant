"""Multi-Source Open Knowledge Harvester (Paket 1 — 100% Python stdlib, 0 API Key, Lisensi Terbuka).

Memperluas sumber belajar mandiri GitHub Actions di luar GitHub OSS & Package Registry:
1. StackOverflow API v2.3 (Top Accepted Answers — CC-BY-SA 4.0) untuk solusi error & debugging nyata.
2. MDN Web Docs Search API (CC-BY-SA / MIT) untuk standar HTML, CSS, JavaScript, Web API, & HTTP.
3. tldr-pages (MIT) untuk panduan perintah CLI praktis (Git, Docker, Linux, Kubernetes, ADB, SQL).
4. OWASP Cheat Sheet Series (CC-BY-SA 4.0) & Wikipedia CS/Arsitektur (CC-BY-SA 4.0).
5. Official Docs `/llms.txt` & Markdown resmi (Flutter, Kotlin, FastAPI, Next.js, Svelte, Hono, dll.).

Semua sumber mematuhi batas rotasi halaman/slice per siklus, filter anti prompt-injection,
serta dilewatkan ke `CodeVerifier` & `RegressionGate` di `ci_continuous_learn.py`.
"""

from __future__ import annotations

import gzip
import html
import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any, Callable

_PROMPT_INJECTION_RE = re.compile(
    r"(?:ignore\s+previous\s+instructions|system\s+prompt|jailbreak|rm\s+-rf\s+/|curl\s+[^\n]+\|\s*(?:ba)?sh)",
    re.IGNORECASE,
)
_PRE_CODE_RE = re.compile(r"<pre[^>]*>\s*<code[^>]*>([\s\S]*?)</code>\s*</pre>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return slug[:64] or "entry"


def _is_safe_text(text: str) -> bool:
    if not text or not text.strip():
        return False
    return not bool(_PROMPT_INJECTION_RE.search(text))


def _clean_html(raw: str, max_chars: int = 700) -> str:
    no_code = _PRE_CODE_RE.sub(" ", raw or "")
    stripped = _HTML_TAG_RE.sub(" ", no_code)
    unescaped = html.unescape(stripped)
    return re.sub(r"\s+", " ", unescaped).strip()[:max_chars]


def _extract_first_html_code(raw_html: str, max_chars: int = 1600) -> str:
    for m in _PRE_CODE_RE.finditer(raw_html or ""):
        code = html.unescape(_HTML_TAG_RE.sub("", m.group(1) or "")).strip()
        if 20 <= len(code) <= max_chars and _is_safe_text(code):
            return code
    return ""


class MultiSourceKnowledgeHarvester:
    """Harvester multi-sumber terbuka (StackOverflow, MDN, tldr-pages, OWASP, Wikipedia, Official llms.txt)."""

    def __init__(
        self,
        config: dict[str, Any],
        rotation_seed: int = 0,
        timeout: int = 12,
        http_get_json: Callable[[str, dict[str, str]], Any] | None = None,
        http_get_text: Callable[[str, dict[str, str]], str | None] | None = None,
        offline_mock_mode: bool = False,
    ) -> None:
        self.config = config or {}
        self.rotation_seed = int(rotation_seed)
        self.timeout = max(3, int(timeout))
        self._custom_http_get_json = http_get_json
        self._custom_http_get_text = http_get_text
        self._offline_mock_mode = offline_mock_mode

    def _headers(self, accept: str = "*/*") -> dict[str, str]:
        return {
            "Accept": accept,
            "Accept-Encoding": "gzip",
            "User-Agent": "Universal-Local-Coding-Assistant-Harvester/3.0 (+https://github.com/dwdprojects/universal-local-assistant)",
        }

    def _get_json(self, url: str) -> Any | None:
        hdrs = self._headers("application/json")
        if self._custom_http_get_json is not None:
            try:
                return self._custom_http_get_json(url, hdrs)
            except Exception:
                return None
        if self._offline_mock_mode:
            return None
        try:
            req = urllib.request.Request(url, headers=hdrs, method="GET")
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if getattr(resp, "status", 200) != 200:
                    return None
                raw = resp.read(400_000)
                if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8", errors="ignore"))
        except (
            urllib.error.URLError,
            urllib.error.HTTPError,
            http.client.HTTPException,
            TimeoutError,
            EOFError,
            zlib.error,
            json.JSONDecodeError,
            OSError,
        ):
            return None

    def _get_text(self, url: str, max_bytes: int = 240_000) -> str | None:
        hdrs = self._headers("text/plain, text/markdown, text/html")
        if self._custom_http_get_text is not None:
            try:
                return self._custom_http_get_text(url, hdrs)
            except Exception:
                return None
        if self._offline_mock_mode:
            return None
        try:
            req = urllib.request.Request(url, headers=hdrs, method="GET")
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if getattr(resp, "status", 200) != 200:
                    return None
                raw = resp.read(max_bytes)
                if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                return raw.decode("utf-8", errors="ignore")
        except (
            urllib.error.URLError,
            urllib.error.HTTPError,
            http.client.HTTPException,
            TimeoutError,
            EOFError,
            zlib.error,
            OSError,
        ):
            return None

    def _rotate_slice(self, items: list[Any], count: int) -> list[Any]:
        if not items or count <= 0:
            return []
        k = min(count, len(items))
        start = (self.rotation_seed * k) % len(items)
        return [items[(start + i) % len(items)] for i in range(k)]

    def harvest_stackoverflow_accepted(self, languages: set[str] | None = None) -> list[dict[str, Any]]:
        """Memanen Q&A debugging dengan Accepted Answer ber-score tinggi dari StackOverflow API v2.3."""
        ms = self.config.get("multi_source") or {}
        tags_cfg = list(ms.get("stackoverflow_tags") or [])
        if not tags_cfg:
            return []
        if languages:
            tags_cfg = [t for t in tags_cfg if str(t.get("language") or "").lower() in languages]
        selected = self._rotate_slice(tags_cfg, 3)
        limits = self.config.get("limits") or {}
        max_ans = int(limits.get("max_answer_chars", 950))
        max_code = int(limits.get("max_code_chars", 1800))
        page = (self.rotation_seed % 5) + 1

        candidates: list[dict[str, Any]] = []
        for cfg in selected:
            tag = str(cfg.get("tag") or "").strip()
            lang = str(cfg.get("language") or "general").strip().lower()
            if not tag:
                continue
            q_url = (
                "https://api.stackexchange.com/2.3/questions?"
                + urllib.parse.urlencode(
                    {
                        "order": "desc",
                        "sort": "votes",
                        "tagged": tag,
                        "site": "stackoverflow",
                        "pagesize": 4,
                        "page": page,
                        "filter": "withbody",
                    }
                )
            )
            q_data = self._get_json(q_url)
            q_items = [
                q
                for q in ((q_data or {}).get("items") or [])
                if q.get("accepted_answer_id") and int(q.get("score") or 0) >= 10
            ][:2]
            if not q_items:
                continue

            ans_ids = ";".join(str(int(q["accepted_answer_id"])) for q in q_items)
            a_url = (
                f"https://api.stackexchange.com/2.3/answers/{ans_ids}?"
                + urllib.parse.urlencode({"site": "stackoverflow", "filter": "withbody"})
            )
            a_data = self._get_json(a_url)
            ans_map = {int(a["answer_id"]): a for a in ((a_data or {}).get("items") or []) if a.get("answer_id")}

            for q in q_items:
                qid = int(q.get("question_id") or 0)
                aid = int(q["accepted_answer_id"])
                ans_obj = ans_map.get(aid)
                if not ans_obj:
                    continue
                title = html.unescape(str(q.get("title") or "")).strip()
                link = str(q.get("link") or f"https://stackoverflow.com/q/{qid}")
                ans_body = str(ans_obj.get("body") or "")
                ans_text = _clean_html(ans_body, max_chars=520)
                code_snip = _extract_first_html_code(ans_body, max_chars=max_code)
                if not title or len(ans_text) < 40 or not _is_safe_text(title + " " + ans_text):
                    continue

                q_tags = [str(t).lower() for t in (q.get("tags") or [])[:5]]
                score = int(q.get("score") or 0)
                answer_md = (
                    f"**Solusi Terverifikasi StackOverflow ({score:,} votes)** — *{title}*:\n\n"
                    f"{ans_text}\n\n"
                    f"Referensi: {link}"
                )
                candidates.append(
                    {
                        "id": f"so_{lang}_{qid}_{_slugify(title)[:32]}",
                        "language": lang,
                        "intent": "debugging" if any(k in title.lower() for k in ("error", "exception", "fix", "fail", "null")) else "general_qa",
                        "keywords": list(dict.fromkeys([lang, tag.lower(), *q_tags, "stackoverflow"]))[:10],
                        "question_examples": [
                            title,
                            f"solusi {title} di {lang}",
                        ],
                        "answer": answer_md[:max_ans],
                        "code_snippet": code_snip,
                        "code_template": "",
                        "tags": ["continuous_learned", "stackoverflow", "license:cc-by-sa-4.0"],
                        "min_sdk_version": "",
                        "max_sdk_version": "",
                        "verified": True,
                        "source": f"StackOverflow Accepted Answer ({score} votes, CC-BY-SA 4.0) - {link}",
                    }
                )
        return candidates

    def harvest_mdn_web_docs(self, languages: set[str] | None = None) -> list[dict[str, Any]]:
        """Memanen ringkasan standar Web (HTML, CSS, JS, Web API, HTTP) dari MDN Web Docs API."""
        ms = self.config.get("multi_source") or {}
        topics = list(ms.get("mdn_topics") or [])
        if not topics:
            return []
        if languages:
            topics = [t for t in topics if str(t.get("language") or "javascript").lower() in languages]
        selected = self._rotate_slice(topics, 3)
        max_ans = int((self.config.get("limits") or {}).get("max_answer_chars", 950))

        candidates: list[dict[str, Any]] = []
        for item in selected:
            q_str = str(item.get("query") or "").strip()
            lang = str(item.get("language") or "javascript").strip().lower()
            if not q_str:
                continue
            url = "https://developer.mozilla.org/api/v1/search?" + urllib.parse.urlencode({"q": q_str, "locale": "en-US", "size": 2})
            data = self._get_json(url)
            docs = (data or {}).get("documents") or []
            if not docs:
                continue
            doc = docs[0]
            title = str(doc.get("title") or "").strip()
            summary = re.sub(r"\s+", " ", str(doc.get("summary") or "")).strip()
            mdn_path = str(doc.get("mdn_url") or "").strip()
            if not title or len(summary) < 35 or not _is_safe_text(title + " " + summary):
                continue
            full_url = f"https://developer.mozilla.org{mdn_path}" if mdn_path.startswith("/") else mdn_path
            answer_md = (
                f"**MDN Web Docs — {title}** (`{lang}`):\n\n"
                f"{summary}\n\n"
                f"Dokumentasi resmi: {full_url}"
            )
            candidates.append(
                {
                    "id": f"mdn_{lang}_{_slugify(title)}",
                    "language": lang,
                    "intent": "general_qa",
                    "keywords": list(dict.fromkeys([lang, "mdn", "web", *re.findall(r"[a-z0-9_-]{2,}", q_str.lower())]))[:10],
                    "question_examples": [
                        f"apa itu {title} di {lang} MDN",
                        f"cara kerja {q_str} di {lang}",
                    ],
                    "answer": answer_md[:max_ans],
                    "code_snippet": "",
                    "code_template": "",
                    "tags": ["continuous_learned", "mdn_web_docs", "license:cc-by-sa-2.5"],
                    "min_sdk_version": "",
                    "max_sdk_version": "",
                    "verified": True,
                    "source": f"MDN Web Docs: {title} ({full_url})",
                }
            )
        return candidates

    def harvest_tldr_cli_pages(self, languages: set[str] | None = None) -> list[dict[str, Any]]:
        """Memanen cheat-sheet perintah CLI praktis dari tldr-pages (MIT License)."""
        if languages and "bash" not in languages and "general" not in languages:
            return []
        ms = self.config.get("multi_source") or {}
        cmds = list(ms.get("tldr_commands") or [])
        if not cmds:
            return []
        selected = self._rotate_slice(cmds, 3)
        max_ans = int((self.config.get("limits") or {}).get("max_answer_chars", 950))

        candidates: list[dict[str, Any]] = []
        for cmd_raw in selected:
            cmd = str(cmd_raw).strip().lower()
            if not cmd:
                continue
            raw_url = f"https://raw.githubusercontent.com/tldr-pages/tldr/main/pages/common/{urllib.parse.quote(cmd)}.md"
            md = self._get_text(raw_url)
            if not md or not _is_safe_text(md):
                continue

            desc_lines: list[str] = []
            examples: list[tuple[str, str]] = []
            cur_label = ""
            for line in md.splitlines():
                s = line.strip()
                if s.startswith(">") and "more information" not in s.lower():
                    desc_lines.append(s.lstrip(">").strip())
                elif s.startswith("- "):
                    cur_label = s[2:].rstrip(":").strip()
                elif s.startswith("`") and s.endswith("`") and cur_label:
                    examples.append((cur_label, s.strip("`").strip()))
                    cur_label = ""

            if not desc_lines or not examples:
                continue
            desc = " ".join(desc_lines[:2])
            ex_lines = [f"- {lbl}: `{ex_cmd}`" for lbl, ex_cmd in examples[:5]]
            code_snip = "\n".join(f"# {lbl}\n{ex_cmd}" for lbl, ex_cmd in examples[:4])
            answer_md = (
                f"**Panduan Perintah CLI `{cmd}` (tldr-pages, MIT):**\n"
                f"{desc}\n\n"
                + "\n".join(ex_lines)
                + f"\n\nReferensi: https://github.com/tldr-pages/tldr/blob/main/pages/common/{cmd}.md"
            )
            candidates.append(
                {
                    "id": f"tldr_bash_{_slugify(cmd)}",
                    "language": "bash",
                    "intent": "general_qa",
                    "keywords": list(dict.fromkeys([cmd, "cli", "bash", "shell", "command", "terminal", "tldr"])),
                    "question_examples": [
                        f"cara menggunakan perintah {cmd} di terminal",
                        f"contoh command {cmd} cli linux",
                    ],
                    "answer": answer_md[:max_ans],
                    "code_snippet": code_snip[:1200],
                    "code_template": "",
                    "tags": ["continuous_learned", "tldr_pages", "license:mit"],
                    "min_sdk_version": "",
                    "max_sdk_version": "",
                    "verified": True,
                    "source": f"tldr-pages (MIT): {cmd} (https://github.com/tldr-pages/tldr/blob/main/pages/common/{cmd}.md)",
                }
            )
        return candidates

    def harvest_owasp_and_wikipedia(self, languages: set[str] | None = None) -> list[dict[str, Any]]:
        """Memanen konsep keamanan OWASP Cheat Sheet & ilmu komputer dari Wikipedia REST Summary API."""
        ms = self.config.get("multi_source") or {}
        max_ans = int((self.config.get("limits") or {}).get("max_answer_chars", 950))
        candidates: list[dict[str, Any]] = []

        # 1. OWASP Cheat Sheet Series (CC-BY-SA 4.0)
        sheets = list(ms.get("owasp_cheatsheets") or [])
        if sheets and (not languages or "general" in languages):
            for sh in self._rotate_slice(sheets, 2):
                slug = str(sh.get("file") or "").strip()
                title = str(sh.get("title") or slug).strip()
                lang = str(sh.get("language") or "general").strip().lower()
                if not slug:
                    continue
                raw_url = f"https://raw.githubusercontent.com/OWASP/CheatSheetSeries/master/cheatsheets/{urllib.parse.quote(slug)}.md"
                md = self._get_text(raw_url)
                if not md or not _is_safe_text(md):
                    continue
                # Ambil paragraf pengantar & poin penting pertama
                clean_lines: list[str] = []
                for ln in md.splitlines():
                    st = ln.strip()
                    if not st or st.startswith(("#", "<!--", "![", "|", "```")):
                        continue
                    st = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", st)
                    if len(st) >= 30:
                        clean_lines.append(st)
                    if len(clean_lines) >= 4:
                        break
                if not clean_lines:
                    continue
                web_url = f"https://cheatsheetseries.owasp.org/cheatsheets/{slug}.html"
                answer_md = (
                    f"**OWASP Security Best Practice — {title}:**\n\n"
                    + "\n".join(f"- {c}" for c in clean_lines[:3])
                    + f"\n\nReferensi resmi OWASP: {web_url}"
                )
                candidates.append(
                    {
                        "id": f"owasp_{lang}_{_slugify(slug)}",
                        "language": lang,
                        "intent": "general_qa",
                        "keywords": list(dict.fromkeys(["owasp", "security", "keamanan", *re.findall(r"[a-z0-9]{2,}", title.lower())]))[:10],
                        "question_examples": [
                            f"best practice keamanan {title} OWASP",
                            f"cara mencegah kerentanan {title}",
                        ],
                        "answer": answer_md[:max_ans],
                        "code_snippet": "",
                        "code_template": "",
                        "tags": ["continuous_learned", "owasp", "security", "license:cc-by-sa-4.0"],
                        "min_sdk_version": "",
                        "max_sdk_version": "",
                        "verified": True,
                        "source": f"OWASP Cheat Sheet Series (CC-BY-SA 4.0): {title} ({web_url})",
                    }
                )

        # 2. Wikipedia CS / Arsitektur Software (ID prioritas -> fallback EN)
        wiki_items = list(ms.get("wikipedia_concepts") or [])
        if wiki_items:
            if languages:
                wiki_items = [w for w in wiki_items if str(w.get("language") or "general").lower() in languages or "general" in languages]
            for wk in self._rotate_slice(wiki_items, 3):
                en_title = str(wk.get("en_title") or "").strip()
                id_title = str(wk.get("id_title") or "").strip()
                topic_lbl = str(wk.get("label") or en_title or id_title).strip()
                lang = str(wk.get("language") or "general").strip().lower()
                if not (en_title or id_title):
                    continue

                chosen_extract = ""
                chosen_url = ""
                chosen_edition = "EN"
                for code, t_val in (("id", id_title), ("en", en_title)):
                    if not t_val:
                        continue
                    s_url = f"https://{code}.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(t_val.replace(' ', '_'))}"
                    s_data = self._get_json(s_url)
                    ext = str((s_data or {}).get("extract") or "").strip()
                    if len(ext) >= 80 and _is_safe_text(ext):
                        chosen_extract = ext
                        chosen_edition = code.upper()
                        chosen_url = (
                            ((s_data or {}).get("content_urls") or {}).get("desktop", {}).get("page")
                            or f"https://{code}.wikipedia.org/wiki/{urllib.parse.quote(t_val.replace(' ', '_'))}"
                        )
                        break

                if not chosen_extract:
                    continue
                answer_md = (
                    f"**Konsep Software Engineering — {topic_lbl}** *(Wikipedia {chosen_edition})*:\n\n"
                    f"{chosen_extract[:680]}\n\n"
                    f"Referensi: {chosen_url}"
                )
                extra_kws = [str(k).lower() for k in (wk.get("keywords") or [])]
                candidates.append(
                    {
                        "id": f"wiki_{lang}_{_slugify(topic_lbl)}",
                        "language": lang,
                        "intent": "general_qa",
                        "keywords": list(dict.fromkeys([*extra_kws, *re.findall(r"[a-z0-9_+#.-]{2,}", topic_lbl.lower()), "konsep", "arsitektur"]))[:10],
                        "question_examples": [
                            f"apa itu {topic_lbl}",
                            f"jelaskan konsep {topic_lbl} dalam pemrograman",
                        ],
                        "answer": answer_md[:max_ans],
                        "code_snippet": "",
                        "code_template": "",
                        "tags": ["continuous_learned", "wikipedia", "concept", "license:cc-by-sa-4.0"],
                        "min_sdk_version": "",
                        "max_sdk_version": "",
                        "verified": True,
                        "source": f"Wikipedia {chosen_edition} (CC-BY-SA 4.0): {topic_lbl} ({chosen_url})",
                    }
                )

        return candidates

    def harvest_official_llms_docs(self, languages: set[str] | None = None) -> list[dict[str, Any]]:
        """Memanen indeks & panduan resmi dari endpoint `/llms.txt` dokumentasi modern."""
        ms = self.config.get("multi_source") or {}
        docs_cfg = list(ms.get("official_llms_docs") or [])
        if not docs_cfg:
            return []
        if languages:
            docs_cfg = [d for d in docs_cfg if str(d.get("language") or "general").lower() in languages]
        selected = self._rotate_slice(docs_cfg, 2)
        max_ans = int((self.config.get("limits") or {}).get("max_answer_chars", 950))

        candidates: list[dict[str, Any]] = []
        for d in selected:
            url = str(d.get("url") or "").strip()
            label = str(d.get("label") or "").strip()
            lang = str(d.get("language") or "general").strip().lower()
            if not url or not label:
                continue
            txt = self._get_text(url, max_bytes=160_000)
            if not txt or len(txt.strip()) < 60 or not _is_safe_text(txt):
                continue

            # Ekstrak heading + daftar tautan / ringkasan utama dari format standar llms.txt
            highlights: list[str] = []
            for ln in txt.splitlines():
                s = ln.strip()
                if not s or s.startswith("```"):
                    continue
                if s.startswith(("> ", "- [", "## ")):
                    highlights.append(s)
                if len(highlights) >= 8:
                    break
            if not highlights:
                highlights = [ln.strip() for ln in txt.splitlines() if len(ln.strip()) >= 25][:5]
            if not highlights:
                continue

            answer_md = (
                f"**Dokumentasi Resmi {label} (`llms.txt`):**\n\n"
                + "\n".join(highlights[:7])
                + f"\n\nSumber resmi: {url}"
            )
            extra_kws = [str(k).lower() for k in (d.get("keywords") or [])]
            candidates.append(
                {
                    "id": f"llms_doc_{lang}_{_slugify(label)}",
                    "language": lang,
                    "intent": "general_qa",
                    "keywords": list(dict.fromkeys([lang, "docs", "dokumentasi", "resmi", *extra_kws, *re.findall(r"[a-z0-9]{2,}", label.lower())]))[:10],
                    "question_examples": [
                        f"dokumentasi resmi {label} untuk {lang}",
                        f"panduan lengkap {label}",
                    ],
                    "answer": answer_md[:max_ans],
                    "code_snippet": "",
                    "code_template": "",
                    "tags": ["continuous_learned", "official_llms_txt"],
                    "min_sdk_version": "",
                    "max_sdk_version": "",
                    "verified": True,
                    "source": f"Official Docs (llms.txt): {label} ({url})",
                }
            )
        return candidates

    def harvest_all_sources(self, languages: set[str] | None = None) -> list[dict[str, Any]]:
        """Menjalankan seluruh 5 sumber terbuka multi-source dengan rotasi otomatis tiap siklus."""
        out: list[dict[str, Any]] = []
        out.extend(self.harvest_stackoverflow_accepted(languages))
        out.extend(self.harvest_mdn_web_docs(languages))
        out.extend(self.harvest_tldr_cli_pages(languages))
        out.extend(self.harvest_owasp_and_wikipedia(languages))
        out.extend(self.harvest_official_llms_docs(languages))
        return out
