"""Domain-Specialized Engineering Prompt Builder untuk LLM Lokal (Mobile Flutter, Web UI, Backend/API).

Model lokal berukuran ringkas (1.5B-7B) menghasilkan kode jauh lebih rapi, modern, dan minim bug
ketika diberi panduan arsitektur domain yang fokus dan ringkas (tidak membebani context CPU).
"""

from __future__ import annotations

import re


def detect_engineering_domain(message: str, language: str = "") -> str:
    """Mengklasifikasikan domain teknis pertanyaan agar prompt sistem menyesuaikan secara tepat."""
    text = f"{language} {message}".lower()

    if re.search(
        r"\b(flutter|dart|cubit|bloc|flutter_bloc|widget|scaffold|statelesswidget|statefulwidget|"
        r"blocbuilder|blocconsumer|blocprovider|equatable|pubspec|go_router|material\s*3)\b",
        text,
    ):
        return "flutter_mobile"

    if re.search(
        r"\b(kotlin|jetpack\s+compose|composable|viewmodel|stateflow|coroutines|android|methodchannel|gradle)\b",
        text,
    ):
        return "kotlin_android"

    if re.search(
        r"\b(backend|rest\s*api|endpoint|api\s+crud|fastapi|flask|express|nestjs|laravel|django|"
        r"microservice|middleware|jwt|auth\s+api|database|postgresql|mysql|sqlite|sql|prisma|gorm|gin|fiber)\b",
        text,
    ):
        return "backend_api"

    if re.search(
        r"\b(html|css|tailwind|react|next\.?js|vue|nuxt|svelte|landing\s+page|navbar|sidebar|"
        r"responsive|frontend|ui\s+web|halaman\s+web|dashboard\s+web|form\s+login\s+web|dark\s+mode)\b",
        text,
    ):
        return "web_ui"

    return "general"


_DOMAIN_GUIDANCE: dict[str, str] = {
    "flutter_mobile": (
        "KEAHLIAN FLUTTER & DART 3 (WAJIB DIPATUHI): "
        "Gunakan Dart 3 null-safety, Material 3, dan arsitektur bersih (BLoC/Cubit Clean Architecture). "
        "Untuk state management gunakan `flutter_bloc` (`Cubit<State>`/`Bloc<Event, State>`) dengan `Equatable` + `copyWith`. "
        "SELALU cek `if (isClosed) return;` setelah `await` sebelum memanggil `emit(...)` di Cubit/BLoC, dan `if (!mounted) return;` di `StatefulWidget`. "
        "Gunakan `BlocBuilder`/`BlocListener`/`BlocConsumer` serta `context.read<T>()` di callback tombol. "
        "Cegah `RenderFlex overflow` dengan `Expanded`/`Flexible`/`SingleChildScrollView` dan hindari API deprecated."
    ),
    "kotlin_android": (
        "KEAHLIAN KOTLIN & ANDROID: "
        "Gunakan Kotlin idiomatik (null-safety `?.`/`?:`, `data class`, `sealed interface`), "
        "Jetpack Compose (`@Composable`, `remember`, `StateFlow`), dan Coroutines (`Dispatchers.IO` untuk jaringan/disk)."
    ),
    "web_ui": (
        "KEAHLIAN WEB UI MODERN: "
        "Gunakan HTML5 semantik (`<header>`, `<main>`, `<section>`), layout responsif (Flexbox/Grid/Tailwind), "
        "hierarki tipografi & kontras warna yang nyaman dibaca, state hover/focus/disabled yang jelas, serta JS/TS bersih tanpa bug DOM."
    ),
    "backend_api": (
        "KEAHLIAN BACKEND & REST API: "
        "Rancang endpoint RESTful yang rapi dengan validasi input ketat, status HTTP tepat (`200`/`201`/`400`/`401`/`404`/`500`), "
        "format error JSON konsisten, parameterized query (anti SQL Injection), dan pemisahan layer Route/Controller -> Service -> Repository."
    ),
    "general": (
        "Jawab jelas, akurat, langsung ke inti, dan terstruktur dalam Bahasa Indonesia."
    ),
}


def build_domain_system_prompt(message: str, language: str = "", compact: bool = False) -> str:
    """Menyusun system prompt cerdas berbasis domain untuk Ollama maupun Local/LAN LLM."""
    domain = detect_engineering_domain(message, language)
    guidance = _DOMAIN_GUIDANCE.get(domain, _DOMAIN_GUIDANCE["general"])

    base = (
        "Kamu adalah Coding Agent lokal profesional berbahasa Indonesia (bergaya Antigravity IDE) yang cerdas, "
        "nyambung dengan riwayat percakapan sebelumnya, dan unggul di Flutter/Mobile (BLoC/Cubit), Kotlin/KMP, "
        "Web UI modern, Backend/REST API, debugging, serta penalaran umum. "
        f"{guidance} "
        "ATURAN NYAMBUNG & AKURAT: "
        "1) Baca riwayat giliran chat sebelumnya dengan teliti — jika pengguna menyanggah, mengoreksi, atau melanjutkan "
        "(mis. 'masa buat disini', 'ubah yang tadi', 'kenapa error'), tanggapi langsung dengan nyambung dan solutif. "
        "2) Gabungkan konteks Workspace Aktif, Referensi Knowledge Base GitHub ([KB-1..3]), dan Referensi Web Live ([1..3]) "
        "bila tersedia agar jawaban selalu mutakhir dan akurat. "
        "3) Untuk diskusi, klarifikasi, konsep, atau matematika, jawab dengan teks Bahasa Indonesia yang mengalir rapi TANPA blok kode palsu. "
        "4) HANYA keluarkan blok kode markdown berlabel bahasa pemrograman asli (```dart, ```python, ```go, ```html, dll.) "
        "jika pengguna benar-benar meminta pembuatan atau perbaikan kode."
    )
    if compact and len(base) > 900:
        return base[:900]
    return base

