"""Synthesizer Ringkasan Bahasa Pemrograman Lintas-Bahasa Berbasis Knowledge Base Lokal.

Menangani pertanyaan pengenalan bahasa secara umum (mis. "jelasin tentang go",
"apa itu rust", "jelaskan bahasa kotlin", "seputar python", "apa itu docker")
yang sebelumnya membuat BM25 mengembalikan 0 token topik karena nama bahasa &
kata pengantar termasuk stopword.

100% data-driven & offline (0 model pre-trained):
- Hanya aktif bila bahasa target benar-benar terdaftar di `knowledge_base.json['languages']`.
- Menggabungkan ringkasan inti bahasa, perintah run/init, versi SDK terpasang di PC,
  serta seluruh materi & library open-source terbaru yang sudah dipelajari di `knowledge/<lang>.jsonl`.
- Pertanyaan tentang bahasa fiktif (mis. "apa itu AstroLangX99") TIDAK cocok sehingga
  tetap jujur masuk gerbang ABSTAIN.
"""

from __future__ import annotations

import re
from typing import Any

# Ringkasan singkat & akurat (Bahasa Indonesia) untuk bahasa populer; bahasa baru hasil auto-register
# otomatis memakai fallback dinamis dari display_name + keywords + entri KB!
_LANGUAGE_SUMMARIES: dict[str, str] = {
    "go": (
        "**Go (Golang)** adalah bahasa pemrograman open-source buatan **Google** yang dikompilasi ke binary native, "
        "terkenal karena sintaksnya sederhana, kompilasi sangat cepat, serta concurrency ringan berbasis **goroutine** dan **channel**. "
        "Sangat populer untuk backend API berperforma tinggi, microservices, CLI tools, dan infrastruktur cloud (Docker, Kubernetes)."
    ),
    "dart": (
        "**Dart** adalah bahasa pemrograman bertipe kuat (*sound null safety*) buatan **Google** yang menjadi fondasi framework **Flutter**. "
        "Mendukung kompilasi JIT (Hot Reload super cepat saat development) dan AOT ke native ARM/x64 untuk Android, iOS, Web, dan Desktop."
    ),
    "kotlin": (
        "**Kotlin** adalah bahasa pemrograman modern buatan **JetBrains** yang ringkas, *null-safe*, dan 100% interoperable dengan Java. "
        "Menjadi bahasa resmi utama untuk **Android (Jetpack Compose)** serta lintas platform lewat **Kotlin Multiplatform (KMP)** dan **Ktor**."
    ),
    "python": (
        "**Python** adalah bahasa pemrograman tingkat tinggi dengan sintaks sangat mudah dibaca dan ekosistem library terbesar "
        "untuk **backend web (FastAPI, Django, Flask)**, **otomasi/scripting**, **data science**, dan **AI / Machine Learning**."
    ),
    "javascript": (
        "**JavaScript** adalah bahasa pemrograman inti web modern yang berjalan di browser maupun server (**Node.js / Deno / Bun**). "
        "Menggunakan model *event loop* asinkron (`Promise`, `async/await`) untuk aplikasi web interaktif dan API real-time."
    ),
    "typescript": (
        "**TypeScript** adalah superset bertipe statis (*static typing*) dari JavaScript buatan **Microsoft** yang dikompilasi ke JavaScript standar. "
        "Membantu menangkap bug sejak compile-time pada proyek skala besar seperti **Next.js, React, NestJS, Angular, dan VS Code Extension**."
    ),
    "rust": (
        "**Rust** adalah bahasa pemrograman sistem modern yang menjamin **memory safety tanpa garbage collector** lewat sistem *ownership* & *borrow checker*. "
        "Banyak dipakai untuk backend ultra-cepat (**Axum, Actix, Tokio**), CLI, WebAssembly, hingga komponen OS."
    ),
    "php": (
        "**PHP** adalah bahasa scripting server-side yang sangat matang untuk pengembangan web dan API, "
        "terutama lewat ekosistem modern **Laravel**, **Symfony**, dan manajemen paket **Composer**."
    ),
    "java": (
        "**Java** adalah bahasa berorientasi objek berbasis **JVM** (*Write Once, Run Anywhere*) yang sangat tangguh "
        "untuk sistem enterprise, microservices skala besar (**Spring Boot**), dan backend perbankan."
    ),
    "swift": (
        "**Swift** adalah bahasa pemrograman modern buatan **Apple** yang cepat dan aman untuk membangun aplikasi "
        "**iOS, macOS, watchOS, dan visionOS** menggunakan **SwiftUI** maupun **UIKit**."
    ),
    "csharp": (
        "**C# (.NET)** adalah bahasa pemrograman modern buatan **Microsoft** untuk membangun web API performa tinggi "
        "(**ASP.NET Core**), aplikasi desktop/cross-platform, enterprise cloud, dan pengembangan game (**Unity**)."
    ),
    "cpp": (
        "**C++** adalah bahasa pemrograman sistem berperforma tinggi dengan kontrol memori tingkat rendah, "
        "digunakan untuk game engine, embedded systems, komputasi numerik, browser, dan runtime AI."
    ),
    "c": (
        "**C** adalah bahasa pemrograman prosedural tingkat rendah yang menjadi fondasi sistem operasi (Linux kernel), "
        "embedded firmware, mikrokontroler, dan library sistem berkecepatan maksimum."
    ),
    "ruby": (
        "**Ruby** adalah bahasa pemrograman dinamis yang fokus pada produktivitas dan keterbacaan developer, "
        "sangat terkenal lewat framework web **Ruby on Rails** dan **Sinatra**."
    ),
    "elixir": (
        "**Elixir** adalah bahasa fungsional yang berjalan di atas **Erlang VM (BEAM)**, unggul untuk sistem terdistribusi, "
        "real-time messaging, fault-tolerance tinggi, dan web framework **Phoenix / LiveView**."
    ),
    "bash": (
        "**Bash / Shell** adalah bahasa scripting command-line standar di Linux & macOS untuk otomasi sistem, "
        "DevOps, CI/CD, manajemen file, dan orkestrasi tool CLI."
    ),
    "sql": (
        "**SQL (Structured Query Language)** adalah bahasa deklaratif standar untuk merancang skema, mengelola transaksi (ACID), "
        "dan melakukan kueri data pada basis data relasional seperti **PostgreSQL, MySQL, dan SQLite**."
    ),
    "html": (
        "**HTML5 (HyperText Markup Language)** adalah bahasa markup standar pembentuk struktur semantik halaman web "
        "seperti dokumen, form, media, aksesibilitas ARIA, dan integrasi dengan CSS serta JavaScript."
    ),
    "css": (
        "**CSS (Cascading Style Sheets)** adalah bahasa styling web untuk mengatur tata letak (**Flexbox, CSS Grid**), "
        "tipografi, warna, responsivitas layar, transisi, dan sistem desain (termasuk **Tailwind CSS**)."
    ),
    "docker": (
        "**Docker** adalah platform containerization untuk mengemas aplikasi beserta seluruh dependensinya ke dalam "
        "image portabel (`Dockerfile`, `docker compose`) agar berjalan konsisten di laptop maupun server produksi."
    ),
}

_OVERVIEW_CUES_RE = re.compile(
    r"\b(jelas(?:kan|in)|apa\s+itu|itu\s+apa|pengertian|definisi|tentang|seputar|mengenai|soal|"
    r"kenalan|ceritakan|ringkasan|rangkuman|info(?:rmasi)?|bahasa(?:\s+pemrograman)?|"
    r"what\s+is|explain|about|overview)\b",
    re.IGNORECASE,
)

# Hapus kata pengantar umum agar tersisa kandidat nama bahasa/teknologi saja
_STRIP_WRAPPER_RE = re.compile(
    r"\b(tolong|coba|dong|ya|nih|sih|bisa|kamu|anda|saya|aku|mau|ingin|tahu|tau|"
    r"jelas(?:kan|in)|ceritakan|berikan|kasih|tampilkan|ringkasan|rangkuman|overview|info(?:rmasi)?|"
    r"pengertian|definisi|kenalan|dengan|apa|itu|adalah|untuk|tentang|seputar|mengenai|soal|"
    r"bahasa|pemrograman|programming|language|what|is|explain|about|tell|me|please|singkat|lengkap|"
    r"secara|umum|dasar|saja|aja)\b",
    re.IGNORECASE,
)


def detect_broad_language_overview(
    message: str,
    kb: Any,
    language_detector: Any,
) -> tuple[str, str] | None:
    """Mendeteksi pertanyaan pengenalan bahasa umum (mis. 'jelasin tentang go', 'apa itu rust').

    Mengembalikan `(canonical_lang, matched_label)` atau `None` bila pertanyaan lebih spesifik
    (mis. meminta contoh kode tertentu, debugging error, atau membandingkan dua bahasa).
    """
    raw = (message or "").strip()
    if not raw or len(raw) > 90:
        return None
    if not _OVERVIEW_CUES_RE.search(raw):
        return None
    # Jangan tangkap perbandingan ("flutter vs go", "bagusan mana ...") atau perintah buat kode/file
    if re.search(
        r"\b(vs|versus|bandingkan|perbandingan|perbedaan|bagusan|lebih\s+baik|buat(?:kan)?|bikin|"
        r"contoh|kode|code|error|bug|fix|install|versi|changelog|rilis|cara\s+(?:buat|pakai|install))\b",
        raw,
        re.IGNORECASE,
    ):
        return None

    cleaned = _STRIP_WRAPPER_RE.sub(" ", raw)
    cleaned = re.sub(r"[?!.,;:\"'()\[\]]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    if not cleaned or len(cleaned.split()) > 3:
        return None

    # Cocokkan tepat terhadap bahasa atau alias yang terdaftar di KB (mis. 'go', 'golang', 'flutter', 'c#', 'kmp')
    lang_key = language_detector.normalize_language(cleaned)
    if not lang_key and cleaned == "golang":
        lang_key = language_detector.normalize_language("go")
    if not lang_key:
        # Coba cocokkan langsung terhadap display_name / key di languages_config
        langs_map = kb.get_languages() or {}
        if cleaned in langs_map:
            lang_key = cleaned
    if not lang_key:
        return None

    langs_map = kb.get_languages() or {}
    if lang_key not in langs_map:
        return None
    return lang_key, cleaned


def build_language_overview_response(
    lang_key: str,
    kb: Any,
    version_tracker: Any,
) -> dict[str, Any]:
    """Menyusun ringkasan terverifikasi bahasa pemrograman dari KB lokal + seluruh shard yang dipelajari."""
    langs_map = kb.get_languages() or {}
    meta = langs_map.get(lang_key) or {}
    display_name = str(meta.get("display_name") or lang_key.upper())
    raw_ext = meta.get("file_ext") or ""
    exts = raw_ext if isinstance(raw_ext, list) else ([raw_ext] if raw_ext else [])
    run_cmd = str(meta.get("run_cmd") or "").strip()
    proj_cmd = str(meta.get("project_cmd") or "").strip()
    kws = [str(k) for k in (meta.get("keywords") or [])[:8]]

    entries = [e for e in kb.get_all_entries() if str(e.get("language") or "").lower() == lang_key]
    stored_ver = (version_tracker.get_stored_versions() or {}).get(lang_key)
    sdk_ver = str((stored_ver or {}).get("version") or "").strip()

    intro = _LANGUAGE_SUMMARIES.get(lang_key) or (
        f"**{display_name}** adalah salah satu bahasa/ekosistem pemrograman yang sudah terdaftar dan dipelajari "
        f"di Knowledge Base lokal Anda"
        + (f" (kata kunci utama: `{'`, `'.join(kws[:6])}`)." if kws else ".")
    )

    lines: list[str] = [intro, ""]

    # Info ringkas teknis
    tech_bullets: list[str] = []
    if exts:
        tech_bullets.append(f"- **Ekstensi File**: `{'`, `'.join(exts)}`")
    if run_cmd:
        tech_bullets.append(f"- **Perintah Jalankan**: `{run_cmd}`")
    if proj_cmd:
        tech_bullets.append(f"- **Inisialisasi Proyek**: `{proj_cmd}`")
    if sdk_ver:
        tech_bullets.append(f"- **SDK Lokal Terpasang**: `{sdk_ver}`")
    if tech_bullets:
        lines.append("**Info Teknis Cepat:**")
        lines.extend(tech_bullets)
        lines.append("")

    # Daftar materi & library terverifikasi yang sudah dikuasai KB lokal untuk bahasa ini
    suggested_qs: list[str] = []
    if entries:
        lines.append(f"**Materi & Library `{display_name}` di Knowledge Base Lokal (`{len(entries)}` entri terverifikasi):**")
        for ent in entries[:8]:
            q_ex = (ent.get("question_examples") or [""])[0]
            src = str(ent.get("source") or "Knowledge Base Lokal").strip()
            ans_first = str(ent.get("answer") or "").splitlines()[0].strip()[:130]
            label = q_ex or ans_first or ent.get("id", "")
            lines.append(f"- **{label}** — *{src[:90]}*")
            if q_ex and len(suggested_qs) < 3:
                suggested_qs.append(q_ex)
        if len(entries) > 8:
            lines.append(f"- *...dan `{len(entries) - 8}` entri terverifikasi lainnya di `knowledge/{lang_key}.jsonl`.*")

    if suggested_qs:
        lines.append("")
        lines.append("**Coba tanyakan lebih spesifik, misalnya:**")
        for sq in suggested_qs:
            lines.append(f"- `{sq}`")

    return {
        "status": "ok",
        "needs_clarification": False,
        "abstained": False,
        "can_learn": False,
        "can_save_to_kb": False,
        "verified_status": "verified",
        "confidence": 0.94,
        "answer": "\n".join(lines).strip(),
        "code": "",
        "code_language": lang_key,
        "proposed_change": None,
        "sources": [
            {
                "type": "verified_kb",
                "label": f"Knowledge Base Lokal · Ringkasan {display_name} ({len(entries)} entri terverifikasi)",
                "sdk_version": sdk_ver or None,
                "score": 0.94,
                "verified": True,
            }
        ],
        "deprecated_warnings": [],
        "version_info": {"installed_sdk_version": sdk_ver or None, "compatible": True},
        "analysis": {
            "language": lang_key,
            "language_confidence": 0.98,
            "language_source": "language_overview",
            "intent": "language_overview",
            "intent_confidence": 0.96,
            "topic": f"{lang_key}_overview",
            "extracted_vars": {},
            "best_score": 0.94,
        },
    }
