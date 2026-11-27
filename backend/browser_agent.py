"""Browser Agent Lokal + Perekam Sesi (`browser_recordings/`) & Laporan HTML (`html_artifacts/`).

Menjalankan browser Chromium/Google Chrome/Brave/Edge yang sudah terpasang di OS lokal
menggunakan Playwright secara terisolasi untuk:
1. Membuka URL target (web publik maupun `http://localhost:...`).
2. Merekam video sesi (`.webm`) + screenshot tiap langkah (`.png`) ke `data/browser_recordings/`.
3. Login opsional bila user menyertakan username & password secara eksplisit:
   - Kredensial HANYA hidup di RAM selama eksekusi dan selalu di-redact dari log/memori Brain.
   - Jika mendeteksi CAPTCHA / anti-bot / 2FA / OTP, agen BERHENTI OTOMATIS (tidak pernah mem-bypass)
     dan meminta pengguna menyelesaikannya secara manual.
4. Mengumpulkan bukti teknis nyata: Console Errors, Uncaught Exceptions, Failed Network (4xx/5xx),
   broken images, DOM/accessibility check, viewport overflow, serta waktu muat halaman.
5. Menghasilkan laporan HTML interaktif di `data/html_artifacts/` + konteks RAG bersih untuk LLM lokal.
"""

from __future__ import annotations

import base64
import html
import os
import platform
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from web_tech_detector import collect_browser_tech_signals, detect_tech_stack


# Pola deteksi CAPTCHA / anti-bot / 2FA — agen WAJIB berhenti & serahkan ke user
_CAPTCHA_TEXT_RE = re.compile(
    r"(verify\s+you\s+are\s+human|i['’]?m\s+not\s+a\s+robot|recaptcha|hcaptcha|"
    r"cloudflare\s+turnstile|attention\s+required!\s*\|\s*cloudflare|just\s+a\s+moment\.\.\.|"
    r"please\s+complete\s+the\s+security\s+check|two-factor\s+authentication|"
    r"enter\s+(?:the\s+)?(?:6-digit|otp|verification)\s+code|kode\s+otp|kode\s+verifikasi)",
    re.IGNORECASE,
)

_BROWSER_INTENT_RE = re.compile(
    r"\b(analisis\s+web|analisa\s+web|audit\s+web|cek\s+web|periksa\s+web|test\s+web|"
    r"tes\s+web|uji\s+web|buka\s+(?:web|browser|link|url|situs|halaman)|"
    r"browser\s+(?:agent|check|audit|test|recording)|rekam\s+browser|"
    r"coba\s+(?:buka|cek|analisis|login|masuk|akses)\s+(?:web|link|url|http|localhost)|"
    r"inspect\s+(?:url|web|page|site)|screenshot\s+(?:web|url|halaman))\b",
    re.IGNORECASE,
)

_URL_RE = re.compile(
    r"(https?://[^\s<>\"'\)\]]+|(?:localhost|127\.0\.0\.1):\d{2,5}(?:/[^\s<>\"'\)\]]*)?)",
    re.IGNORECASE,
)

_USER_CRED_RE = re.compile(
    r"\b(?:username|user(?:name)?|email|akun|login)\s*(?:=|:|adalah|nya)?\s*[\"']?([^\s,\"'<>]{2,120})[\"']?",
    re.IGNORECASE,
)

_PASS_CRED_RE = re.compile(
    r"\b(?:password|passwd|pass|sandi|pwd)\s*(?:=|:|adalah|nya)?\s*[\"']?([^\s,\"'<>]{1,120})[\"']?",
    re.IGNORECASE,
)

_RECORDINGS_QUERY_RE = re.compile(
    r"\b(?:lihat|tampilkan|buka|daftar|list|riwayat|cek)\s+"
    r"(?:semua\s+)?(?:hasil\s+)?(?:video\s+)?(?:rekaman|recording|recordings)(?:\s+browser)?\b",
    re.IGNORECASE,
)


def detect_recordings_query(message: str) -> bool:
    """Mendeteksi perintah alami untuk melihat daftar rekaman Browser Agent tanpa harus buka menu."""
    raw = (message or "").strip()
    if not raw or _URL_RE.search(raw):
        return False
    return bool(_RECORDINGS_QUERY_RE.search(raw))


def redact_credentials(text: str) -> str:
    """Menyensor password/sandi dari teks sebelum disimpan ke Brain, log, atau riwayat chat."""
    if not text:
        return ""
    return re.sub(
        r"(\b(?:password|passwd|pass|sandi|pwd)\s*(?:=|:|adalah|nya)?\s*[\"']?)([^\s,\"'<>]{1,120})([\"']?)",
        r"\1[REDACTED]\3",
        text,
        flags=re.IGNORECASE,
    )


def extract_browser_task(message: str) -> dict[str, Any] | None:
    """Mendeteksi permintaan analisis/audit web oleh Browser Agent dan mengekstrak URL & opsi."""
    raw = (message or "").strip()
    if not raw:
        return None

    m_url = _URL_RE.search(raw)
    if not m_url:
        return None

    # Jangan bajak perintah belajar dokumentasi URL ("pelajari link https://...", "simpan url ... ke kb")
    if re.search(
        r"\b(pelajari|belajar\s+dari|ajari\s+dari|simpan\s+(?:link|url|dokumentasi)|simpan\s+ke\s+kb|learn\s+(?:from|url|link))\b",
        raw,
        re.IGNORECASE,
    ) and not _BROWSER_INTENT_RE.search(raw) and not _PASS_CRED_RE.search(raw):
        return None

    url = m_url.group(1).rstrip(".,;!?")
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = f"http://{url}"

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None

    has_browser_intent = bool(_BROWSER_INTENT_RE.search(raw))
    has_creds = bool(_PASS_CRED_RE.search(raw))
    has_action_verb = bool(
        re.search(
            r"\b(analisis|analisa|audit|cek|periksa|buka|uji|tes|test|login|masuk|"
            r"screenshot|rekam|inspect|review|lihat\s+tampilan|performa|console|error)\b",
            raw,
            re.IGNORECASE,
        )
    )
    if not (has_browser_intent or has_creds or has_action_verb):
        return None

    # Ekstrak username & password opsional (hanya bila user menyertakan secara eksplisit)
    username = ""
    password = ""
    # Hilangkan URL terlebih dahulu agar token di URL tidak terbaca sebagai kredensial
    without_url = raw.replace(m_url.group(1), " ")
    m_pass = _PASS_CRED_RE.search(without_url)
    if m_pass:
        password = m_pass.group(1).strip()
        m_user = _USER_CRED_RE.search(without_url)
        if m_user:
            cand_u = m_user.group(1).strip()
            if cand_u.lower() not in ("dan", "sama", "dengan", "serta", "password", "pass"):
                username = cand_u

    wants_headless = bool(re.search(r"\b(headless|background|diam-diam|tanpa\s+jendela)\b", raw, re.IGNORECASE))
    wants_visible = bool(re.search(r"\b(visible|tampilkan\s+browser|lihat\s+browser|buka\s+jendela)\b", raw, re.IGNORECASE))

    return {
        "url": url,
        "username": username,
        "password": password,
        "has_credentials": bool(username and password),
        "wants_headless": wants_headless,
        "wants_visible": wants_visible,
    }


def find_local_browser() -> dict[str, str]:
    """Mendeteksi binary browser berbasis Chromium yang sudah terpasang di OS (Linux/macOS/Windows)."""
    sys_name = platform.system().lower()
    candidates: list[tuple[str, str]] = []

    if sys_name == "linux":
        candidates = [
            ("Google Chrome", "/usr/bin/google-chrome"),
            ("Google Chrome Stable", "/usr/bin/google-chrome-stable"),
            ("Chromium", "/usr/bin/chromium"),
            ("Chromium Browser", "/usr/bin/chromium-browser"),
            ("Chromium Snap", "/snap/bin/chromium"),
            ("Brave Browser", "/usr/bin/brave-browser"),
            ("Microsoft Edge", "/usr/bin/microsoft-edge"),
            ("Vivaldi", "/usr/bin/vivaldi"),
        ]
    elif sys_name == "darwin":
        candidates = [
            ("Google Chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            ("Brave Browser", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
            ("Microsoft Edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            ("Chromium", "/Applications/Chromium.app/Contents/MacOS/Chromium"),
        ]
    elif sys_name == "windows":
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            ("Google Chrome", str(Path(pf) / "Google/Chrome/Application/chrome.exe")),
            ("Google Chrome (x86)", str(Path(pf86) / "Google/Chrome/Application/chrome.exe")),
            ("Microsoft Edge", str(Path(pf86) / "Microsoft/Edge/Application/msedge.exe")),
            ("Microsoft Edge (64)", str(Path(pf) / "Microsoft/Edge/Application/msedge.exe")),
            ("Brave Browser", str(Path(pf) / "BraveSoftware/Brave-Browser/Application/brave.exe")),
        ]
        if local_app:
            candidates.append(
                ("Google Chrome (User)", str(Path(local_app) / "Google/Chrome/Application/chrome.exe"))
            )

    for name, path_str in candidates:
        if Path(path_str).exists():
            return {"found": "true", "name": name, "executable_path": path_str}

    # Fallback PATH lookup
    for bin_name in ("google-chrome", "chromium", "chromium-browser", "brave-browser", "msedge"):
        found = shutil.which(bin_name)
        if found:
            return {"found": "true", "name": bin_name, "executable_path": found}

    return {"found": "", "name": "", "executable_path": ""}


class LocalBrowserAgent:
    """Playwright Browser Agent lokal dengan perekaman video, screenshot, dan audit teknis."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.recordings_dir = self.data_dir / "browser_recordings"
        self.artifacts_dir = self.data_dir / "html_artifacts"
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def is_playwright_installed() -> bool:
        try:
            import playwright.sync_api  # noqa: F401
            return True
        except Exception:
            return False

    def get_capabilities(self) -> dict[str, Any]:
        browser = find_local_browser()
        return {
            "playwright_installed": self.is_playwright_installed(),
            "local_browser_found": bool(browser["executable_path"]),
            "local_browser_name": browser["name"] or "Playwright Default",
            "executable_path": browser["executable_path"],
            "recordings_dir": str(self.recordings_dir),
            "artifacts_dir": str(self.artifacts_dir),
        }

    def list_recordings(self, limit: int = 20) -> list[dict[str, Any]]:
        """Daftar rekaman sesi browser terbaru yang tersimpan secara lokal."""
        items: list[dict[str, Any]] = []
        if not self.recordings_dir.exists():
            return items

        for run_dir in sorted(self.recordings_dir.glob("*/*"), key=lambda p: p.stat().st_mtime, reverse=True):
            if not run_dir.is_dir():
                continue
            videos = sorted(run_dir.glob("*.webm"))
            shots = sorted(run_dir.glob("*.png"))
            total_bytes = sum(f.stat().st_size for f in run_dir.iterdir() if f.is_file())
            items.append(
                {
                    "session_id": run_dir.parent.name,
                    "run_id": run_dir.name,
                    "dir_path": str(run_dir),
                    "video_path": str(videos[0]) if videos else "",
                    "screenshots": [str(s) for s in shots],
                    "size_kb": round(total_bytes / 1024.0, 1),
                    "updated_at": datetime.fromtimestamp(run_dir.stat().st_mtime, tz=timezone.utc).isoformat(),
                }
            )
            if len(items) >= limit:
                break
        return items

    @staticmethod
    def _encode_png_thumbnail(png_path: Path, max_bytes: int = 380_000) -> str:
        """Mengubah screenshot PNG menjadi data URL ringkas untuk preview inline di chat VS Code."""
        try:
            raw = png_path.read_bytes()
            if len(raw) <= max_bytes:
                return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
            # Perkecil bila terlalu besar memakai Pillow agar ringan di Webview
            from io import BytesIO
            from PIL import Image

            with Image.open(png_path) as im:
                im.thumbnail((880, 620))
                buf = BytesIO()
                im.convert("RGB").save(buf, format="JPEG", quality=78, optimize=True)
                return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            return ""

    @staticmethod
    def _detect_captcha_or_2fa(page: Any) -> str:
        """Memeriksa apakah halaman menampilkan CAPTCHA / Cloudflare Turnstile / 2FA (tanpa bypass)."""
        try:
            title = (page.title() or "").strip()
            body_text = page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 2500)")
            if _CAPTCHA_TEXT_RE.search(f"{title}\n{body_text}"):
                return "Terdeteksi tantangan verifikasi manusia (CAPTCHA / Cloudflare / 2FA)."
            has_iframe = page.evaluate(
                """() => {
                    const iframes = Array.from(document.querySelectorAll('iframe'));
                    return iframes.some(f => /recaptcha|hcaptcha|turnstile|captcha/i.test(f.src || f.title || ''));
                }"""
            )
            if has_iframe:
                return "Terdeteksi widget CAPTCHA (reCAPTCHA / hCaptcha / Turnstile)."
        except Exception:
            pass
        return ""

    def _attempt_safe_login(self, page: Any, username: str, password: str) -> dict[str, Any]:
        """Mengisi form login standar secara aman bila kredensial disertakan eksplisit oleh user."""
        result = {"attempted": True, "submitted": False, "note": "", "captcha_blocked": False}

        cap_reason = self._detect_captcha_or_2fa(page)
        if cap_reason:
            result["captcha_blocked"] = True
            result["note"] = cap_reason
            return result

        try:
            pass_loc = page.locator("input[type='password']:visible").first
            if pass_loc.count() == 0:
                # Coba cari link Login / Masuk terlebih dahulu bila berada di landing page
                login_link = page.locator(
                    "a:has-text('Login'), a:has-text('Sign in'), a:has-text('Masuk'), "
                    "button:has-text('Login'), button:has-text('Sign in'), button:has-text('Masuk')"
                ).first
                if login_link.count() > 0:
                    login_link.click(timeout=5000)
                    page.wait_for_load_state("domcontentloaded", timeout=10000)
                    page.wait_for_timeout(600)
                    cap_after = self._detect_captcha_or_2fa(page)
                    if cap_after:
                        result["captcha_blocked"] = True
                        result["note"] = cap_after
                        return result
                    pass_loc = page.locator("input[type='password']:visible").first

            if pass_loc.count() == 0:
                result["note"] = "Form input password tidak ditemukan secara langsung di halaman ini."
                return result

            user_selectors = [
                "input[type='email']:visible",
                "input[name*='email' i]:visible",
                "input[name*='user' i]:visible",
                "input[id*='email' i]:visible",
                "input[id*='user' i]:visible",
                "input[autocomplete='username']:visible",
                "input[type='text']:visible",
            ]
            user_loc = None
            for sel in user_selectors:
                cand = page.locator(sel).first
                if cand.count() > 0:
                    user_loc = cand
                    break

            if user_loc is not None:
                user_loc.fill(username, timeout=4000)
            pass_loc.fill(password, timeout=4000)

            submit_loc = page.locator(
                "button[type='submit']:visible, input[type='submit']:visible, "
                "button:has-text('Login'):visible, button:has-text('Sign in'):visible, "
                "button:has-text('Masuk'):visible"
            ).first
            if submit_loc.count() > 0:
                submit_loc.click(timeout=5000)
            else:
                pass_loc.press("Enter")

            try:
                page.wait_for_load_state("networkidle", timeout=9000)
            except Exception:
                page.wait_for_timeout(1500)
            # Beri jeda singkat untuk SPA (React/Vue/Inertia/Livewire) menyelesaikan render dashboard pasca-login
            page.wait_for_timeout(1200)

            result["submitted"] = True
            cap_post = self._detect_captcha_or_2fa(page)
            if cap_post:
                result["captcha_blocked"] = True
                result["note"] = f"Form login dikirim, namun muncul verifikasi lanjutan: {cap_post}"
            else:
                result["note"] = f"Form login berhasil dikirim (URL setelah login: {page.url})."
        except Exception as exc:
            result["note"] = f"Percobaan pengisian login berhenti aman: {exc}"
        return result

    def _collect_dom_audit(self, page: Any) -> dict[str, Any]:
        """Mengumpulkan metrik DOM, aksesibilitas dasar, broken images, & layout overflow."""
        try:
            return page.evaluate(
                """() => {
                    const imgs = Array.from(document.querySelectorAll('img'));
                    const brokenImgs = imgs.filter(i => i.complete && i.naturalWidth === 0).map(i => i.src).slice(0, 8);
                    const missingAlt = imgs.filter(i => !i.getAttribute('alt')).length;
                    const headings = Array.from(document.querySelectorAll('h1, h2, h3'))
                        .map(h => ({ tag: h.tagName.toLowerCase(), text: (h.innerText || '').trim().slice(0, 90) }))
                        .filter(h => h.text)
                        .slice(0, 12);
                    const forms = document.querySelectorAll('form').length;
                    const inputs = document.querySelectorAll('input, textarea, select').length;
                    const buttons = document.querySelectorAll('button, [role="button"], input[type="submit"]').length;
                    const links = document.querySelectorAll('a[href]').length;
                    const hasViewport = Boolean(document.querySelector('meta[name="viewport"]'));
                    const hasLang = Boolean(document.documentElement && document.documentElement.getAttribute('lang'));
                    const horizOverflowPx = Math.max(0, (document.documentElement.scrollWidth || 0) - window.innerWidth);
                    const navTiming = performance.getEntriesByType('navigation')[0];
                    const ttfbMs = navTiming ? Math.round(navTiming.responseStart - navTiming.requestStart) : null;
                    const domReadyMs = navTiming ? Math.round(navTiming.domContentLoadedEventEnd - navTiming.startTime) : null;
                    const bodyPreview = ((document.body && document.body.innerText) || '')
                        .replace(/\\s+/g, ' ')
                        .trim()
                        .slice(0, 900);
                    return {
                        title: document.title || '',
                        has_viewport_meta: hasViewport,
                        has_html_lang: hasLang,
                        headings,
                        forms_count: forms,
                        inputs_count: inputs,
                        buttons_count: buttons,
                        links_count: links,
                        images_count: imgs.length,
                        broken_images: brokenImgs,
                        images_missing_alt: missingAlt,
                        horizontal_overflow_px: horizOverflowPx,
                        ttfb_ms: ttfbMs,
                        dom_ready_ms: domReadyMs,
                        body_preview: bodyPreview,
                    };
                }"""
            )
        except Exception:
            return {}

    def _write_html_artifact(self, report: dict[str, Any], run_id: str) -> Path:
        """Menulis laporan visual HTML interaktif ke `data/html_artifacts/` mirip Antigravity."""
        artifact_path = self.artifacts_dir / f"browser_audit_{run_id}.html"
        esc = html.escape

        console_rows = "".join(
            f"<tr><td><span class='badge err'>{esc(c.get('type', 'error'))}</span></td>"
            f"<td><code>{esc(str(c.get('text', ''))[:300])}</code></td></tr>"
            for c in (report.get("console_errors") or [])[:25]
        ) or "<tr><td colspan='2' class='ok'>Tidak ada Console Error / Exception JS.</td></tr>"

        net_rows = "".join(
            f"<tr><td><span class='badge err'>{esc(str(n.get('status', 'ERR')))}</span></td>"
            f"<td>{esc(str(n.get('method', 'GET')))}</td>"
            f"<td><code>{esc(str(n.get('url', ''))[:140])}</code></td></tr>"
            for n in (report.get("failed_requests") or [])[:25]
        ) or "<tr><td colspan='3' class='ok'>Tidak ada request jaringan gagal (4xx/5xx).</td></tr>"

        rec_items = "".join(f"<li>{esc(r)}</li>" for r in (report.get("recommendations") or []))
        tech = report.get("tech_stack") or {}
        tech_cats = tech.get("categories") or {}
        tech_rows = "".join(
            f"<tr><td><strong>{esc(cat)}</strong></td><td>"
            + ", ".join(f"<code>{esc(it['name'])}</code> <small>({esc(it['evidence'])})</small>" for it in items)
            + "</td></tr>"
            for cat, items in tech_cats.items()
        ) or "<tr><td colspan='2'>Tidak ada tanda framework spesifik terdeteksi.</td></tr>"

        sec_hdrs = tech.get("security_headers") or {}
        sec_rows = "".join(
            f"<tr><td>{esc(k)}</td><td><span class='badge {'ok-badge' if v else 'err'}'>{'Aktif' if v else 'Belum ada'}</span></td></tr>"
            for k, v in sec_hdrs.items()
        )
        visited_rows = "".join(
            f"<tr><td>{esc(vp.get('label', ''))}</td><td><code>{esc(vp.get('url', ''))}</code></td><td>HTTP {esc(str(vp.get('status', '-')))}</td></tr>"
            for vp in (report.get("visited_pages") or [])
        ) or "<tr><td colspan='3'>Hanya halaman utama/dashboard yang diaudit.</td></tr>"

        shot_img = ""
        if report.get("screenshot_data_url"):
            shot_img = (
                f"<section class='card'><h2>Screenshot Utama</h2>"
                f"<img class='shot' src='{report['screenshot_data_url']}' alt='Screenshot Audit' /></section>"
            )

        video_note = (
            f"<p><strong>Video Rekaman:</strong> <code>{esc(report.get('video_path', ''))}</code></p>"
            if report.get("video_path")
            else ""
        )

        doc = f"""<!DOCTYPE html>
<html lang="id">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Browser Audit — {esc(report.get('url', ''))}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0d1117; color: #e6edf3; margin: 0; padding: 24px; }}
    .wrap {{ max-width: 980px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }}
    .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 10px; padding: 18px; }}
    h1 {{ margin: 0 0 8px; font-size: 20px; }}
    h2 {{ margin: 0 0 10px; font-size: 15px; color: #79c0ff; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px; }}
    .metric {{ background: #0d1117; border: 1px solid #30363d; border-radius: 8px; padding: 10px; }}
    .metric span {{ display: block; font-size: 11px; color: #8b949e; }}
    .metric strong {{ font-size: 16px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
    td, th {{ border-bottom: 1px solid #30363d; padding: 8px; text-align: left; vertical-align: top; }}
    .badge {{ padding: 2px 7px; border-radius: 99px; font-size: 11px; font-weight: 700; }}
    .badge.err {{ background: rgba(248, 81, 73, 0.2); color: #ff7b72; }}
    .badge.ok-badge {{ background: rgba(63, 185, 80, 0.2); color: #3fb950; }}
    .ok {{ color: #3fb950; }}
    .shot {{ width: 100%; border-radius: 8px; border: 1px solid #30363d; }}
    code {{ background: rgba(110, 118, 129, 0.2); padding: 1px 5px; border-radius: 4px; word-break: break-all; }}
  </style>
</head>
<body>
  <div class="wrap">
    <section class="card">
      <h1>Browser Agent Deep Audit Report</h1>
      <p><strong>URL Target:</strong> <code>{esc(report.get('url', ''))}</code><br/>
      <strong>URL Akhir:</strong> <code>{esc(report.get('final_url', ''))}</code> | <strong>Judul:</strong> {esc(report.get('title', '-'))}</p>
      {video_note}
      <div class="grid">
        <div class="metric"><span>HTTP Status</span><strong>{esc(str(report.get('http_status', '-')))}</strong></div>
        <div class="metric"><span>Teknologi Terdeteksi</span><strong>{esc(str(tech.get('total_detected', 0)))}</strong></div>
        <div class="metric"><span>Console Errors</span><strong>{len(report.get('console_errors') or [])}</strong></div>
        <div class="metric"><span>Failed Requests</span><strong>{len(report.get('failed_requests') or [])}</strong></div>
      </div>
    </section>
    {shot_img}
    <section class="card"><h2>Teknologi &amp; Tech Stack Terdeteksi</h2><table>{tech_rows}</table></section>
    <section class="card"><h2>Halaman Internal yang Dieksplorasi</h2><table>{visited_rows}</table></section>
    <section class="card"><h2>Security Headers</h2><table>{sec_rows}</table></section>
    <section class="card"><h2>Rekomendasi Perbaikan</h2><ul>{rec_items}</ul></section>
    <section class="card"><h2>Console Errors &amp; Exceptions</h2><table>{console_rows}</table></section>
    <section class="card"><h2>Failed Network Requests (4xx / 5xx)</h2><table>{net_rows}</table></section>
  </div>
</body>
</html>"""
        artifact_path.write_text(doc, encoding="utf-8")
        return artifact_path

    def run_audit(
        self,
        url: str,
        session_id: str = "default",
        username: str = "",
        password: str = "",
        headless: bool = True,
        timeout_ms: int = 22000,
        deep_explore: bool = True,
        max_subpages: int = 2,
    ) -> dict[str, Any]:
        """Menjalankan Browser Agent nyata via Playwright + deteksi tech stack + eksplorasi multi-halaman."""
        started = time.monotonic()
        safe_sid = re.sub(r"[^a-zA-Z0-9_-]", "_", session_id or "default")[:40]
        run_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
        run_dir = self.recordings_dir / safe_sid / run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        if not self.is_playwright_installed():
            return {
                "ok": False,
                "url": url,
                "error": "Library `playwright` belum terpasang di virtual environment backend.",
                "solution": "Jalankan: `.venv/bin/pip install playwright` di folder `backend/`.",
            }

        browser_info = find_local_browser()
        from playwright.sync_api import sync_playwright

        console_errors: list[dict[str, str]] = []
        failed_requests: list[dict[str, Any]] = []
        network_entries: list[dict[str, Any]] = []
        doc_headers: dict[str, str] = {}
        steps_log: list[dict[str, Any]] = []
        screenshots: list[str] = []
        visited_pages: list[dict[str, Any]] = []
        login_result: dict[str, Any] = {"attempted": False, "submitted": False, "note": "", "captcha_blocked": False}
        http_status: int | None = None
        final_url = url
        dom_audit: dict[str, Any] = {}
        tech_stack: dict[str, Any] = {}
        primary_shot_path: Path | None = None
        captcha_reason = ""
        video_path = ""
        used_headless = headless

        # Jika mode visible diminta tapi tidak ada DISPLAY/WAYLAND (server headless), fallback otomatis
        if not used_headless and platform.system().lower() == "linux" and not (
            os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        ):
            used_headless = True

        try:
            with sync_playwright() as p:
                launch_kwargs: dict[str, Any] = {
                    "headless": used_headless,
                    "args": ["--no-sandbox", "--disable-dev-shm-usage"],
                }
                if browser_info["executable_path"]:
                    launch_kwargs["executable_path"] = browser_info["executable_path"]

                try:
                    browser = p.chromium.launch(**launch_kwargs)
                except Exception:
                    if not used_headless:
                        used_headless = True
                        launch_kwargs["headless"] = True
                        browser = p.chromium.launch(**launch_kwargs)
                    else:
                        raise

                context = browser.new_context(
                    viewport={"width": 1280, "height": 780},
                    record_video_dir=str(run_dir),
                    record_video_size={"width": 960, "height": 585},
                    ignore_https_errors=False,
                )
                page = context.new_page()

                def _on_console(msg: Any) -> None:
                    if msg.type == "error" and len(console_errors) < 40:
                        console_errors.append({"type": "console.error", "text": msg.text[:350]})

                def _on_pageerror(exc: Any) -> None:
                    if len(console_errors) < 40:
                        console_errors.append({"type": "pageerror", "text": str(exc)[:350]})

                def _on_response(resp: Any) -> None:
                    try:
                        rtype = resp.request.resource_type
                        if rtype == "document":
                            hdrs = resp.headers or {}
                            for hk, hv in hdrs.items():
                                doc_headers[str(hk).lower()] = str(hv)
                        if len(network_entries) < 160:
                            network_entries.append(
                                {
                                    "status": resp.status,
                                    "method": resp.request.method,
                                    "url": resp.url[:240],
                                    "resource_type": rtype,
                                }
                            )
                        if resp.status >= 400 and len(failed_requests) < 40:
                            failed_requests.append(
                                {
                                    "status": resp.status,
                                    "method": resp.request.method,
                                    "url": resp.url[:220],
                                    "resource_type": rtype,
                                }
                            )
                    except Exception:
                        pass

                def _on_req_failed(req: Any) -> None:
                    if len(failed_requests) < 40:
                        failed_requests.append(
                            {
                                "status": "FAILED",
                                "method": req.method,
                                "url": req.url[:220],
                                "reason": str(req.failure or "request failed")[:120],
                            }
                        )

                page.on("console", _on_console)
                page.on("pageerror", _on_pageerror)
                page.on("response", _on_response)
                page.on("requestfailed", _on_req_failed)

                # Langkah 1: Navigasi ke URL target
                t_nav = time.monotonic()
                resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                try:
                    page.wait_for_load_state("networkidle", timeout=6000)
                except Exception:
                    page.wait_for_timeout(700)
                nav_ms = int((time.monotonic() - t_nav) * 1000)
                http_status = resp.status if resp else None
                final_url = page.url
                steps_log.append(
                    {
                        "step": 1,
                        "action": "navigate",
                        "title": f"Membuka {url}",
                        "status": "done",
                        "duration_ms": nav_ms,
                        "detail": f"HTTP {http_status or '-'} → {final_url}",
                    }
                )

                shot1 = run_dir / "01_loaded.png"
                page.screenshot(path=str(shot1), full_page=False)
                screenshots.append(str(shot1))
                primary_shot_path = shot1

                # Cek CAPTCHA/2FA sebelum interaksi apa pun
                captcha_reason = self._detect_captcha_or_2fa(page)

                # Langkah 2: Login opsional bila user menyertakan kredensial eksplisit & tidak ada CAPTCHA
                if username and password and not captcha_reason:
                    t_login = time.monotonic()
                    login_result = self._attempt_safe_login(page, username, password)
                    login_ms = int((time.monotonic() - t_login) * 1000)
                    final_url = page.url
                    if login_result.get("captcha_blocked"):
                        captcha_reason = login_result.get("note", "CAPTCHA terdeteksi")
                    steps_log.append(
                        {
                            "step": 2,
                            "action": "login",
                            "title": "Mengisi form login (kredensial tidak disimpan ke disk)",
                            "status": "warning" if login_result.get("captcha_blocked") else "done",
                            "duration_ms": login_ms,
                            "detail": login_result.get("note", ""),
                        }
                    )
                    shot2 = run_dir / "02_after_login.png"
                    page.screenshot(path=str(shot2), full_page=False)
                    screenshots.append(str(shot2))
                    primary_shot_path = shot2

                # Langkah 3: Audit DOM, Tech Stack Fingerprinting, Headers, Cookies, & Scroll Check
                t_dom = time.monotonic()
                dom_audit = self._collect_dom_audit(page)
                tech_signals = collect_browser_tech_signals(page)
                # Hanya ambil nama cookie (BUKAN nilainya!) demi keamanan sesi
                safe_cookie_names = [{"name": c.get("name", "")} for c in (context.cookies() or [])]
                tech_stack = detect_tech_stack(
                    response_headers=doc_headers,
                    cookies=safe_cookie_names,
                    signals=tech_signals,
                    network_entries=network_entries,
                    final_url=final_url,
                )
                if not captcha_reason:
                    try:
                        page.evaluate("() => window.scrollTo(0, Math.min(document.body.scrollHeight, 900))")
                        page.wait_for_timeout(450)
                        shot3 = run_dir / "03_scrolled.png"
                        page.screenshot(path=str(shot3), full_page=False)
                        screenshots.append(str(shot3))
                    except Exception:
                        pass
                detected_names = [
                    it["name"]
                    for items in (tech_stack.get("categories") or {}).values()
                    for it in items
                ]
                steps_log.append(
                    {
                        "step": len(steps_log) + 1,
                        "action": "audit_tech_stack",
                        "title": "Inspeksi Tech Stack, Headers, DOM, & Console",
                        "status": "done",
                        "duration_ms": int((time.monotonic() - t_dom) * 1000),
                        "detail": (
                            f"{tech_stack.get('total_detected', 0)} teknologi ("
                            + (", ".join(detected_names[:4]) or "HTML standar")
                            + f") · {len(console_errors)} console err · {len(failed_requests)} failed req"
                        ),
                    }
                )

                # Langkah 4: Eksplorasi aman 1-2 halaman menu internal (read-only) agar analisa mendalam & video informatif
                explore_links = (tech_stack.get("safe_explore_links") or [])[: max(0, max_subpages)]
                if deep_explore and not captcha_reason and explore_links:
                    t_exp = time.monotonic()
                    for idx_sub, link_item in enumerate(explore_links, start=1):
                        sub_url = link_item["href"]
                        sub_label = link_item["label"]
                        try:
                            sub_resp = page.goto(sub_url, wait_until="domcontentloaded", timeout=10000)
                            try:
                                page.wait_for_load_state("networkidle", timeout=3500)
                            except Exception:
                                pass
                            page.wait_for_timeout(650)
                            sub_status = sub_resp.status if sub_resp else None
                            sub_shot = run_dir / f"0{3 + idx_sub}_subpage_{idx_sub}.png"
                            page.screenshot(path=str(sub_shot), full_page=False)
                            screenshots.append(str(sub_shot))
                            # Gabungkan sinyal library tambahan yang mungkin hanya dimuat di sub-halaman (mis. DataTables/Leaflet)
                            sub_sig = collect_browser_tech_signals(page)
                            sub_tech = detect_tech_stack(
                                response_headers=doc_headers,
                                cookies=safe_cookie_names,
                                signals=sub_sig,
                                network_entries=network_entries,
                                final_url=page.url,
                            )
                            for cat_k, cat_items in (sub_tech.get("categories") or {}).items():
                                dst_bucket = tech_stack.setdefault("categories", {}).setdefault(cat_k, [])
                                for ci in cat_items:
                                    if not any(x["name"] == ci["name"] for x in dst_bucket):
                                        dst_bucket.append(ci)
                            tech_stack["total_detected"] = sum(
                                len(v) for v in (tech_stack.get("categories") or {}).values()
                            )
                            for ep in sub_tech.get("api_endpoints") or []:
                                if ep not in tech_stack.setdefault("api_endpoints", []):
                                    tech_stack["api_endpoints"].append(ep)
                            visited_pages.append(
                                {
                                    "label": sub_label,
                                    "url": page.url,
                                    "status": sub_status,
                                    "title": (page.title() or "").strip(),
                                }
                            )
                        except Exception:
                            continue

                    if visited_pages:
                        steps_log.append(
                            {
                                "step": len(steps_log) + 1,
                                "action": "explore_pages",
                                "title": f"Eksplorasi {len(visited_pages)} halaman menu internal (read-only)",
                                "status": "done",
                                "duration_ms": int((time.monotonic() - t_exp) * 1000),
                                "detail": ", ".join(f"{vp['label']} (HTTP {vp['status']})" for vp in visited_pages),
                            }
                        )

                vid = page.video
                context.close()  # Wajib close context agar file .webm tersimpan tuntas!
                browser.close()
                if vid:
                    try:
                        vp = Path(vid.path())
                        if vp.exists():
                            target_vid = run_dir / "recording.webm"
                            if vp != target_vid:
                                vp.replace(target_vid)
                            video_path = str(target_vid)
                    except Exception:
                        pass
        except Exception as exc:
            return {
                "ok": False,
                "url": url,
                "error": f"Browser Agent gagal mengakses `{url}`: {exc}",
                "solution": "Pastikan URL dapat dijangkau (jika localhost, pastikan server dev sedang menyala) dan Chrome lokal dapat dijalankan.",
            }

        # Susun rekomendasi konkret berdasarkan temuan nyata
        recommendations: list[str] = []
        if captcha_reason:
            recommendations.append(
                f"Halaman memunculkan verifikasi keamanan ({captcha_reason}). Agen berhenti otomatis — selesaikan verifikasi manual di browser."
            )
        if http_status and http_status >= 400:
            recommendations.append(f"Server mengembalikan HTTP `{http_status}` — periksa routing/endpoint backend atau status autentikasi.")
        if console_errors:
            recommendations.append(
                f"Perbaiki **{len(console_errors)} JavaScript Console Error** (error pertama: `{console_errors[0]['text'][:140]}`)."
            )
        if failed_requests:
            recommendations.append(
                f"Perbaiki **{len(failed_requests)} request jaringan gagal** (contoh: `{failed_requests[0]['status']} {failed_requests[0]['url'][:110]}`)."
            )
        broken_imgs = dom_audit.get("broken_images") or []
        if broken_imgs:
            recommendations.append(f"Terdapat **{len(broken_imgs)} gambar rusak (`naturalWidth=0`)** — periksa path/URL asset gambar.")
        if not dom_audit.get("has_viewport_meta", True):
            recommendations.append("Tambahkan `<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">` agar halaman responsif di layar mobile.")
        if (dom_audit.get("horizontal_overflow_px") or 0) > 4:
            recommendations.append(
                f"Terdeteksi **horizontal overflow sebesar {dom_audit['horizontal_overflow_px']}px** — periksa elemen lebar tetap (`width`/`min-width`) atau gunakan `max-width: 100%`."
            )
        if (dom_audit.get("images_missing_alt") or 0) > 0:
            recommendations.append(
                f"Tambahkan atribut `alt` pada **{dom_audit['images_missing_alt']} gambar** untuk aksesibilitas (a11y) dan SEO."
            )
        missing_sec = [k for k, present in (tech_stack.get("security_headers") or {}).items() if not present]
        if final_url.startswith("https://") and missing_sec:
            recommendations.append(
                f"Pertimbangkan mengaktifkan Security Header yang belum terpasang: {', '.join(f'`{h}`' for h in missing_sec[:3])}."
            )
        if not recommendations:
            recommendations.append("Tidak ditemukan error console, request 4xx/5xx, gambar rusak, maupun overflow horizontal — halaman dalam kondisi sehat.")

        thumb_source = primary_shot_path or (Path(screenshots[-1]) if screenshots else None)
        thumb_url = self._encode_png_thumbnail(thumb_source) if thumb_source else ""

        report: dict[str, Any] = {
            "ok": True,
            "run_id": run_id,
            "url": url,
            "final_url": final_url,
            "title": dom_audit.get("title") or "",
            "http_status": http_status,
            "load_ms": int((time.monotonic() - started) * 1000),
            "browser_name": browser_info["name"] or "Playwright Chromium",
            "headless": used_headless,
            "captcha_detected": bool(captcha_reason),
            "captcha_reason": captcha_reason,
            "login": login_result,
            "console_errors": console_errors,
            "failed_requests": failed_requests,
            "dom_audit": dom_audit,
            "tech_stack": tech_stack,
            "visited_pages": visited_pages,
            "recommendations": recommendations,
            "steps": steps_log,
            "recording_dir": str(run_dir),
            "video_path": video_path,
            "screenshots": screenshots,
            "screenshot_data_url": thumb_url,
        }

        artifact_path = self._write_html_artifact(report, run_id)
        report["html_artifact_path"] = str(artifact_path)
        return report

    @staticmethod
    def format_audit_markdown(report: dict[str, Any]) -> str:
        """Memformat hasil Browser Agent menjadi laporan Bahasa Indonesia lengkap (termasuk Tech Stack & Sub-halaman)."""
        if not report.get("ok"):
            return f"**Browser Agent Gagal:** {report.get('error', 'Terjadi kesalahan.')}\n\n*Solusi:* {report.get('solution', '')}"

        dom = report.get("dom_audit") or {}
        tech = report.get("tech_stack") or {}
        tech_cats = tech.get("categories") or {}
        c_errs = report.get("console_errors") or []
        f_reqs = report.get("failed_requests") or []
        recs = report.get("recommendations") or []
        visited = report.get("visited_pages") or []
        mode_lbl = "Headless (cepat)" if report.get("headless") else "Visible Window"

        lines = [
            f"**Hasil Analisis Mendalam Browser Agent ({report.get('browser_name')}, {mode_lbl}):**",
            f"- **URL Target**: `{report.get('url')}` → **URL Akhir**: `{report.get('final_url')}`",
            f"- **Judul Halaman**: `{report.get('title') or '(tanpa judul)'}` | **HTTP**: `{report.get('http_status') or '-'}` | **Durasi**: `{report.get('load_ms')} ms`",
            f"- **Kesehatan Teknis**: `{len(c_errs)}` Console Error · `{len(f_reqs)}` Failed Request (4xx/5xx) · `{len(dom.get('broken_images') or [])}` Gambar Rusak · Overflow Horizontal `{dom.get('horizontal_overflow_px', 0)}px`",
        ]

        login = report.get("login") or {}
        if login.get("attempted"):
            lines.append(f"- **Status Login**: {login.get('note', '')} *(kredensial hanya di RAM, tidak disimpan ke disk)*")

        if report.get("captcha_detected"):
            lines.append(f"\n> **Peringatan Keamanan:** {report.get('captcha_reason')} Agen berhenti otomatis tanpa mem-bypass verifikasi.")

        # Bagian Tech Stack (jawaban langsung untuk pertanyaan "teknologinya pakai apa saja")
        if tech_cats:
            lines.append(f"\n**Teknologi & Tech Stack Terdeteksi ({tech.get('total_detected', 0)} komponen):**")
            for cat, items in tech_cats.items():
                joined = ", ".join(f"**`{it['name']}`** ({it['evidence']})" for it in items)
                lines.append(f"- **{cat}**: {joined}")
        else:
            lines.append("\n**Teknologi Terdeteksi:** HTML/CSS/JavaScript standar (tidak ada signature framework khusus di header/DOM).")

        api_eps = tech.get("api_endpoints") or []
        if api_eps:
            lines.append("\n**Endpoint API / XHR Teramati:**")
            for ep in api_eps[:6]:
                lines.append(f"- `{ep}`")

        menus = tech.get("detected_menus") or []
        if menus:
            menu_preview = ", ".join(f"`{m['label']}`" for m in menus[:10])
            more_m = f" *(+{len(menus) - 10} lainnya)*" if len(menus) > 10 else ""
            lines.append(f"\n**Menu / Modul Aplikasi Terdeteksi ({len(menus)}):** {menu_preview}{more_m}")

        if visited:
            lines.append(f"\n**Halaman Internal yang Dieksplorasi ({len(visited)}):**")
            for vp in visited:
                lines.append(f"- **{vp['label']}** (`{vp['url']}`) — HTTP `{vp['status']}`")

        sec_hdrs = tech.get("security_headers") or {}
        if sec_hdrs:
            active_sec = [k.split(" ")[0] for k, v in sec_hdrs.items() if v]
            miss_sec = [k.split(" ")[0] for k, v in sec_hdrs.items() if not v]
            lines.append(
                f"\n**Security Headers:** Aktif: {', '.join(f'`{x}`' for x in active_sec) or '—'} | "
                f"Belum terpasang: {', '.join(f'`{x}`' for x in miss_sec) or 'Semua lengkap'}"
            )

        if c_errs:
            lines.append("\n**Console Errors Terdeteksi:**")
            for ce in c_errs[:5]:
                lines.append(f"- `{ce['type']}`: `{ce['text'][:180]}`")

        if f_reqs:
            lines.append("\n**Failed Network Requests:**")
            for fr in f_reqs[:5]:
                lines.append(f"- `[{fr['status']}] {fr['method']}` `{fr['url'][:130]}`")

        if recs:
            lines.append("\n**Masukan & Rekomendasi Perbaikan:**")
            for r in recs[:6]:
                lines.append(f"- {r}")

        return "\n".join(lines)

    @staticmethod
    def format_rag_context(report: dict[str, Any], max_chars: int = 2000) -> str:
        """Menyusun ringkasan fakta browser + Tech Stack nyata sebagai konteks RAG untuk LLM lokal."""
        if not report.get("ok"):
            return ""
        dom = report.get("dom_audit") or {}
        tech = report.get("tech_stack") or {}
        parts = [
            f"HASIL BROWSER AGENT LIVE ({report.get('url')} -> {report.get('final_url')}):",
            f"HTTP={report.get('http_status')}, Title='{report.get('title')}', Load={report.get('load_ms')}ms",
            f"ConsoleErrors={len(report.get('console_errors') or [])}, FailedRequests={len(report.get('failed_requests') or [])}, "
            f"BrokenImages={len(dom.get('broken_images') or [])}, HorizOverflowPx={dom.get('horizontal_overflow_px', 0)}",
        ]
        for cat, items in (tech.get("categories") or {}).items():
            parts.append(f"Tech[{cat}]: " + ", ".join(f"{it['name']} ({it['evidence']})" for it in items))
        if tech.get("api_endpoints"):
            parts.append("API/XHR: " + ", ".join(tech["api_endpoints"][:6]))
        if report.get("visited_pages"):
            parts.append("Sub-halaman dieksplorasi: " + ", ".join(f"{vp['label']}={vp['url']}" for vp in report["visited_pages"]))
        for ce in (report.get("console_errors") or [])[:4]:
            parts.append(f"ConsoleError: {ce['text'][:160]}")
        for fr in (report.get("failed_requests") or [])[:4]:
            parts.append(f"FailedReq: {fr['status']} {fr['method']} {fr['url'][:120]}")
        if dom.get("body_preview"):
            parts.append(f"Ringkasan Teks Halaman: {dom['body_preview'][:420]}")
        return "\n".join(parts)[:max_chars]

