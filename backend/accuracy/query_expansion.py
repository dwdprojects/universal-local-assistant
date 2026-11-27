"""Ekspansi Singkatan & Alias Teknis Developer untuk Retrieval Lokal & Web Search.

Memperluas akronim populer secara deterministik (100% offline, 0 model pre-trained)
agar pertanyaan singkat seperti "apa itu KMP di kotlin?" langsung cocok dengan dokumen
yang menulis "Kotlin Multiplatform", sekaligus mencegah Wikipedia/DuckDuckGo salah
mengira "KMP" sebagai algoritma Knuth-Morris-Pratt.
"""

from __future__ import annotations

import re

# Kamus akronim teknis terkurasi (kata kunci huruf kecil -> ekspansi kanonik)
TECH_ACRONYM_MAP: dict[str, str] = {
    "kmp": "kotlin multiplatform",
    "kmm": "kotlin multiplatform mobile",
    "cmp": "compose multiplatform",
    "di": "dependency injection",
    "orm": "object relational mapping",
    "ssr": "server side rendering",
    "ssg": "static site generation",
    "isr": "incremental static regeneration",
    "jwt": "json web token",
    "rbac": "role based access control",
    "grpc": "remote procedure call protobuf",
    "mvvm": "model view viewmodel",
    "mvc": "model view controller",
    "bloc": "business logic component flutter_bloc",
    "crud": "create read update delete",
    "wasm": "webassembly",
    "cicd": "continuous integration continuous deployment",
    "ci/cd": "continuous integration continuous deployment",
    "tdd": "test driven development",
    "ddd": "domain driven design",
    "solid": "single responsibility open closed dependency inversion",
    "pwa": "progressive web app",
    "spa": "single page application",
    "graphql": "graphql schema query mutation",
    "k8s": "kubernetes container orchestration",
    "wsl": "windows subsystem for linux",
    "ndk": "android native development kit",
    "adb": "android debug bridge",
    "ffi": "foreign function interface",
    "cors": "cross origin resource sharing",
    "rest": "representational state transfer rest api",
    "sql": "structured query language database",
    "nosql": "non relational document database",
    "a11y": "accessibility",
    "i18n": "internationalization localization",
    "l10n": "localization",
    "sdk": "software development kit",
    "cli": "command line interface",
    "dto": "data transfer object",
    "dao": "data access object",
}

# Akronim pendek 2 huruf hanya diekspansi bila ada sinyal konteks coding/teknis di kalimatnya
# agar tidak salah melebarkan kata umum bahasa Indonesia ("di" -> "dependency injection"!).
_AMBIGUOUS_SHORT_ACRONYMS: frozenset[str] = frozenset({"di"})

_DI_TECH_CONTEXT_RE = re.compile(
    r"\b(dependency|inject|injection|get_it|getit|injectable|hilt|dagger|koin|kodein|riverpod|"
    r"provider|container|ioc|inversion|service\s+locator|spring|nestjs|angular|fastapi|constructor)\b",
    re.IGNORECASE,
)

# Tokenisasi pola kata termasuk ci/cd
_ACRONYM_TOKEN_RE = re.compile(r"(?<![a-zA-Z0-9_])([a-zA-Z0-9]+(?:/[a-zA-Z0-9]+)?)(?![a-zA-Z0-9_])")


def expand_query_acronyms(query: str) -> tuple[str, list[tuple[str, str]]]:
    """Mengembalikan `(expanded_query, [(acronym, expansion), ...])` tanpa menduplikasi frasa yang sudah ada."""
    raw = (query or "").strip()
    if not raw:
        return "", []

    low = raw.lower()
    matched: list[tuple[str, str]] = []
    additions: list[str] = []
    seen_acronyms: set[str] = set()

    for m in _ACRONYM_TOKEN_RE.finditer(raw):
        token = m.group(1)
        tok_low = token.lower()
        if tok_low in seen_acronyms or tok_low not in TECH_ACRONYM_MAP:
            continue
        if tok_low in _AMBIGUOUS_SHORT_ACRONYMS:
            # Kata "di" dalam Bahasa Indonesia adalah preposisi ("di kotlin", "di flutter").
            # Hanya ekspansi jika ditulis huruf besar "DI" atau disertai konteks dependency injection!
            if token != "DI" and not _DI_TECH_CONTEXT_RE.search(raw):
                continue
        expansion = TECH_ACRONYM_MAP[tok_low]
        seen_acronyms.add(tok_low)
        matched.append((tok_low, expansion))
        if expansion not in low:
            additions.append(expansion)

    if not additions:
        return raw, matched
    return f"{raw} {' '.join(additions)}", matched


def expand_search_query_for_web(query: str) -> str:
    """Memperkaya query Web Search / Wikipedia dengan ekspansi akronim teknis paling relevan."""
    raw = re.sub(r"\s+", " ", (query or "").strip())
    if not raw:
        return ""
    expanded, pairs = expand_query_acronyms(raw)
    if not pairs:
        return raw
    # Batasi tambahan maksimal 2 ekspansi agar query pencarian web tetap fokus & presisi
    low = raw.lower()
    extras: list[str] = []
    for _acr, exp in pairs:
        if exp not in low:
            extras.append(exp)
        if len(extras) >= 2:
            break
    return f"{raw} {' '.join(extras)}" if extras else expanded

