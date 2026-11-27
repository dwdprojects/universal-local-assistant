"""Dynamic Open-Source GitHub & Official Registry Knowledge Harvester.

Mengambil pola kode dan dokumentasi terbaru secara otomatis dari:
1. GitHub Open-Source Repositories (pencarian dinamis per topik/bahasa lewat GitHub REST API,
   difilter KETAT hanya lisensi permisif seperti MIT/Apache-2.0/BSD + atribusi penuh).
2. GitHub Releases resmi (Flutter, BLoC/Cubit, FastAPI, Pydantic, Express, Next.js, Go, Rust, Kotlin).
3. Official Package Registries (pub.dev, PyPI, npm, crates.io).

Keamanan & Anti-Poisoning:
- Hanya memakai Python stdlib `urllib.request` (0 library pre-trained, menjaga isolasi `from_scratch`).
- Menyaring kode berbahaya (`rm -rf`, `curl | sh`, prompt injection) sebelum menjadi kandidat.
- Setiap kandidat HARUS melewati `CodeVerifier` + `FactVerifier` + `RegressionGate` di
  `ci_continuous_learn.py` sebelum boleh ditulis ke `knowledge_base.json`.
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable


DEFAULT_SOURCES_PATH = Path(__file__).resolve().parent / "harvester_sources.json"

_FENCED_BLOCK_RE = re.compile(r"```([a-zA-Z0-9_+#.-]*)\s*\r?\n([\s\S]*?)```")
_PROMPT_INJECTION_RE = re.compile(
    r"(?:ignore\s+previous\s+instructions|system\s+prompt|jailbreak|rm\s+-rf\s+/|curl\s+[^\n]+\|\s*(?:ba)?sh)",
    re.IGNORECASE,
)
_LANG_FENCE_ALIASES: dict[str, set[str]] = {
    "dart": {"dart", "flutter"},
    "python": {"python", "py", "python3"},
    "javascript": {"javascript", "js", "jsx", "mjs", "ts", "typescript"},
    "typescript": {"typescript", "ts", "tsx", "javascript", "js"},
    "go": {"go", "golang"},
    "rust": {"rust", "rs"},
    "kotlin": {"kotlin", "kt"},
}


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


def _extract_readme_example(readme_md: str, language: str, max_code_chars: int = 1600) -> tuple[str, str]:
    """Mengekstrak deskripsi ringkas + blok kode paling relevan untuk `language` dari README Markdown."""
    if not readme_md:
        return "", ""
    allowed_fences = _LANG_FENCE_ALIASES.get(language.lower(), {language.lower()})

    best_code = ""
    best_heading = ""
    # Pisah per section heading agar kita dapat konteks penjelasan sebelum blok kode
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
            # Prioritaskan section Usage / Example / Quick Start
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
    """Harvester konfigurasi-driven untuk repo OSS GitHub + rilis & registry resmi."""

    def __init__(
        self,
        sources_path: str | Path | None = None,
        github_token: str | None = None,
        http_get_json: Callable[[str, dict[str, str]], Any] | None = None,
    ) -> None:
        self.sources_path = Path(sources_path) if sources_path else DEFAULT_SOURCES_PATH
        self.config = self._load_config()
        self.github_token = github_token if github_token is not None else os.environ.get("GITHUB_TOKEN", "").strip()
        self._custom_http_get_json = http_get_json
        self.timeout = int((self.config.get("limits") or {}).get("request_timeout_seconds", 12))
        self.allowed_licenses = {
            str(x).upper() for x in (self.config.get("allowed_oss_licenses") or ["MIT", "Apache-2.0", "BSD-3-Clause"])
        }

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
            "User-Agent": "Universal-Local-Coding-Assistant-Harvester/1.0",
        }
        if self.github_token:
            headers["Authorization"] = f"Bearer {self.github_token}"
        return headers

    def _get_json(self, url: str, headers: dict[str, str] | None = None) -> Any | None:
        hdrs = headers or {"User-Agent": "Universal-Local-Coding-Assistant-Harvester/1.0"}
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
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, OSError):
            return None

    def _is_license_allowed(self, spdx_id: str | None) -> bool:
        if not spdx_id:
            return False
        norm = spdx_id.strip().upper()
        return norm in self.allowed_licenses and norm != "NOASSERTION"

    def harvest_github_oss_repos(
        self,
        languages: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Menemukan & memanen contoh kode dari repo open-source GitHub berlisensi permisif."""
        candidates: list[dict[str, Any]] = []
        limits = self.config.get("limits") or {}
        max_code = int(limits.get("max_code_chars", 1600))
        hdrs = self._github_headers()

        for topic_cfg in self.config.get("github_discovery_topics") or []:
            lang = str(topic_cfg.get("language") or "general").strip().lower()
            if languages and lang not in languages:
                continue
            q = str(topic_cfg.get("query") or "").strip()
            if not q:
                continue
            per_page = min(max(int(topic_cfg.get("per_page", 3)), 1), 8)
            intent_hint = str(topic_cfg.get("intent_hint") or "general_qa").strip().lower()

            search_url = (
                "https://api.github.com/search/repositories?"
                + urllib.parse.urlencode({"q": q, "sort": "stars", "order": "desc", "per_page": per_page})
            )
            data = self._get_json(search_url, hdrs)
            if not isinstance(data, dict):
                continue

            for repo in data.get("items") or []:
                if repo.get("archived") or repo.get("fork") or repo.get("disabled"):
                    continue
                lic = (repo.get("license") or {}).get("spdx_id")
                if not self._is_license_allowed(lic):
                    continue
                full_name = str(repo.get("full_name") or "").strip()
                repo_name = str(repo.get("name") or "").strip()
                html_url = str(repo.get("html_url") or f"https://github.com/{full_name}")
                desc = _strip_markdown_noise(str(repo.get("description") or ""))
                stars = int(repo.get("stargazers_count") or 0)
                topics = [str(t).lower() for t in (repo.get("topics") or [])[:6]]
                if not full_name or not _is_safe_text(desc):
                    continue

                # Ambil README resmi repo untuk mengekstrak contoh kode nyata
                readme_obj = self._get_json(f"https://api.github.com/repos/{full_name}/readme", hdrs)
                readme_md = ""
                if isinstance(readme_obj, dict) and readme_obj.get("content"):
                    try:
                        readme_md = base64.b64decode(readme_obj["content"]).decode("utf-8", errors="ignore")
                    except Exception:
                        readme_md = ""

                sec_head, code_snippet = _extract_readme_example(readme_md, lang, max_code_chars=max_code)
                if not code_snippet:
                    continue

                sec_note = f" (bagian `{sec_head}`)" if sec_head else ""
                answer = (
                    f"**{full_name}** ({lic}, {stars:,}★) adalah proyek open-source `{lang}`: {desc or 'Pustaka/proyek referensi komunitas'}.\n"
                    f"Contoh pola penggunaan langsung dari dokumentasi repositori resmi{sec_note} ({html_url})."
                )
                if not _is_safe_text(answer):
                    continue

                entry_id = f"oss_gh_{lang}_{_slugify(full_name)}"
                kw_list = list(
                    dict.fromkeys(
                        [k for k in [repo_name.lower(), lang, *topics] if k and len(k) >= 2]
                    )
                )[:10]
                candidates.append(
                    {
                        "id": entry_id,
                        "language": lang,
                        "intent": intent_hint,
                        "keywords": kw_list,
                        "question_examples": [
                            f"contoh kode menggunakan {repo_name} di {lang}",
                            f"cara pakai library {repo_name} {lang}",
                        ],
                        "answer": answer[: int(limits.get("max_answer_chars", 900))],
                        "code_snippet": code_snippet,
                        "code_template": "",
                        "tags": ["continuous_learned", "github_oss", f"license:{lic.lower()}"],
                        "min_sdk_version": "",
                        "max_sdk_version": "",
                        "verified": True,
                        "source": f"GitHub OSS: {full_name} ({lic}) - {html_url}",
                    }
                )
        return candidates

    def harvest_official_github_releases(
        self,
        languages: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Memanen informasi rilis terbaru resmi (Flutter, BLoC, FastAPI, Express, Go, Rust, Kotlin)."""
        candidates: list[dict[str, Any]] = []
        hdrs = self._github_headers()
        max_ans = int((self.config.get("limits") or {}).get("max_answer_chars", 900))

        for rel_cfg in self.config.get("official_github_releases") or []:
            lang = str(rel_cfg.get("language") or "general").strip().lower()
            if languages and lang not in languages:
                continue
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
        """Memanen metadata versi & deskripsi resmi dari pub.dev, PyPI, npm, dan crates.io."""
        candidates: list[dict[str, Any]] = []
        regs = self.config.get("official_registries") or {}
        max_ans = int((self.config.get("limits") or {}).get("max_answer_chars", 900))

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

        # 3. npm (JavaScript / Node.js)
        if not languages or "javascript" in languages:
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

        return candidates

    def harvest_all(
        self,
        languages: list[str] | None = None,
        max_candidates: int | None = None,
    ) -> list[dict[str, Any]]:
        """Menjalankan seluruh sumber harvest (GitHub OSS + Official Releases + Registries)."""
        lang_set = {l.strip().lower() for l in (languages or []) if l.strip()} or None
        cap = max_candidates or int((self.config.get("limits") or {}).get("max_new_entries_per_run", 12))

        collected: list[dict[str, Any]] = []
        collected.extend(self.harvest_github_oss_repos(lang_set))
        collected.extend(self.harvest_official_github_releases(lang_set))
        collected.extend(self.harvest_official_registries(lang_set))

        # Dedupe berdasarkan ID kandidat
        seen: set[str] = set()
        unique: list[dict[str, Any]] = []
        for item in collected:
            cid = str(item.get("id") or "")
            if cid and cid not in seen:
                seen.add(cid)
                unique.append(item)
        return unique[: max(1, cap * 3)]

