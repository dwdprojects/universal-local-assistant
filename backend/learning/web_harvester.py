"""Polyglot Self-Expanding Open-Source GitHub & Official Registry Harvester.

Memanen pola kode & dokumentasi terbaru secara otomatis lintas BAHASA PEMROGRAMAN APA PUN:
1. GitHub Open-Source Polyglot Topics (20+ bahasa dengan rotasi slice & halaman tiap siklus).
2. Dynamic Any-Language GitHub Discovery (mencari proyek open-source aktif lintas bahasa apa pun
   secara dinamis dan mendeteksi `repo["language"]` otomatis — tanpa hardcode!).
3. Active Learning Topic Harvester (memprioritaskan topik yang sering membuat asisten ABSTAIN
   dari `eval/active_learning_topics.json` jika tersedia).
4. Official GitHub Releases (Flutter, BLoC, FastAPI, Django, Next.js, TypeScript, Laravel,
   Spring Boot, Go, Rust, Kotlin, ASP.NET Core, Rails, Tailwind CSS).
5. Official Package Registries (pub.dev, PyPI, npm, crates.io, Packagist PHP, RubyGems).

Keamanan & Anti-Poisoning:
- 100% Python stdlib `urllib.request` (0 library pre-trained, menjaga isolasi `from_scratch`).
- Filter ketat lisensi open-source permisif (`MIT`, `Apache-2.0`, `BSD`, `ISC`, `MPL-2.0`).
- Anti prompt-injection & blokir perintah destruktif; semua kandidat WAJIB melewati
  `CodeVerifier` + `RegressionGate` di `ci_continuous_learn.py`.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from learning.multi_source_harvester import MultiSourceKnowledgeHarvester


DEFAULT_SOURCES_PATH = Path(__file__).resolve().parent / "harvester_sources.json"
DEFAULT_ACTIVE_TOPICS_PATH = Path(__file__).resolve().parent.parent / "eval" / "active_learning_topics.json"

_FENCED_BLOCK_RE = re.compile(r"```([a-zA-Z0-9_+#.-]*)\s*\r?\n([\s\S]*?)```")
_PROMPT_INJECTION_RE = re.compile(
    r"(?:ignore\s+previous\s+instructions|system\s+prompt|jailbreak|rm\s+-rf\s+/|curl\s+[^\n]+\|\s*(?:ba)?sh)",
    re.IGNORECASE,
)

_GITHUB_LANG_NORMALIZE: dict[str, str] = {
    "c#": "csharp",
    "c++": "cpp",
    "c": "c",
    "shell": "bash",
    "bash": "bash",
    "sh": "bash",
    "powershell": "powershell",
    "jupyter notebook": "python",
    "objective-c": "objc",
    "typescript": "typescript",
    "javascript": "javascript",
    "python": "python",
    "dart": "dart",
    "go": "go",
    "rust": "rust",
    "kotlin": "kotlin",
    "java": "java",
    "php": "php",
    "swift": "swift",
    "ruby": "ruby",
    "elixir": "elixir",
    "zig": "zig",
    "lua": "lua",
    "scala": "scala",
    "r": "r",
    "html": "html",
    "css": "css",
    "scss": "css",
    "vue": "vue",
    "svelte": "svelte",
    "sql": "sql",
    "plpgsql": "sql",
    "tsql": "sql",
    "dockerfile": "docker",
    "yaml": "yaml",
    "haskell": "haskell",
    "julia": "julia",
    "perl": "perl",
    "solidity": "solidity",
}

_LANG_FENCE_ALIASES: dict[str, set[str]] = {
    "dart": {"dart", "flutter"},
    "python": {"python", "py", "python3"},
    "javascript": {"javascript", "js", "jsx", "mjs", "node", "ts", "typescript"},
    "typescript": {"typescript", "ts", "tsx", "javascript", "js"},
    "go": {"go", "golang"},
    "rust": {"rust", "rs"},
    "kotlin": {"kotlin", "kt", "kts"},
    "java": {"java"},
    "php": {"php"},
    "swift": {"swift"},
    "csharp": {"csharp", "cs", "c#", "dotnet"},
    "cpp": {"cpp", "c++", "cc", "cxx", "hpp"},
    "c": {"c", "h"},
    "ruby": {"ruby", "rb"},
    "sql": {"sql", "postgres", "postgresql", "mysql", "sqlite", "plpgsql"},
    "bash": {"bash", "sh", "shell", "zsh"},
    "elixir": {"elixir", "ex", "exs"},
    "zig": {"zig"},
    "lua": {"lua"},
    "scala": {"scala"},
    "r": {"r"},
    "html": {"html", "htm"},
    "css": {"css", "scss"},
    "vue": {"vue", "html", "ts", "js"},
    "svelte": {"svelte", "html", "ts", "js"},
    "docker": {"dockerfile", "docker", "yaml"},
    "yaml": {"yaml", "yml"},
}


def normalize_language_name(raw_lang: str | None) -> str:
    """Menormalisasi nama bahasa dari GitHub API ke ID bahasa konsisten (`C#` -> `csharp`, dll.)."""
    raw = (raw_lang or "").strip().lower()
    if not raw:
        return "general"
    if raw in _GITHUB_LANG_NORMALIZE:
        return _GITHUB_LANG_NORMALIZE[raw]
    slug = re.sub(r"[^a-z0-9]+", "_", raw).strip("_")
    return slug or "general"


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return slug[:64] or "entry"


def _strip_markdown_noise(text: str) -> str:
    clean = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text or "")
    clean = re.sub(r"<[^>]+>", " ", clean)
    clean = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean


def _is_safe_text(text: str) -> bool:
    if not text or not text.strip():
        return False
    return not bool(_PROMPT_INJECTION_RE.search(text))


def _extract_readme_example(readme_md: str, language: str, max_code_chars: int = 1800) -> tuple[str, str]:
    """Mengekstrak deskripsi ringkas + blok kode paling relevan untuk `language` dari README Markdown."""
    if not readme_md:
        return "", ""
    norm_lang = normalize_language_name(language)
    allowed_fences = _LANG_FENCE_ALIASES.get(norm_lang, {norm_lang})

    best_code = ""
    best_heading = ""
    sections = re.split(r"(?m)^(#{1,3}\s+.+)$", readme_md)
    current_head = ""
    for part in sections:
        if re.match(r"^#{1,3}\s+", part.strip()):
            current_head = part.strip().lstrip("#").strip()
            continue
        for m in _FENCED_BLOCK_RE.finditer(part):
            fence_lang = (m.group(1) or "").strip().lower()
            code_body = (m.group(2) or "").strip()
            if fence_lang not in allowed_fences:
                continue
            if len(code_body) < 25 or len(code_body) > max_code_chars:
                continue
            if not _is_safe_text(code_body):
                continue
            head_low = current_head.lower()
            is_preferred = any(k in head_low for k in ("usage", "example", "quick", "start", "basic", "demo", "contoh"))
            if not best_code or is_preferred:
                best_code = code_body
                best_heading = current_head
                if is_preferred:
                    break
        if best_code and best_heading:
            break

    return best_heading, best_code


class OpenSourceKnowledgeHarvester:
    """Polyglot harvester konfigurasi-driven untuk semua bahasa di GitHub OSS + rilis & registry resmi."""

    def __init__(
        self,
        sources_path: str | Path | None = None,
        active_topics_path: str | Path | None = None,
        github_token: str | None = None,
        http_get_json: Callable[[str, dict[str, str]], Any] | None = None,
        http_get_text: Callable[[str, dict[str, str]], str | None] | None = None,
        rotation_seed: int | None = None,
    ) -> None:
        self.sources_path = Path(sources_path) if sources_path else DEFAULT_SOURCES_PATH
        self.active_topics_path = Path(active_topics_path) if active_topics_path else DEFAULT_ACTIVE_TOPICS_PATH
        self.config = self._load_config()
        self.github_token = github_token if github_token is not None else os.environ.get("GITHUB_TOKEN", "").strip()
        self._custom_http_get_json = http_get_json
        self._custom_http_get_text = http_get_text
        self.timeout = int((self.config.get("limits") or {}).get("request_timeout_seconds", 12))
        self.allowed_licenses = {
            str(x).upper() for x in (self.config.get("allowed_oss_licenses") or ["MIT", "Apache-2.0", "BSD-3-Clause"])
        }
        if rotation_seed is not None:
            self.rotation_seed = int(rotation_seed)
        else:
            now = datetime.now(timezone.utc)
            # Slot rotasi berubah tiap 6 jam (4 slot/hari * 365 hari) agar setiap run selalu dapat repo baru
            self.rotation_seed = now.timetuple().tm_yday * 4 + (now.hour // 6)
        self.multi_source = MultiSourceKnowledgeHarvester(
            config=self.config,
            rotation_seed=self.rotation_seed,
            timeout=self.timeout,
            http_get_json=self._custom_http_get_json,
            http_get_text=self._custom_http_get_text,
            offline_mock_mode=(self._custom_http_get_json is not None and self._custom_http_get_text is None),
        )

    def _load_config(self) -> dict[str, Any]:
        if not self.sources_path.exists():
            return {}
        try:
            return json.loads(self.sources_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _github_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "Universal-Local-Coding-Assistant-Harvester/2.0",
        }
        if self.github_token:
            headers["Authorization"] = f"Bearer {self.github_token}"
        return headers

    def _get_json(self, url: str, headers: dict[str, str] | None = None) -> Any | None:
        hdrs = headers or {"User-Agent": "Universal-Local-Coding-Assistant-Harvester/2.0"}
        if self._custom_http_get_json is not None:
            try:
                return self._custom_http_get_json(url, hdrs)
            except Exception:
                return None
        try:
            req = urllib.request.Request(url, headers=hdrs, method="GET")
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if resp.status != 200:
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

    def _is_license_allowed(self, spdx_id: str | None) -> bool:
        if not spdx_id:
            return False
        norm = spdx_id.strip().upper()
        return norm in self.allowed_licenses and norm != "NOASSERTION"

    def _extract_candidate_from_repo(
        self,
        repo: dict[str, Any],
        forced_lang: str | None = None,
        intent_hint: str = "general_qa",
        extra_tags: list[str] | None = None,
    ) -> dict[str, Any] | None:
        if repo.get("archived") or repo.get("fork") or repo.get("disabled"):
            return None
        lic = (repo.get("license") or {}).get("spdx_id")
        if not self._is_license_allowed(lic):
            return None

        lang = normalize_language_name(forced_lang or repo.get("language"))
        if lang == "general":
            return None

        full_name = str(repo.get("full_name") or "").strip()
        repo_name = str(repo.get("name") or "").strip()
        html_url = str(repo.get("html_url") or f"https://github.com/{full_name}")
        desc = _strip_markdown_noise(str(repo.get("description") or ""))
        stars = int(repo.get("stargazers_count") or 0)
        topics = [str(t).lower() for t in (repo.get("topics") or [])[:6]]
        if not full_name or not _is_safe_text(desc):
            return None

        limits = self.config.get("limits") or {}
        max_code = int(limits.get("max_code_chars", 1800))
        readme_obj = self._get_json(f"https://api.github.com/repos/{full_name}/readme", self._github_headers())
        readme_md = ""
        if isinstance(readme_obj, dict) and readme_obj.get("content"):
            try:
                readme_md = base64.b64decode(readme_obj["content"]).decode("utf-8", errors="ignore")
            except Exception:
                readme_md = ""

        sec_head, code_snippet = _extract_readme_example(readme_md, lang, max_code_chars=max_code)
        if not code_snippet:
            return None

        sec_note = f" (bagian `{sec_head}`)" if sec_head else ""
        answer = (
            f"**{full_name}** ({lic}, {stars:,}★) adalah proyek open-source `{lang}`: {desc or 'Pustaka/proyek referensi komunitas'}.\n"
            f"Contoh pola kode dari dokumentasi repositori resmi{sec_note} ({html_url})."
        )
        if not _is_safe_text(answer):
            return None

        entry_id = f"oss_gh_{lang}_{_slugify(full_name)}"
        kw_list = list(dict.fromkeys([k for k in [repo_name.lower(), lang, *topics] if k and len(k) >= 2]))[:10]
        tags = list(dict.fromkeys(["continuous_learned", "github_oss", f"license:{lic.lower()}", *(extra_tags or [])]))
        return {
            "id": entry_id,
            "language": lang,
            "intent": intent_hint,
            "keywords": kw_list,
            "question_examples": [
                f"contoh kode menggunakan {repo_name} di {lang}",
                f"cara pakai library {repo_name} {lang}",
            ],
            "answer": answer[: int(limits.get("max_answer_chars", 950))],
            "code_snippet": code_snippet,
            "code_template": "",
            "tags": tags,
            "min_sdk_version": "",
            "max_sdk_version": "",
            "verified": True,
            "source": f"GitHub OSS: {full_name} ({lic}) - {html_url}",
        }

    def harvest_github_oss_repos(
        self,
        languages: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Memanen contoh kode dari repo open-source GitHub lintas 20+ bahasa dengan rotasi otomatis."""
        candidates: list[dict[str, Any]] = []
        limits = self.config.get("limits") or {}
        rotate_pages = max(1, int(limits.get("rotate_pages", 5)))
        page_num = (self.rotation_seed % rotate_pages) + 1
        hdrs = self._github_headers()

        all_topics = list(self.config.get("github_discovery_topics") or [])
        if languages:
            selected_topics = [t for t in all_topics if normalize_language_name(t.get("language")) in languages]
        else:
            topics_per_run = max(1, int(limits.get("topics_per_run", 8)))
            if len(all_topics) > topics_per_run:
                start_i = (self.rotation_seed * topics_per_run) % len(all_topics)
                selected_topics = [all_topics[(start_i + k) % len(all_topics)] for k in range(topics_per_run)]
            else:
                selected_topics = all_topics

        for topic_cfg in selected_topics:
            lang = normalize_language_name(topic_cfg.get("language"))
            q = str(topic_cfg.get("query") or "").strip()
            if not q:
                continue
            per_page = min(max(int(topic_cfg.get("per_page", 3)), 1), 8)
            intent_hint = str(topic_cfg.get("intent_hint") or "general_qa").strip().lower()

            search_url = (
                "https://api.github.com/search/repositories?"
                + urllib.parse.urlencode(
                    {"q": q, "sort": "stars", "order": "desc", "per_page": per_page, "page": page_num}
                )
            )
            data = self._get_json(search_url, hdrs)
            if not isinstance(data, dict):
                continue

            for repo in data.get("items") or []:
                cand = self._extract_candidate_from_repo(repo, forced_lang=lang, intent_hint=intent_hint)
                if cand:
                    candidates.append(cand)
        return candidates

    def harvest_dynamic_any_language_oss(
        self,
        languages: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Penemuan otomatis lintas BAHASA APA PUN di GitHub (tanpa dibatasi daftar bahasa statis!)."""
        dyn_cfg = self.config.get("dynamic_any_language_discovery") or {}
        if not dyn_cfg.get("enabled", False):
            return []
        queries = list(dyn_cfg.get("queries") or [])
        if not queries:
            return []

        per_query = min(max(int(dyn_cfg.get("per_query", 4)), 1), 8)
        rotate_pages = max(1, int((self.config.get("limits") or {}).get("rotate_pages", 5)))
        page_num = ((self.rotation_seed // 2) % rotate_pages) + 1
        # Pilih 2 query dinamis yang bergilir setiap siklus
        q_slice = [queries[(self.rotation_seed + i) % len(queries)] for i in range(min(2, len(queries)))]

        candidates: list[dict[str, Any]] = []
        hdrs = self._github_headers()
        for q in q_slice:
            search_url = (
                "https://api.github.com/search/repositories?"
                + urllib.parse.urlencode(
                    {"q": q, "sort": "updated", "order": "desc", "per_page": per_query, "page": page_num}
                )
            )
            data = self._get_json(search_url, hdrs)
            if not isinstance(data, dict):
                continue
            for repo in data.get("items") or []:
                detected_lang = normalize_language_name(repo.get("language"))
                if languages and detected_lang not in languages:
                    continue
                cand = self._extract_candidate_from_repo(
                    repo,
                    forced_lang=None,
                    intent_hint="general_qa",
                    extra_tags=["any_language_discovery"],
                )
                if cand:
                    candidates.append(cand)
        return candidates

    def harvest_active_learning_topics(
        self,
        languages: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Memanen repo OSS GitHub khusus untuk topik yang sering membuat asisten ABSTAIN pada sesi user."""
        if not self.active_topics_path.exists():
            return []
        try:
            items = json.loads(self.active_topics_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        if not isinstance(items, list):
            return []

        candidates: list[dict[str, Any]] = []
        hdrs = self._github_headers()
        for item in items[:4]:
            if not isinstance(item, dict):
                continue
            topic_q = str(item.get("query") or "").strip()
            lang = normalize_language_name(item.get("language"))
            if not topic_q or (languages and lang != "general" and lang not in languages):
                continue
            gh_q = f"{topic_q} stars:>=50" + (f" language:{lang}" if lang != "general" else "")
            search_url = (
                "https://api.github.com/search/repositories?"
                + urllib.parse.urlencode({"q": gh_q, "sort": "stars", "order": "desc", "per_page": 2})
            )
            data = self._get_json(search_url, hdrs)
            if not isinstance(data, dict):
                continue
            for repo in data.get("items") or []:
                cand = self._extract_candidate_from_repo(
                    repo,
                    forced_lang=lang if lang != "general" else None,
                    intent_hint=str(item.get("intent") or "general_qa"),
                    extra_tags=["active_learning_requested"],
                )
                if cand:
                    candidates.append(cand)
        return candidates

    def harvest_official_github_releases(
        self,
        languages: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Memanen informasi rilis terbaru resmi lintas bahasa & framework."""
        candidates: list[dict[str, Any]] = []
        hdrs = self._github_headers()
        max_ans = int((self.config.get("limits") or {}).get("max_answer_chars", 950))
        all_rels = list(self.config.get("official_github_releases") or [])
        if languages:
            rel_slice = [r for r in all_rels if normalize_language_name(r.get("language")) in languages]
        else:
            # Rotasi 6 rilis resmi per siklus agar cepat & hemat rate limit
            k_rel = min(6, len(all_rels))
            start_r = (self.rotation_seed * k_rel) % max(1, len(all_rels))
            rel_slice = [all_rels[(start_r + i) % len(all_rels)] for i in range(k_rel)]

        for rel_cfg in rel_slice:
            lang = normalize_language_name(rel_cfg.get("language"))
            repo = str(rel_cfg.get("repo") or "").strip()
            label = str(rel_cfg.get("label") or repo).strip()
            if not repo:
                continue

            data = self._get_json(f"https://api.github.com/repos/{repo}/releases/latest", hdrs)
            if not isinstance(data, dict):
                continue
            tag = str(data.get("tag_name") or "").strip()
            rel_url = str(data.get("html_url") or f"https://github.com/{repo}/releases")
            body_clean = _strip_markdown_noise(str(data.get("body") or ""))[:420]
            pub_date = str(data.get("published_at") or "")[:10]
            if not tag or not _is_safe_text(body_clean):
                continue

            ver_digits = re.search(r"\d+\.\d+(?:\.\d+)?", tag)
            clean_ver = ver_digits.group(0) if ver_digits else ""
            repo_short = repo.split("/")[-1].lower()
            answer = (
                f"Rilis resmi terbaru **{label}** adalah versi **`{tag}`** (dirilis {pub_date or 'terbaru'}).\n"
                f"Ringkasan rilis: {body_clean or 'Lihat catatan rilis resmi pada repositori.'}\n"
                f"Referensi resmi: {rel_url}"
            )
            candidates.append(
                {
                    "id": f"official_rel_{lang}_{_slugify(repo_short)}_{_slugify(tag)}",
                    "language": lang,
                    "intent": "general_qa",
                    "keywords": list(dict.fromkeys([repo_short, label.lower(), "rilis", "release", "terbaru", tag.lower(), lang])),
                    "question_examples": [
                        f"versi terbaru {repo_short} apa saja perubahannya di {lang}",
                        f"changelog rilis terbaru {label} {tag}",
                    ],
                    "answer": answer[:max_ans],
                    "code_snippet": "",
                    "code_template": "",
                    "tags": ["continuous_learned", "official_release"],
                    "min_sdk_version": clean_ver,
                    "max_sdk_version": "",
                    "verified": True,
                    "source": f"Official Release: {label} {tag} ({rel_url})",
                }
            )
        return candidates

    def harvest_official_registries(
        self,
        languages: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Memanen metadata resmi dari pub.dev, PyPI, npm, crates.io, Packagist (PHP), & RubyGems."""
        candidates: list[dict[str, Any]] = []
        regs = self.config.get("official_registries") or {}
        max_ans = int((self.config.get("limits") or {}).get("max_answer_chars", 950))

        # 1. pub.dev (Dart / Flutter)
        if not languages or "dart" in languages:
            for pkg in regs.get("pub_dev") or []:
                data = self._get_json(f"https://pub.dev/api/packages/{urllib.parse.quote(str(pkg))}")
                if not isinstance(data, dict):
                    continue
                latest = data.get("latest") or {}
                pubspec = latest.get("pubspec") or {}
                ver = str(latest.get("version") or "").strip()
                desc = _strip_markdown_noise(str(pubspec.get("description") or ""))
                if not ver or not desc or not _is_safe_text(desc):
                    continue
                candidates.append(
                    {
                        "id": f"official_pubdev_{_slugify(pkg)}_{_slugify(ver)}",
                        "language": "dart",
                        "intent": "general_qa",
                        "keywords": [str(pkg).lower(), "pub.dev", "flutter", "package", "versi"],
                        "question_examples": [
                            f"versi terbaru package {pkg} di pub.dev flutter",
                            f"cara install package {pkg} di pubspec.yaml flutter",
                        ],
                        "answer": (
                            f"Paket resmi **`{pkg}`** di pub.dev (versi stabil terbaru **`^{ver}`**): {desc}\n"
                            f"Tambahkan ke `pubspec.yaml` dengan `flutter pub add {pkg}`."
                        )[:max_ans],
                        "code_snippet": "",
                        "code_template": "",
                        "tags": ["continuous_learned", "official_registry", "pub_dev"],
                        "min_sdk_version": "",
                        "max_sdk_version": "",
                        "verified": True,
                        "source": f"Official pub.dev: {pkg} {ver} (https://pub.dev/packages/{pkg})",
                    }
                )

        # 2. PyPI (Python)
        if not languages or "python" in languages:
            for pkg in regs.get("pypi") or []:
                data = self._get_json(f"https://pypi.org/pypi/{urllib.parse.quote(str(pkg))}/json")
                if not isinstance(data, dict):
                    continue
                info = data.get("info") or {}
                ver = str(info.get("version") or "").strip()
                summary = _strip_markdown_noise(str(info.get("summary") or ""))
                req_py = str(info.get("requires_python") or "").strip()
                if not ver or not summary or not _is_safe_text(summary):
                    continue
                py_note = f" (membutuhkan Python `{req_py}`)" if req_py else ""
                candidates.append(
                    {
                        "id": f"official_pypi_{_slugify(pkg)}_{_slugify(ver)}",
                        "language": "python",
                        "intent": "general_qa",
                        "keywords": [str(pkg).lower(), "pypi", "pip", "package", "versi"],
                        "question_examples": [
                            f"versi terbaru library {pkg} di pypi python",
                            f"cara install paket {pkg} di python",
                        ],
                        "answer": (
                            f"Paket resmi **`{pkg}`** di PyPI (versi stabil terbaru **`{ver}`**{py_note}): {summary}\n"
                            f"Install di virtual environment lokal dengan `pip install {pkg}=={ver}`."
                        )[:max_ans],
                        "code_snippet": "",
                        "code_template": "",
                        "tags": ["continuous_learned", "official_registry", "pypi"],
                        "min_sdk_version": "",
                        "max_sdk_version": "",
                        "verified": True,
                        "source": f"Official PyPI: {pkg} {ver} (https://pypi.org/project/{pkg}/)",
                    }
                )

        # 3. npm (JavaScript / TypeScript)
        if not languages or "javascript" in languages or "typescript" in languages:
            for pkg in regs.get("npm") or []:
                data = self._get_json(f"https://registry.npmjs.org/{urllib.parse.quote(str(pkg))}/latest")
                if not isinstance(data, dict):
                    continue
                ver = str(data.get("version") or "").strip()
                desc = _strip_markdown_noise(str(data.get("description") or ""))
                if not ver or not desc or not _is_safe_text(desc):
                    continue
                candidates.append(
                    {
                        "id": f"official_npm_{_slugify(pkg)}_{_slugify(ver)}",
                        "language": "javascript",
                        "intent": "general_qa",
                        "keywords": [str(pkg).lower(), "npm", "nodejs", "package", "versi"],
                        "question_examples": [
                            f"versi terbaru package {pkg} di npm nodejs",
                            f"cara install {pkg} di nodejs npm",
                        ],
                        "answer": (
                            f"Paket resmi **`{pkg}`** di npm (versi terbaru **`^{ver}`**): {desc}\n"
                            f"Pasang di proyek Node.js Anda dengan `npm install {pkg}`."
                        )[:max_ans],
                        "code_snippet": "",
                        "code_template": "",
                        "tags": ["continuous_learned", "official_registry", "npm"],
                        "min_sdk_version": "",
                        "max_sdk_version": "",
                        "verified": True,
                        "source": f"Official npm: {pkg} {ver} (https://www.npmjs.com/package/{pkg})",
                    }
                )

        # 4. crates.io (Rust)
        if not languages or "rust" in languages:
            for pkg in regs.get("crates_io") or []:
                data = self._get_json(f"https://crates.io/api/v1/crates/{urllib.parse.quote(str(pkg))}")
                if not isinstance(data, dict):
                    continue
                crate = data.get("crate") or {}
                ver = str(crate.get("max_stable_version") or crate.get("newest_version") or "").strip()
                desc = _strip_markdown_noise(str(crate.get("description") or ""))
                if not ver or not desc or not _is_safe_text(desc):
                    continue
                candidates.append(
                    {
                        "id": f"official_crates_{_slugify(pkg)}_{_slugify(ver)}",
                        "language": "rust",
                        "intent": "general_qa",
                        "keywords": [str(pkg).lower(), "crates.io", "cargo", "crate", "versi"],
                        "question_examples": [
                            f"versi terbaru crate {pkg} di crates.io rust",
                            f"cara menambahkan crate {pkg} di Cargo.toml rust",
                        ],
                        "answer": (
                            f"Crate resmi **`{pkg}`** di crates.io (versi stabil terbaru **`{ver}`**): {desc}\n"
                            f"Tambahkan ke proyek Rust Anda dengan `cargo add {pkg}`."
                        )[:max_ans],
                        "code_snippet": "",
                        "code_template": "",
                        "tags": ["continuous_learned", "official_registry", "crates_io"],
                        "min_sdk_version": "",
                        "max_sdk_version": "",
                        "verified": True,
                        "source": f"Official crates.io: {pkg} {ver} (https://crates.io/crates/{pkg})",
                    }
                )

        # 5. Packagist (PHP / Composer)
        if not languages or "php" in languages:
            for pkg in regs.get("packagist") or []:
                pkg_str = str(pkg).strip()
                if "/" not in pkg_str:
                    continue
                data = self._get_json(f"https://repo.packagist.org/p2/{pkg_str}.json")
                if not isinstance(data, dict):
                    continue
                versions = (data.get("packages") or {}).get(pkg_str) or []
                if not versions or not isinstance(versions[0], dict):
                    continue
                latest = versions[0]
                ver = str(latest.get("version") or "").strip()
                desc = _strip_markdown_noise(str(latest.get("description") or ""))
                if not ver or not desc or not _is_safe_text(desc):
                    continue
                short_name = pkg_str.split("/")[-1].lower()
                candidates.append(
                    {
                        "id": f"official_packagist_{_slugify(pkg_str)}_{_slugify(ver)}",
                        "language": "php",
                        "intent": "general_qa",
                        "keywords": [short_name, pkg_str.lower(), "composer", "packagist", "php", "versi"],
                        "question_examples": [
                            f"versi terbaru paket {pkg_str} di packagist php",
                            f"cara install {pkg_str} dengan composer php",
                        ],
                        "answer": (
                            f"Paket resmi **`{pkg_str}`** di Packagist (versi terbaru **`{ver}`**): {desc}\n"
                            f"Pasang di proyek PHP Anda dengan `composer require {pkg_str}`."
                        )[:max_ans],
                        "code_snippet": "",
                        "code_template": "",
                        "tags": ["continuous_learned", "official_registry", "packagist"],
                        "min_sdk_version": "",
                        "max_sdk_version": "",
                        "verified": True,
                        "source": f"Official Packagist: {pkg_str} {ver} (https://packagist.org/packages/{pkg_str})",
                    }
                )

        # 6. RubyGems (Ruby)
        if not languages or "ruby" in languages:
            for gem in regs.get("rubygems") or []:
                gem_str = str(gem).strip()
                data = self._get_json(f"https://rubygems.org/api/v1/gems/{urllib.parse.quote(gem_str)}.json")
                if not isinstance(data, dict):
                    continue
                ver = str(data.get("version") or "").strip()
                info = _strip_markdown_noise(str(data.get("info") or ""))
                if not ver or not info or not _is_safe_text(info):
                    continue
                candidates.append(
                    {
                        "id": f"official_rubygems_{_slugify(gem_str)}_{_slugify(ver)}",
                        "language": "ruby",
                        "intent": "general_qa",
                        "keywords": [gem_str.lower(), "rubygems", "gem", "ruby", "versi"],
                        "question_examples": [
                            f"versi terbaru gem {gem_str} di rubygems ruby",
                            f"cara install gem {gem_str} di ruby",
                        ],
                        "answer": (
                            f"Gem resmi **`{gem_str}`** di RubyGems (versi terbaru **`{ver}`**): {info}\n"
                            f"Pasang di proyek Ruby Anda dengan `gem install {gem_str}` atau tambahkan ke `Gemfile`."
                        )[:max_ans],
                        "code_snippet": "",
                        "code_template": "",
                        "tags": ["continuous_learned", "official_registry", "rubygems"],
                        "min_sdk_version": "",
                        "max_sdk_version": "",
                        "verified": True,
                        "source": f"Official RubyGems: {gem_str} {ver} (https://rubygems.org/gems/{gem_str})",
                    }
                )

        return candidates

    def harvest_all(
        self,
        languages: list[str] | None = None,
        max_candidates: int | None = None,
    ) -> list[dict[str, Any]]:
        """Menjalankan seluruh sumber harvest (Active Topics + Polyglot Topics + Any-Language Discovery + Releases + 6 Registries)."""
        lang_set = {normalize_language_name(l) for l in (languages or []) if l.strip()} or None
        cap = max_candidates or int((self.config.get("limits") or {}).get("max_new_entries_per_run", 15))

        collected: list[dict[str, Any]] = []
        collected.extend(self.harvest_active_learning_topics(lang_set))
        collected.extend(self.multi_source.harvest_all_sources(lang_set))
        collected.extend(self.harvest_github_oss_repos(lang_set))
        collected.extend(self.harvest_dynamic_any_language_oss(lang_set))
        collected.extend(self.harvest_official_github_releases(lang_set))
        collected.extend(self.harvest_official_registries(lang_set))

        seen: set[str] = set()
        unique: list[dict[str, Any]] = []
        for item in collected:
            cid = str(item.get("id") or "")
            if cid and cid not in seen:
                seen.add(cid)
                unique.append(item)
        return unique[: max(1, cap * 4)]
