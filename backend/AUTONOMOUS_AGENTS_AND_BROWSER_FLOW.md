# Arsitektur 3 Tahap: Browser Agent, Autonomous Coding Agent, & Local/LAN LLM (`AUTONOMOUS_AGENTS_AND_BROWSER_FLOW`)

Dokumen ini menjelaskan cara kerja tiga tahap upgrade bergaya Antigravity yang berjalan **100% lokal** di komputer/laptop pengguna dengan kemampuan koneksi internet & browser nyata.

## File yang Terlibat

- `browser_agent.py` (**Tahap 1**) — Browser Agent lokal berbasis Playwright + Chrome/Chromium/Brave/Edge bawaan OS, perekam video `.webm` (`data/browser_recordings/`), screenshot `.png`, audit Console/Network/DOM, eksplorasi aman sub-halaman menu (read-only), login aman ber-redaksi, rem otomatis CAPTCHA/2FA, & laporan HTML (`data/html_artifacts/`).
- `web_tech_detector.py` — Detektor Tech Stack bergaya Wappalyzer 100% lokal dari HTTP headers, nama cookie, DOM/atribut framework, aset `<script>`/`<link>`, `window.*` globals, API/XHR, dan Security Headers.
- `coding_agent.py` (**Tahap 2**) — Autonomous Coding Agent multi-langkah (`scan_workspace` → `search_workspace` → `run_cli` via whitelist `task_executor.py` → `diagnose_errors` & baca slice baris error → `html_artifacts/`).
- `structure_scaffolder.py` — Scaffolder lokal berbasis prompt alami: bikin folder baru, bikin struktur folder & file dari tree ASCII / file `@*.md`, serta preset Flutter BLoC/Cubit Clean Architecture.
- `local_utilities.py` — Utilitas deterministik instan (< 1 ms): kalkulator matematika AST aman (`5 + 6 = 11`), persentase, konversi unit (MB/GB/detik/menit), dan waktu lokal.
- `domain_prompts.py` — Builder system prompt khusus domain (`flutter_mobile`, `kotlin_android`, `web_ui`, `backend_api`) agar model lokal (1.5B–32B) menghasilkan kode Mobile/Web/Backend lebih bersih & sesuai best practice.
- `remote_llm_client.py` (**Tahap 3**) — Klien `/v1/chat/completions` untuk server AI lokal/LAN berkecepatan tinggi (**LM Studio** `1234`, **llama.cpp / vLLM** `8080`, **Ollama PC GPU di LAN** `11434/v1`, atau endpoint kustom) + auto-probe port lokal (`GET /providers/local`).
- `server.py` — Router terpadu `/chat` + endpoint langsung `/browser/audit`, `/browser/recordings`, `/agent/run`, dan `/providers/local`.

## Alur Kerja Langkah demi Langkah

### Tahap 1 — Browser Agent + Recording (`browser_recordings/`)
1. User mengirim URL (+ opsional `username: ... password: ...`), misalnya:
   - `"coba analisis web ini http://localhost:3000 username: admin password: secret"`
2. `extract_browser_task()` menangkap URL, kredensial opsional, serta preferensi mode (`visible` / `headless`).
3. `redact_credentials()` langsung menyensor password menjadi `[REDACTED]` sebelum pesan disimpan ke `brain/` atau diteruskan ke LLM — password hanya hidup di RAM selama eksekusi.
4. `LocalBrowserAgent.run_audit()` membuka Chrome/Chromium lokal dengan `record_video_dir` ke `data/browser_recordings/<session>/<run_id>/`.
5. Sebelum mengisi form apa pun, `_detect_captcha_or_2fa()` memeriksa halaman; jika muncul CAPTCHA / Cloudflare Turnstile / OTP / 2FA, agen **berhenti otomatis** (tidak pernah bypass) dan memberi catatan ke user.
6. Agen mencatat semua `console.error`, `pageerror`, `failed_requests` (`4xx`/`5xx`), `broken_images`, `horizontal_overflow_px`, serta menulis laporan visual `data/html_artifacts/browser_audit_<run_id>.html`.

### Tahap 2 — Autonomous Multi-Step Coding Agent
1. User mengetik perintah agent (mis. `"agent: audit proyek ini"`, `"cek error proyek ini pakai cli"`, `"jalankan flutter analyze"`).
2. `AutonomousCodingAgent.run()` menjalankan langkah berurutan dan menyimpan jejaknya di `agent_steps[]`:
   - `scan_workspace`: deteksi stack (`Flutter / Dart`, `Python`, `Node.js / TypeScript`, `Go`, `Rust`, file `*_cubit.dart`/`*_bloc.dart`).
   - `search_workspace`: grep simbol di seluruh kode sumber proyek.
   - `run_cli`: jalankan perintah aman dari whitelist `task_executor.py` (`flutter analyze`, `flutter test`, `pytest`, `unittest`, `npm run compile`, `go vet`, `cargo check`, `git status`).
   - `diagnose_errors`: mencocokkan error dengan `MobileErrorAnalyzer` dan membaca potongan baris sumber `file:line`.
3. Jika mode **`Ollama`** atau **`Local/LAN Server`** aktif, seluruh bukti nyata dari CLI & file error disuntikkan ke RAG LLM agar saran perbaikan akurat.

### Tahap 3 — Local/LAN Fast OpenAI-Compatible Engine (`external_llm`)
1. `GET /providers/local` memindai server AI lokal yang aktif (`Ollama :11434`, `LM Studio :1234`, `llama.cpp :8080`, dan URL LAN/kustom).
2. Saat flag `engine_mode = "external_llm"` dipilih, jika URL kustom kosong, backend otomatis memilih server lokal OpenAI-compatible pertama yang sedang menyala — sehingga tetap 100% lokal tanpa perlu konfigurasi manual.

## Edge Cases & Keamanan

- **Linux tanpa display GUI**: Jika user meminta mode `visible` di lingkungan tanpa `DISPLAY`/`WAYLAND_DISPLAY`, Browser Agent otomatis fallback ke `headless=True`.
- **URL vs OS Path**: `server.py` mengecek `extract_browser_task()` **sebelum** `os_navigator`, sehingga path pada URL (seperti `https://site.com/login`) tidak pernah salah dibaca sebagai folder OS lokal.
- **Kredensial sensitif**: Password tidak pernah ditulis ke `data/brain/`, `execution.log`, maupun laporan HTML.

