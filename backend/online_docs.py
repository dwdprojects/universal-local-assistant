"""Mesin Web Search & Live Page Scraping Lokal (Opsional / Flag-Controlled + Cache 24 Jam).

HANYA dipanggil ketika flag `online_docs_enabled=True` (tombol Web Search aktif).
Jika `False`, 0 request jaringan dilakukan (100% offline murni).

Pipeline mirip Antigravity / Perplexity (100% Python stdlib, lintas OS, tanpa API key):
1. Multi-source Search:
   - Wikipedia API (`id.wikipedia.org` & `en.wikipedia.org`) untuk pengetahuan umum,
     konsep teknologi, sejarah, sains, & definisi dalam Bahasa Indonesia / Inggris.
   - DuckDuckGo HTML Search (`html.duckduckgo.com/html/`) untuk pencarian web terbuka
     (dokumentasi terbaru, rilis Flutter/Dart/Kotlin, artikel, tutorial, berita teknis).
   - `pub.dev` REST API untuk package Dart/Flutter.
   - StackOverflow API v2.3 (khusus pertanyaan pemrograman/error dengan filter relevansi).
2. Live Webpage Scraper (`_ReadableHTMLParser`):
   - Membaca konten utama dari 1-2 tautan web teratas secara aman (timeout ketat, batas ukuran,
     menghapus `<script>/<style>/<nav>/<footer>`, melewati halaman CAPTCHA/403 tanpa bypass).
3. Grounded Citations + Cache Lokal:
   - Menghasilkan struktur `web_references` untuk kartu referensi interaktif di UI VS Code,
     ringkasan markdown untuk Opsi 1 (Classic), dan konteks RAG `[1]`, `[2]` untuk Opsi 2 (Ollama).
   - Semua hasil di-cache lokal 24 jam di `backend/data/brain/web_cache/`.
"""

from __future__ import annotations

import gzip
import hashlib
import html
import json
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse
from urllib.request import Request, urlopen

from accuracy.query_expansion import expand_search_query_for_web


OFFICIAL_DOC_LINKS: dict[str, list[dict[str, str]]] = {
    "dart": [
        {"title": "Flutter API Reference (Stable)", "url": "https://api.flutter.dev/"},
        {"title": "Flutter Docs & Breaking Changes", "url": "https://docs.flutter.dev/release/breaking-changes"},
        {"title": "Dart Language Tour", "url": "https://dart.dev/language"},
    ],
    "kotlin": [
        {"title": "Kotlin Multiplatform Docs (KMP)", "url": "https://www.jetbrains.com/help/kotlin-multiplatform-dev/get-started.html"},
        {"title": "Kotlin Multiplatform Wizard (JetBrains)", "url": "https://kmp.jetbrains.com/"},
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

_TECH_QUERY_RE = re.compile(
    r"\b(flutter|dart|kotlin|kmp|kmm|cmp|multiplatform|android|ios|swift|swiftui|python|django|flask|fastapi|"
    r"javascript|typescript|react|next|nextjs|nestjs|node|go|golang|rust|cargo|java|spring|php|laravel|html|"
    r"css|tailwind|sql|postgres|mysql|docker|kubernetes|k8s|graphql|grpc|wasm|git|linux|ubuntu|api|sdk|"
    r"widget|state|async|await|error|exception|bug|compile|gradle|pubspec|methodchannel|compose|coroutine|"
    r"renderflex|null|class|function|fungsi|kode|coding|program)\b",
    re.IGNORECASE,
)

_CAPTCHA_SIGNALS = (
    "verify you are human",
    "are you a robot",
    "captcha",
    "cf-browser-verification",
    "just a moment...",
    "access denied",
    "enable javascript and cookies to continue",
)


class _ReadableHTMLParser(HTMLParser):
    """Ekstraktor teks utama halaman web ringan berbasis stdlib `html.parser`."""

    _SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header", "aside", "iframe", "form", "button"}
    _BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "li", "article", "section", "pre", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.in_title = False
        self.in_block = False
        self.title_parts: list[str] = []
        self.meta_descriptions: list[str] = []
        self.blocks: list[str] = []
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "meta":
            attr_map = {str(k).lower(): (v or "").strip() for k, v in attrs}
            meta_name = (attr_map.get("name") or attr_map.get("property") or "").lower()
            meta_content = attr_map.get("content") or ""
            if meta_content and meta_name in ("description", "og:description", "twitter:description"):
                cleaned_meta = re.sub(r"\s+", " ", meta_content).strip()
                if len(cleaned_meta) >= 20 and cleaned_meta not in self.meta_descriptions:
                    self.meta_descriptions.append(cleaned_meta)
            return
        if t in self._SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return
        if t == "title":
            self.in_title = True
        elif t in self._BLOCK_TAGS:
            self._flush_buf()
            self.in_block = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth > 0:
            return
        if t == "title":
            self.in_title = False
        elif t in self._BLOCK_TAGS:
            self._flush_buf()
            self.in_block = False

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        text = re.sub(r"\s+", " ", data)
        if not text.strip():
            return
        if self.in_title:
            self.title_parts.append(text.strip())
        elif self.in_block:
            self._buf.append(text)

    def _flush_buf(self) -> None:
        if not self._buf:
            return
        joined = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        self._buf.clear()
        if len(joined) >= 28:
            self.blocks.append(joined)

    def extract(self, max_chars: int = 900) -> tuple[str, str]:
        self._flush_buf()
        title = re.sub(r"\s+", " ", " ".join(self.title_parts)).strip()
        selected: list[str] = []
        total = 0
        for blk in self.blocks:
            low = blk.lower()
            if any(noise in low for noise in ("cookie", "privacy policy", "subscribe to our newsletter", "sign up for free")):
                continue
            selected.append(blk)
            total += len(blk)
            if total >= max_chars or len(selected) >= 6:
                break
        if not selected and self.meta_descriptions:
            return title[:180], "\n".join(self.meta_descriptions[:2])[:max_chars]
        return title[:180], "\n".join(selected)[:max_chars]


def extract_readable_html(raw_html: str, max_chars: int = 900) -> dict[str, Any]:
    """Mengekstrak judul dan isi bacaan utama dari HTML mentah secara aman (tolak halaman CAPTCHA)."""
    if not raw_html or not raw_html.strip():
        return {"ok": False, "blocked": False, "title": "", "excerpt": ""}

    low_head = raw_html[:5000].lower()
    if any(sig in low_head for sig in _CAPTCHA_SIGNALS):
        return {"ok": False, "blocked": True, "title": "", "excerpt": ""}

    parser = _ReadableHTMLParser()
    try:
        parser.feed(raw_html)
        parser.close()
    except Exception:
        pass

    title, excerpt = parser.extract(max_chars=max_chars)
    return {
        "ok": bool(excerpt),
        "blocked": False,
        "title": title,
        "excerpt": excerpt,
    }


class OnlineDocsFetcher:
    """Mesin Web Search + Live Page Scraper dengan cache disk lokal (TTL 24 jam)."""

    def __init__(
        self,
        cache_dir: str | Path,
        ttl_seconds: int = 86400,
        timeout: int = 6,
        max_cache_files: int = 300,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.ttl_seconds = ttl_seconds
        self.timeout = timeout
        self.max_cache_files = max(20, int(max_cache_files))
        self._write_count = 0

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
            # Hapus otomatis file cache yang sudah kedaluwarsa saat terbaca
            path.unlink(missing_ok=True)
        except Exception:
            try:
                path.unlink(missing_ok=True)
            except OSError:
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
            self._write_count += 1
            if self._write_count % 25 == 0:
                self.prune_expired_cache()
        except OSError:
            pass

    def prune_expired_cache(self, max_files: int | None = None) -> int:
        """Menghapus file web_cache kedaluwarsa (> TTL) & membatasi jumlah file maksimum."""
        if not self.cache_dir.exists():
            return 0
        now = time.time()
        limit = max(20, int(max_files if max_files is not None else self.max_cache_files))
        removed = 0
        survivors: list[tuple[float, Path]] = []
        for path in self.cache_dir.glob("*.json"):
            try:
                st = path.stat()
                if now - st.st_mtime > self.ttl_seconds:
                    path.unlink(missing_ok=True)
                    removed += 1
                else:
                    survivors.append((st.st_mtime, path))
            except OSError:
                continue
        if len(survivors) > limit:
            survivors.sort(key=lambda item: item[0])
            for _mtime, old_path in survivors[: len(survivors) - limit]:
                try:
                    old_path.unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    pass
        return removed

    def _fetch_bytes(self, url: str, accept: str = "*/*", max_bytes: int = 260_000, timeout: int | None = None) -> bytes | None:
        req = Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; UniversalLocalAssistant/1.0; +https://github.com/dwdprojects/universal-local-assistant)",
                "Accept": accept,
                "Accept-Language": "id,en;q=0.9",
                "Accept-Encoding": "gzip",
            },
        )
        try:
            with urlopen(req, timeout=timeout or self.timeout) as resp:
                if getattr(resp, "status", 200) >= 400:
                    return None
                raw = resp.read(max_bytes)
                if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                return raw
        except Exception:
            return None

    def _fetch_json(self, url: str) -> dict[str, Any] | None:
        raw = self._fetch_bytes(url, accept="application/json")
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8", errors="ignore"))
        except Exception:
            return None

    @staticmethod
    def _domain_of(url: str) -> str:
        try:
            host = urlparse(url).netloc.lower()
            return host[4:] if host.startswith("www.") else host
        except Exception:
            return "web"

    @staticmethod
    def _clean_html_text(raw_html: str, max_len: int = 380) -> str:
        no_tags = re.sub(r"<[^>]+>", " ", raw_html or "")
        unescaped = html.unescape(no_tags)
        return re.sub(r"\s+", " ", unescaped).strip()[:max_len]

    def scrape_page(self, url: str, max_chars: int = 800) -> dict[str, Any]:
        """Mengambil & mengekstrak isi bacaan utama dari satu URL publik (dengan cache lokal)."""
        if not url.startswith(("http://", "https://")):
            return {"ok": False, "title": "", "excerpt": ""}

        ckey = f"page:{url}"
        cached = self._read_cache(ckey)
        if cached is not None:
            return cached

        raw = self._fetch_bytes(url, accept="text/html,application/xhtml+xml", max_bytes=260_000, timeout=5)
        if not raw:
            return {"ok": False, "title": "", "excerpt": ""}

        html_text = raw.decode("utf-8", errors="ignore")
        parsed = extract_readable_html(html_text, max_chars=max_chars)
        if parsed.get("ok"):
            self._write_cache(ckey, parsed)
        return parsed

    _WIKI_STOPWORDS = frozenset(
        {
            "apa", "yang", "telah", "sudah", "belum", "hari", "ini", "itu", "tadi", "kemarin",
            "besok", "kamu", "saya", "aku", "anda", "kita", "mereka", "bisa", "dapat", "mau",
            "di", "ke", "dari", "untuk", "dengan", "pada", "dalam", "dan", "atau", "adalah",
            "ialah", "yaitu", "bagaimana", "kenapa", "mengapa", "kapan", "dimana", "siapa",
            "tolong", "coba", "dong", "saja", "aja", "lagi", "baru", "sekarang", "tentang",
            "soal", "maksudnya", "gimana", "the", "what", "how", "is", "are", "was", "were",
            "today", "yesterday", "have", "has", "did", "you", "your", "this", "that",
        }
    )

    def _is_wiki_hit_relevant(self, query: str, title: str, snippet: str) -> bool:
        """Mencegah Wikipedia mengembalikan artikel melenceng (mis. 'Nama hari' untuk 'apa yang dipelajari hari ini')."""
        q_tokens = [
            t for t in re.findall(r"[a-zA-Z0-9_+#.-]{3,}", (query or "").lower())
            if t not in self._WIKI_STOPWORDS
        ]
        if not q_tokens:
            return False
        haystack = f"{title} {snippet}".lower()
        return any(tok in haystack for tok in q_tokens)

    def _search_wikipedia(self, query: str) -> list[dict[str, Any]]:
        """Mencari & mengambil ringkasan artikel terverifikasi dari Wikipedia ID & EN."""
        # Bersihkan kata tanya umum Bahasa Indonesia agar pencarian Wikipedia lebih presisi
        cleaned = re.sub(
            r"\b(apa\s+itu|siapa\s+itu|jelaskan|jelasin|pengertian|definisi|tolong|coba|bagaimana\s+cara|apakah|itu\s+apa|maksudnya)\b",
            " ",
            query,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"[?!.,]+", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        # Jika tidak ada kata topik bermakna (hanya kata tanya/waktu umum), jangan cari Wikipedia!
        content_tokens = [
            t for t in re.findall(r"[a-zA-Z0-9_+#.-]{3,}", cleaned.lower())
            if t not in self._WIKI_STOPWORDS
        ]
        if not content_tokens:
            return []
        if len(cleaned) < 2:
            cleaned = query.strip()

        results: list[dict[str, Any]] = []
        for lang_code, label in (("id", "Wikipedia ID"), ("en", "Wikipedia EN")):
            search_url = (
                f"https://{lang_code}.wikipedia.org/w/api.php"
                f"?action=query&list=search&srsearch={quote_plus(cleaned[:100])}&srlimit=2&utf8=&format=json"
            )
            data = self._fetch_json(search_url)
            hits = ((data or {}).get("query") or {}).get("search") or []
            if not hits:
                continue

            top = hits[0]
            title = str(top.get("title", "")).strip()
            if not title:
                continue

            # Ambil ringkasan bersih via REST Summary API Wikipedia
            summary_url = f"https://{lang_code}.wikipedia.org/api/rest_v1/page/summary/{quote_plus(title.replace(' ', '_'))}"
            sum_data = self._fetch_json(summary_url)
            extract = str((sum_data or {}).get("extract") or "").strip()
            page_url = (
                ((sum_data or {}).get("content_urls") or {}).get("desktop", {}).get("page")
                or f"https://{lang_code}.wikipedia.org/wiki/{quote_plus(title.replace(' ', '_'))}"
            )
            snippet = extract[:340] if extract else self._clean_html_text(str(top.get("snippet", "")), 280)
            if snippet and self._is_wiki_hit_relevant(query, title, snippet):
                results.append(
                    {
                        "source": label,
                        "domain": f"{lang_code}.wikipedia.org",
                        "title": title,
                        "url": page_url,
                        "snippet": snippet,
                        "scraped_excerpt": extract[:850] if extract else snippet,
                        "scraped": bool(extract),
                    }
                )
            if results:
                break
        return results

    def _search_duckduckgo(self, query: str, max_results: int = 3) -> list[dict[str, Any]]:
        """Mencari web terbuka lewat DuckDuckGo HTML lalu men-scrape isi 1-2 halaman teratas."""
        url = f"https://html.duckduckgo.com/html/?q={quote_plus(query[:160])}"
        raw = self._fetch_bytes(url, accept="text/html", max_bytes=280_000, timeout=6)
        if not raw:
            return []

        html_doc = raw.decode("utf-8", errors="ignore")
        low = html_doc[:4000].lower()
        if any(sig in low for sig in _CAPTCHA_SIGNALS):
            return []

        # Ekstrak link hasil utama + snippet dari DuckDuckGo HTML
        link_matches = re.findall(
            r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
            html_doc,
            re.IGNORECASE | re.DOTALL,
        )
        snippet_matches = re.findall(
            r'<a[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>|<div[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</div>',
            html_doc,
            re.IGNORECASE | re.DOTALL,
        )

        items: list[dict[str, Any]] = []
        scraped_count = 0

        for idx, (href, raw_title) in enumerate(link_matches[: max_results + 2]):
            real_url = html.unescape(href)
            if "uddg=" in real_url:
                parsed_qs = parse_qs(urlparse(real_url).query)
                if parsed_qs.get("uddg"):
                    real_url = unquote(parsed_qs["uddg"][0])
            if not real_url.startswith(("http://", "https://")):
                continue
            if "duckduckgo.com/y.js" in real_url:
                continue

            title = self._clean_html_text(raw_title, 160)
            raw_snip = ""
            if idx < len(snippet_matches):
                raw_snip = snippet_matches[idx][0] or snippet_matches[idx][1]
            snippet = self._clean_html_text(raw_snip, 300)
            domain = self._domain_of(real_url)

            scraped_excerpt = ""
            scraped_ok = False
            # Scrape konten nyata dari maks 2 halaman teratas (skip domain yang sudah diambil Wikipedia)
            if scraped_count < 2 and "wikipedia.org" not in domain:
                page_data = self.scrape_page(real_url, max_chars=750)
                if page_data.get("ok") and page_data.get("excerpt"):
                    scraped_excerpt = page_data["excerpt"]
                    scraped_ok = True
                    scraped_count += 1
                    if not snippet:
                        snippet = scraped_excerpt[:260]

            items.append(
                {
                    "source": f"Web ({domain})",
                    "domain": domain,
                    "title": title or domain,
                    "url": real_url,
                    "snippet": snippet or f"Referensi web dari {domain}",
                    "scraped_excerpt": scraped_excerpt or snippet,
                    "scraped": scraped_ok,
                }
            )
            if len(items) >= max_results:
                break

        return items

    def _search_pub_dev(self, query: str) -> list[dict[str, Any]]:
        """Mencari package & dokumentasi resmi Dart/Flutter di pub.dev."""
        data = self._fetch_json(f"https://pub.dev/api/search?q={quote_plus(query)}")
        if not data:
            return []
        items: list[dict[str, Any]] = []
        for pkg in (data.get("packages") or [])[:2]:
            name = pkg.get("package", "")
            if not name:
                continue
            detail = self._fetch_json(f"https://pub.dev/api/packages/{quote_plus(name)}")
            latest = (detail or {}).get("latest") or {}
            pubspec = latest.get("pubspec") or {}
            version = latest.get("version", "")
            desc = pubspec.get("description", "")
            sdk_req = (pubspec.get("environment") or {}).get("sdk", "")
            snippet = f"Versi terbaru: `{version}`" + (f" (Dart SDK `{sdk_req}`)" if sdk_req else "") + (f" | {desc}" if desc else "")
            items.append(
                {
                    "source": "pub.dev",
                    "domain": "pub.dev",
                    "title": f"Package {name} ({version})" if version else f"Package {name}",
                    "url": f"https://pub.dev/packages/{name}",
                    "snippet": snippet[:320],
                    "scraped_excerpt": snippet[:500],
                    "scraped": True,
                }
            )
        return items

    def _search_stackoverflow(self, query: str, language: str) -> list[dict[str, Any]]:
        """Mencari solusi terverifikasi di StackOverflow API v2.3 (khusus query teknis/coding)."""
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

        q_words = {w for w in re.findall(r"[a-zA-Z0-9_]{3,}", query.lower())}
        results: list[dict[str, Any]] = []
        for q in (data.get("items") or [])[:3]:
            title = html.unescape(str(q.get("title", "")))
            link = str(q.get("link", ""))
            score = int(q.get("score", 0))
            ans_cnt = int(q.get("answer_count", 0))
            # Filter hasil tidak relevan (mis. skor <= 1 dan tidak ada kecocokan kata judul)
            t_words = set(re.findall(r"[a-zA-Z0-9_]{3,}", title.lower()))
            overlap = len(q_words & t_words)
            if overlap == 0 and score < 5:
                continue
            results.append(
                {
                    "source": "StackOverflow",
                    "domain": "stackoverflow.com",
                    "title": title,
                    "url": link,
                    "snippet": f"Skor: {score} | {ans_cnt} jawaban (Accepted Answer)",
                    "scraped_excerpt": f"Diskusi StackOverflow ({score} votes): {title}",
                    "scraped": False,
                }
            )
        return results

    def search(
        self,
        query: str,
        language: str = "general",
        sdk_version: str | None = None,
    ) -> dict[str, Any]:
        """Menjalankan pencarian web multi-sumber + live scraping dengan cache lokal 24 jam."""
        clean_q = re.sub(r"\s+", " ", (query or "").strip())
        if not clean_q:
            return {"ok": False, "cached": False, "results": [], "official_links": [], "error": "Query kosong."}

        norm_lang = (language or "general").lower().strip()
        is_tech = bool(_TECH_QUERY_RE.search(clean_q))
        cache_key = f"v2:{norm_lang}:{'tech' if is_tech else 'gen'}:{clean_q.lower()[:120]}"
        cached_data = self._read_cache(cache_key)
        if cached_data is not None:
            return {**cached_data, "cached": True}

        results: list[dict[str, Any]] = []
        seen_urls: set[str] = set()

        def _append_unique(items: list[dict[str, Any]]) -> None:
            for it in items:
                u = it.get("url", "")
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    results.append(it)

        # 1. Jika query Dart/Flutter teknis -> cek pub.dev dulu
        if norm_lang == "dart" and is_tech:
            pub_q = re.sub(r"\b(cara|buat|bagaimana|di|flutter|dart|error|kenapa)\b", " ", clean_q, flags=re.IGNORECASE).strip()
            if pub_q and len(pub_q) >= 3:
                _append_unique(self._search_pub_dev(pub_q[:60]))

        # 2. Pencarian Web Terbuka + Live Page Scraper (DuckDuckGo HTML)
        expanded_web_q = expand_search_query_for_web(clean_q)
        ddg_q = (
            f"{norm_lang} {expanded_web_q}"
            if (is_tech and norm_lang not in ("general", "unknown", "plaintext") and norm_lang not in expanded_web_q.lower())
            else expanded_web_q
        )
        _append_unique(self._search_duckduckgo(ddg_q, max_results=3))

        # 3. Wikipedia ID/EN (sangat cepat & akurat untuk pertanyaan pengetahuan umum / konsep / definisi!)
        _append_unique(self._search_wikipedia(expanded_web_q))

        # 4. StackOverflow API HANYA untuk pertanyaan pemrograman/teknis yang relevan
        if is_tech:
            _append_unique(self._search_stackoverflow(expanded_web_q, norm_lang))

        official_links: list[dict[str, str]] = []
        if is_tech:
            official_links = list(OFFICIAL_DOC_LINKS.get(norm_lang, []))
            if norm_lang == "dart":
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
            "is_tech_query": is_tech,
            "results": results[:5],
            "official_links": official_links[:3],
            "network_reached": len(results) > 0,
        }

        if results:
            self._write_cache(cache_key, payload)
        return payload

    @staticmethod
    def format_rag_context(search_res: dict[str, Any], max_chars: int = 1600) -> str:
        """Menyusun hasil scraping web bernomor [1], [2], [3] untuk konteks penalaran Ollama."""
        results = search_res.get("results") or []
        if not results:
            return ""
        parts = ["REFERENSI WEB LIVE (hasil pencarian & scraping — sintesiskan jawaban akurat dan cantumkan sitasi [1], [2] bila relevan):"]
        total = 0
        for idx, item in enumerate(results[:4], start=1):
            excerpt = str(item.get("scraped_excerpt") or item.get("snippet") or "").strip()
            block = f"[{idx}] {item.get('title', '')} ({item.get('domain') or item.get('source', 'Web')}):\n{excerpt[:450]}"
            parts.append(block)
            total += len(block)
            if total >= max_chars:
                break
        return "\n\n".join(parts)

    @staticmethod
    def format_results_markdown(search_res: dict[str, Any]) -> str:
        """Memformat ringkasan hasil scraping web yang rapi untuk Opsi 1 (Classic Local)."""
        results = search_res.get("results") or []
        links = search_res.get("official_links") or []
        if not results and not links:
            return ""

        cache_tag = " (cache lokal)" if search_res.get("cached") else " (live web)"
        lines: list[str] = []

        # Tampilkan ringkasan isi nyata dari halaman teratas yang berhasil di-scrape
        top_scraped = [r for r in results if r.get("scraped_excerpt")][:2]
        if top_scraped:
            lines.append(f"**Ringkasan Referensi Web{cache_tag}:**")
            for idx, item in enumerate(top_scraped, start=1):
                excerpt = str(item.get("scraped_excerpt") or item.get("snippet") or "").strip()
                excerpt = re.sub(r"\s+", " ", excerpt)[:360]
                lines.append(
                    f"{idx}. **[{item['title']}]({item['url']})** (*{item['source']}*): {excerpt}"
                )
        elif results:
            lines.append(f"**Hasil Pencarian Web{cache_tag}:**")
            for idx, item in enumerate(results[:4], start=1):
                lines.append(
                    f"{idx}. **[{item['title']}]({item['url']})** (*{item['source']}*): {item.get('snippet', '')}"
                )

        if not results and links:
            lines.append("**Referensi Dokumentasi Resmi:**")
            for ref in links[:2]:
                lines.append(f"- [{ref['title']}]({ref['url']})")

        return "\n".join(lines)
