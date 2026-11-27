"""Pembelajaran Pengetahuan Permanen Langsung dari URL Dokumentasi Publik (`POST /learn/url` & chat).

Memungkinkan pengguna menempel tautan dokumentasi resmi (mis. `https://kmp.jetbrains.com/...`,
`https://kotlinlang.org/docs/multiplatform.html`) agar asisten membaca ringkasannya secara aman
(menghormati blokir CAPTCHA/403, menolak IP privat/SSRF), mendeteksi bahasanya otomatis,
lalu menyimpannya sebagai entri terverifikasi di Knowledge Base offline (`knowledge/<lang>.jsonl`).
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from accuracy.query_expansion import expand_query_acronyms

_URL_RE = re.compile(r"(https?://[^\s<>\"'\)\]]+)", re.IGNORECASE)

_LEARN_URL_INTENT_RE = re.compile(
    r"\b(pelajari|belajar\s+dari|ajari\s+dari|ajari\s+link|simpan\s+(?:link|url|dok|dokumentasi|halaman)|"
    r"masukkan\s+(?:link|url|ini)\s+ke\s+kb|simpan\s+ke\s+kb|tambah\s+pengetahuan\s+dari|"
    r"learn\s+(?:from|url|link)|ingest\s+url|catat\s+(?:link|url|dokumentasi))\b",
    re.IGNORECASE,
)

_BROWSER_AUDIT_OVERRIDE_RE = re.compile(
    r"\b(audit\s+web|analisis\s+web|cek\s+error\s+web|screenshot|rekam\s+browser|console\s+error|login|password)\b",
    re.IGNORECASE,
)


def is_safe_public_http_url(url: str) -> tuple[bool, str]:
    """Validasi URL publik (hanya http/https, tolak localhost/IP privat/metadata untuk mencegah SSRF)."""
    try:
        parsed = urlparse((url or "").strip())
    except Exception:
        return False, "Format URL tidak valid."
    if parsed.scheme not in ("http", "https"):
        return False, "Hanya skema http:// atau https:// yang didukung."
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return False, "Host localhost/lokal tidak diizinkan untuk URL Learner."
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            return False, "Alamat IP privat/internal ditolak demi keamanan SSRF."
    except ValueError:
        if "." not in host:
            return False, "Nama domain publik tidak valid."
    return True, ""


def detect_learn_url_request(message: str) -> dict[str, Any] | None:
    """Mendeteksi perintah alami untuk mempelajari/menyimpan materi dari URL dokumentasi ke KB lokal."""
    raw = (message or "").strip()
    if not raw or _BROWSER_AUDIT_OVERRIDE_RE.search(raw):
        return None
    m_url = _URL_RE.search(raw)
    if not m_url:
        return None
    if not _LEARN_URL_INTENT_RE.search(raw):
        return None

    url = m_url.group(1).rstrip(".,;!?")
    note = re.sub(r"\s+", " ", raw.replace(m_url.group(1), " ")).strip(" :,-")
    return {
        "url": url,
        "user_note": note,
    }


def _describe_url_structure(url: str) -> tuple[str, list[str]]:
    """Mengekstrak konteks tambahan dari domain, path, dan query parameter URL (berguna untuk SPA seperti kmp.jetbrains.com)."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    host_clean = host[4:] if host.startswith("www.") else host
    path_parts = [p for p in parsed.path.split("/") if p and not p.endswith((".html", ".htm"))]
    qs = parse_qs(parsed.query)

    kws: list[str] = []
    for part in host_clean.split("."):
        if len(part) >= 2 and part not in ("com", "org", "dev", "io", "net", "www", "docs", "help"):
            kws.append(part)
    for seg in path_parts[:4]:
        for tok in re.findall(r"[a-zA-Z0-9]+", seg.lower()):
            if len(tok) >= 2:
                kws.append(tok)

    param_notes: list[str] = []
    for k, vals in list(qs.items())[:8]:
        v_str = ",".join(vals[:2])
        param_notes.append(f"`{k}={v_str}`")
        if len(k) >= 2:
            kws.append(k.lower())
        for v in vals[:2]:
            if v.lower() not in ("true", "false", "1", "0") and len(v) >= 2:
                kws.append(v.lower())

    summary_parts: list[str] = []
    if path_parts:
        summary_parts.append(f"Topik path: `/{'/'.join(path_parts[:4])}`")
    if param_notes:
        summary_parts.append(f"Konfigurasi parameter URL: {', '.join(param_notes)}")
    return " · ".join(summary_parts), list(dict.fromkeys(kws))


def learn_from_url(
    url: str,
    online_docs: Any,
    kb: Any,
    retriever: Any,
    nlp: Any,
    language: str = "",
    topic_hint: str = "",
    user_note: str = "",
) -> dict[str, Any]:
    """Membaca URL dokumentasi secara aman lalu menyimpannya sebagai pengetahuan permanen di KB offline."""
    clean_url = (url or "").strip().rstrip(".,;!?")
    ok_url, err_url = is_safe_public_http_url(clean_url)
    if not ok_url:
        return {"ok": False, "blocked": False, "error": err_url}

    scraped_data = online_docs.scrape_page(clean_url, max_chars=1400)
    if scraped_data.get("blocked"):
        return {
            "ok": False,
            "blocked": True,
            "error": (
                f"Halaman `{clean_url}` dilindungi CAPTCHA / anti-bot sehingga dilewati secara aman. "
                "Salin ringkasan teksnya lalu gunakan tombol **Ajari / Koreksi Jawaban Ini**."
            ),
        }

    page_title = str(scraped_data.get("title") or "").strip()
    page_excerpt = str(scraped_data.get("excerpt") or "").strip()
    scraped_ok = bool(scraped_data.get("ok") and page_excerpt)

    url_meta_note, url_kws = _describe_url_structure(clean_url)
    domain = online_docs._domain_of(clean_url)
    clean_note = re.sub(
        r"\b(tolong|coba|pelajari|belajar\s+dari|ajari\s+dari|simpan\s+link|simpan\s+url|simpan\s+ke\s+kb|link|url)\b",
        " ",
        user_note or "",
        flags=re.IGNORECASE,
    )
    clean_note = re.sub(r"\s+", " ", clean_note).strip(" :,-")

    if not scraped_ok and len(clean_note) < 12 and not page_title and not url_meta_note:
        return {
            "ok": False,
            "blocked": False,
            "error": (
                f"Gagal mengambil isi dari `{clean_url}` (offline/timeout atau halaman memerlukan JavaScript penuh). "
                "Pastikan koneksi aktif atau sertakan ringkasan singkat bersama URL tersebut."
            ),
        }

    combined_for_lang = " ".join(x for x in (topic_hint, clean_note, page_title, page_excerpt[:300], " ".join(url_kws)) if x)
    expanded_for_lang, acronym_pairs = expand_query_acronyms(combined_for_lang)

    norm_lang = ""
    if language and language.lower() not in ("auto", "unknown", "general"):
        norm_lang = nlp.language_detector.normalize_language(language) or language.lower().strip()
    if not norm_lang:
        det = nlp.language_detector.detect(expanded_for_lang, context={})
        norm_lang = det.language if det.language not in ("unknown", "") else "general"

    subject = (topic_hint or page_title or clean_note[:90] or domain).strip()
    answer_parts: list[str] = [f"**{subject}** (`{domain}`):"]
    if page_excerpt:
        answer_parts.append(page_excerpt[:900])
    elif clean_note:
        answer_parts.append(clean_note[:600])
    if clean_note and page_excerpt and clean_note.lower() not in page_excerpt.lower():
        answer_parts.append(f"Catatan pengguna: {clean_note[:300]}")
    if url_meta_note:
        answer_parts.append(url_meta_note)
    answer_parts.append(f"Referensi resmi: [{subject}]({clean_url})")
    final_answer = "\n\n".join(answer_parts)

    extra_kws: list[str] = []
    for acr, exp in acronym_pairs:
        extra_kws.append(acr)
        extra_kws.extend(exp.split())
    title_toks = [t for t in re.findall(r"[a-zA-Z0-9_+#.-]{2,}", subject.lower()) if len(t) >= 2]
    all_keywords = list(dict.fromkeys([norm_lang, *extra_kws, *url_kws, *title_toks]))[:14]

    q_examples = [
        f"apa itu {subject} di {norm_lang}" if norm_lang != "general" else f"apa itu {subject}",
        f"jelaskan tentang {subject}",
    ]
    if clean_note and len(clean_note) >= 6:
        q_examples.append(clean_note[:140])
    for acr, exp in acronym_pairs[:2]:
        q_examples.append(f"apa itu {acr} ({exp}) di {norm_lang}" if norm_lang != "general" else f"apa itu {acr} {exp}")
    q_examples = list(dict.fromkeys(q_examples))[:6]

    entry = kb.add_entry(
        question=q_examples[0],
        answer=final_answer,
        language=norm_lang,
        intent="general_qa",
        keywords=all_keywords,
        code_snippet="",
        code_template="",
        tags=["self_learned", "url_learned", "verified"],
        question_examples=q_examples,
        verified=True,
        source=f"URL Learned: {domain} ({clean_url})",
    )
    reindexed_docs = retriever.rebuild()
    train_info = nlp.train()

    return {
        "ok": True,
        "blocked": False,
        "url": clean_url,
        "title": subject,
        "language": norm_lang,
        "scraped": scraped_ok,
        "entry": entry,
        "reindexed_docs": reindexed_docs,
        "retrain": train_info,
    }

