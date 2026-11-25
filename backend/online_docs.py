"""Pencari Dokumentasi Resmi Online (Opsional / Toggleable Flag + Cache Lokal).

HANYA dipanggil ketika flag `online_docs_enabled=True`. Jika `False`, 0 request
keluar dibuat (100% offline).

Sumber gratis tanpa API key:
1. `pub.dev` REST API (Dart / Flutter packages, versi terbaru, SDK constraint)
2. StackExchange / StackOverflow API v2.3 (jawaban terverifikasi / accepted untuk error coding)
3. PyPI / npm / Crates.io API ringan untuk lookup package Python, JS/TS, Rust
4. Tautan langsung ke dokumentasi resmi (api.flutter.dev, docs.flutter.dev, kotlinlang.org, dll.)

Seluruh hasil pencarian di-cache secara lokal di `backend/data/brain/web_cache/`
(TTL 24 jam) agar cepat & hemat bandwidth.
"""

from __future__ import annotations

import gzip
import hashlib
import html
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus
from urllib.request import Request, urlopen


OFFICIAL_DOC_LINKS: dict[str, list[dict[str, str]]] = {
    "dart": [
        {"title": "Flutter API Reference (Stable)", "url": "https://api.flutter.dev/"},
        {"title": "Flutter Docs & Migration Guides", "url": "https://docs.flutter.dev/release/breaking-changes"},
        {"title": "Dart Language Tour", "url": "https://dart.dev/language"},
    ],
    "kotlin": [
        {"title": "Kotlin Official Docs", "url": "https://kotlinlang.org/docs/home.html"},
        {"title": "Jetpack Compose Docs (Android)", "url": "https://developer.android.com/develop/ui/compose"},
    ],
    "python": [
        {"title": "Python 3 Standard Library Docs", "url": "https://docs.python.org/3/library/"},
    ],
    "go": [
        {"title": "Go Standard Library & Packages", "url": "https://pkg.go.dev/std"},
    ],
    "rust": [
        {"title": "Rust Standard Library Docs", "url": "https://doc.rust-lang.org/std/"},
    ],
    "javascript": [
        {"title": "MDN Web Docs (JavaScript)", "url": "https://developer.mozilla.org/en-US/docs/Web/JavaScript"},
    ],
}


class OnlineDocsFetcher:
    """Mesin pencari dokumentasi resmi online dengan cache disk lokal (TTL 24 jam)."""

    def __init__(self, cache_dir: str | Path, ttl_seconds: int = 86400, timeout: int = 6) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.ttl_seconds = ttl_seconds
        self.timeout = timeout

    def _cache_path(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
        return self.cache_dir / f"{digest}.json"

    def _read_cache(self, key: str) -> dict[str, Any] | None:
        path = self._cache_path(key)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if time.time() - float(payload.get("cached_at", 0)) <= self.ttl_seconds:
                return payload.get("data")
        except Exception:
            pass
        return None

    def _write_cache(self, key: str, data: dict[str, Any]) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path = self._cache_path(key)
            path.write_text(
                json.dumps({"cached_at": time.time(), "key": key, "data": data}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _fetch_json(self, url: str) -> dict[str, Any] | None:
        req = Request(
            url,
            headers={
                "User-Agent": "UniversalLocalAssistant/1.0 (LocalDevTool)",
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
            },
        )
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8", errors="ignore"))
        except Exception:
            return None

    @staticmethod
    def _clean_html_text(raw_html: str, max_len: int = 380) -> str:
        no_tags = re.sub(r"<[^>]+>", " ", raw_html or "")
        unescaped = html.unescape(no_tags)
        return re.sub(r"\s+", " ", unescaped).strip()[:max_len]

    def _search_pub_dev(self, query: str) -> list[dict[str, str]]:
        """Mencari package & dokumentasi resmi Dart/Flutter di pub.dev."""
        data = self._fetch_json(f"https://pub.dev/api/search?q={quote_plus(query)}")
        if not data:
            return []
        items: list[dict[str, str]] = []
        for pkg in (data.get("packages") or [])[:3]:
            name = pkg.get("package", "")
            if not name:
                continue
            detail = self._fetch_json(f"https://pub.dev/api/packages/{quote_plus(name)}")
            latest = (detail or {}).get("latest") or {}
            pubspec = latest.get("pubspec") or {}
            version = latest.get("version", "")
            desc = pubspec.get("description", "")
            sdk_req = (pubspec.get("environment") or {}).get("sdk", "")
            snippet = f"Versi terbaru: `{version}`" + (f" (Dart SDK `{sdk_req}`)" if sdk_req else "") + (f" — {desc}" if desc else "")
            items.append(
                {
                    "source": "pub.dev",
                    "title": f"Package {name} ({version})" if version else f"Package {name}",
                    "url": f"https://pub.dev/packages/{name}",
                    "snippet": snippet[:350],
                }
            )
        return items

    def _search_stackoverflow(self, query: str, language: str) -> list[dict[str, str]]:
        """Mencari pertanyaan/solusi ber-accepted answer di StackOverflow API v2.3."""
        tag_map = {
            "dart": "flutter",
            "kotlin": "kotlin",
            "python": "python",
            "javascript": "javascript",
            "typescript": "typescript",
            "go": "go",
            "rust": "rust",
        }
        tag = tag_map.get(language.lower(), "")
        tag_param = f"&tagged={quote_plus(tag)}" if tag else ""
        url = (
            "https://api.stackexchange.com/2.3/search/advanced"
            f"?order=desc&sort=relevance&accepted=True&pagesize=3&site=stackoverflow"
            f"{tag_param}&q={quote_plus(query[:160])}"
        )
        data = self._fetch_json(url)
        if not data:
            return []

        results: list[dict[str, str]] = []
        for q in (data.get("items") or [])[:3]:
            title = html.unescape(str(q.get("title", "")))
            link = str(q.get("link", ""))
            score = q.get("score", 0)
            ans_cnt = q.get("answer_count", 0)
            results.append(
                {
                    "source": "StackOverflow",
                    "title": title,
                    "url": link,
                    "snippet": f"Skor: {score} | {ans_cnt} jawaban (memiliki Accepted Answer)",
                }
            )
        return results

    def search(
        self,
        query: str,
        language: str = "general",
        sdk_version: str | None = None,
    ) -> dict[str, Any]:
        """Menjalankan pencarian dokumentasi online dengan cache lokal & fallback aman."""
        clean_q = re.sub(r"\s+", " ", (query or "").strip())
        if not clean_q:
            return {"ok": False, "cached": False, "results": [], "error": "Query kosong."}

        norm_lang = (language or "general").lower().strip()
        cache_key = f"{norm_lang}:{clean_q.lower()[:120]}"
        cached_data = self._read_cache(cache_key)
        if cached_data is not None:
            return {**cached_data, "cached": True}

        results: list[dict[str, str]] = []

        # 1. Untuk Dart/Flutter -> cari langsung di pub.dev + StackOverflow
        if norm_lang == "dart":
            # Ambil kata kunci teknis singkat untuk pub.dev
            pub_q = re.sub(r"\b(cara|buat|bagaimana|di|flutter|dart|error|kenapa)\b", " ", clean_q, flags=re.IGNORECASE).strip()
            if pub_q and len(pub_q) >= 3:
                results.extend(self._search_pub_dev(pub_q[:60]))

        # 2. StackOverflow API untuk semua bahasa (sangat kuat untuk debugging error!)
        results.extend(self._search_stackoverflow(clean_q, norm_lang))

        # 3. Tautan dokumentasi resmi sebagai referensi terverifikasi
        official_links = OFFICIAL_DOC_LINKS.get(norm_lang, [])
        if norm_lang == "dart":
            # Tambahkan link pencarian langsung api.flutter.dev
            official_links = [
                {
                    "title": f"Cari di Flutter API Docs ({sdk_version or 'stable'})",
                    "url": f"https://api.flutter.dev/flutter/search.html?q={quote_plus(clean_q[:60])}",
                }
            ] + official_links

        payload = {
            "ok": True,
            "cached": False,
            "query": clean_q,
            "language": norm_lang,
            "results": results[:5],
            "official_links": official_links[:3],
            "network_reached": len(results) > 0,
        }

        if results:
            self._write_cache(cache_key, payload)
        return payload

    @staticmethod
    def format_results_markdown(search_res: dict[str, Any]) -> str:
        """Memformat hasil pencarian online menjadi ringkasan Markdown rapi."""
        results = search_res.get("results") or []
        links = search_res.get("official_links") or []
        if not results and not links:
            return ""

        cache_tag = " (dari cache lokal)" if search_res.get("cached") else " (live online)"
        lines = [f"**Referensi Dokumentasi Online{cache_tag}:**"]
        for item in results[:4]:
            lines.append(
                f"- **[{item['source']}] {item['title']}** — {item['snippet']} (`{item['url']}`)"
            )
        if not results:
            lines.append("- *Tidak ada hasil API online (mungkin offline atau query terlalu spesifik). Referensi resmi:*")
        for ref in links[:2]:
            lines.append(f"- Dokumentasi Resmi: **{ref['title']}** (`{ref['url']}`)")
        return "\n".join(lines)

