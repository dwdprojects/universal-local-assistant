# Universal Local Coding Assistant (DWD AI)

Asisten coding **local-first** di Visual Studio Code (Panel Kanan bergaya Antigravity IDE) yang menggabungkan mesin **Classic Local 100% Offline** dengan **Hybrid Local LLM (Ollama) adaptif sesuai spesifikasi laptop**, dilengkapi **Compare Mode**, **Live Diff Review di Editor**, **OCR Lintas OS (`RapidOCR`)**, **OS Folder Navigator**, dan **Brain Memory**.

Didesain agar berjalan lintas sistem operasi (**Linux, Windows, dan macOS**) serta mendukung banyak bahasa pemrograman (Flutter/Dart, Kotlin/Android, HTML/CSS/JS, TypeScript, Python, Go, Rust, Java, PHP, C/C++, Swift) dan mudah diperluas tanpa mengubah kode inti.

---

## 1. Fitur Utama

### Mode Mesin dengan Feature Flags (Bisa Dibandingkan Langsung)
Anda dapat berpindah mode kapan saja dari pojok kanan bawah panel chat:

| Flag / Mode | Cara Kerja | Kecepatan | Cocok Untuk |
| :--- | :--- | :--- | :--- |
| **`Classic` (Opsi 1)** | 100% lokal tanpa LLM: TF-IDF NLP, Local SDK Sync, Jinja2 Templates, Mobile Error Analyzer, & Deterministic File Inspector | **Instan (< 100 ms)** | Cek baris/struktur file, error Flutter/Kotlin, boilerplate cepat, laptop spek ringan |
| **`Ollama` (Opsi 2)** | Local LLM via Ollama (`127.0.0.1:11434`) yang diperkaya konteks file bernomor baris, SDK lokal, memori `brain/`, & OCR gambar | **~3–10 detik** *(tergantung CPU/GPU)* | Diskusi bebas, penjelasan kode/screenshot natural, debugging kontekstual |
| **`Compare`** | Menjalankan **Opsi 1** dan **Opsi 2** bersamaan dalam satu tampilan bertumpuk lengkap dengan durasi (`ms`) masing-masing | Ganda | Membandingkan langsung kecepatan & kualitas jawaban |
| **`Offline` ↔ `Online Docs`** | Toggle opsional untuk mengambil dokumentasi resmi (`pub.dev`, StackOverflow API, official docs) + cache lokal 24 jam | Toggle | Saat membutuhkan referensi versi SDK terbaru (mis. Flutter 3.x / Dart 3.x) |

### Fitur Produktivitas & Lokal Pintar
- **Panel Kanan Bergaya Antigravity IDE (`Secondary Side Bar`)**: Buka cepat dengan `Ctrl+Alt+U` (macOS: `Cmd+Alt+U`).
- **Live Editor Staging & Diff Review**: Perubahan kode (`MODIFIED`) langsung tampil di editor utama dengan highlight hijau untuk ditinjau (`Diff`, `Accept`, `Reject`, `Accept All`, `Reject All`). File baru (`NEW`) dibuka sebagai preview sebelum disimpan.
- **Tombol `+` → `Add Context` (`Files`, `@ Mention`, `Folder OS`, `Ajari Bot`)**:
  - Pilih gambar/screenshot sekaligus file kode dari folder mana pun di komputer dalam satu dialog.
  - Mendukung ketik `@` langsung di chat, Drag & Drop file/gambar, dan `Ctrl+V` paste screenshot.
- **OCR Lintas OS Tanpa `apt`/`brew` (`RapidOCR ONNX`)**: Membaca teks kode, daftar perubahan file, dan pesan error dari screenshot Dark Mode maupun Light Mode secara 100% offline di Linux, Windows, dan macOS. Mendukung juga **Ollama Vision** bila Anda memakai model multimodal (`moondream`, `qwen2.5vl`, `llava`, `llama3.2-vision`).
- **Hardware-Adaptive Coding Agent (6 Tier Otomatis)**: Otomatis membaca CPU, RAM, dan GPU/VRAM (NVIDIA CUDA, AMD ROCm, Apple Silicon Unified Memory, atau CPU-only), hanya menampilkan & mengizinkan unduh model Ollama yang kuat dijalankan laptop Anda, serta otomatis menyarankan upgrade model (`7b` / `14b` / `32b`) jika suatu saat Anda pindah ke laptop berspek lebih tinggi.
- **Local File Inspector Anti-Halusinasi**: Menghitung total baris, baris kode aktif, komentar, baris kosong, struktur tag/class/fungsi secara pasti di Python — sekaligus mengirim fakta bernomor baris ke Ollama agar LLM tidak salah hitung.
- **Brain Memory & Cache Cleaner**: Mengingat riwayat percakapan, file terakhir dibahas, posisi folder OS aktif, serta menampilkan peringatan & tombol bersih cache bila ukuran cache melewati batas (`universalAssistant.cacheThresholdMb`).
- **OS Folder Navigator Lintas Platform**: Membaca struktur folder di Linux/Windows/macOS, otomatis mendeteksi & mengindeks proyek referensi, serta memblokir pembacaan file sensitif (`.env`, `id_rsa`, `*.pem`, `*.key`).
- **Local Knowledge Sync & Self-Learning (`/learn`)**: Memindai SDK lokal (Flutter, Kotlin, Python, Go, Rust, Node), mendeteksi API `@Deprecated`, merangkum `CHANGELOG.md`, dan mempelajari jawaban baru dari Anda.

---

## 2. Arsitektur & Struktur Folder

```text
universal-local-assistant/
├── .gitignore
├── README.md
├── backend/
│   ├── server.py               # Flask HTTP server lokal (127.0.0.1:5000)
│   ├── ACCURACY_AND_SELF_LEARNING_FLOW.md  # Dokumentasi teknis alur Accuracy & Self-Learning
│   ├── accuracy/               # Lapisan Akurasi Terukur (Bagian 1)
│   │   ├── retriever.py        # Hybrid Retrieval (Exact Symbol + BM25 + TF-IDF + Fuzzy + RRF)
│   │   ├── grounding.py        # Evidence-Grounded Answering + sitasi versi SDK + sanitasi template
│   │   └── calibration.py      # Kalibrasi Platt Sigmoid + Gerbang ABSTAIN + ECE
│   ├── verification/           # Lapisan Verifikasi Deterministik (Bagian 2)
│   │   ├── code_verifier.py    # Sandbox py_compile / node --check / dart / go / rust / json
│   │   └── fact_verifier.py    # Verifikasi simbol API & deprecated terhadap SDK index SQLite
│   ├── learning/               # True Self-Learning Loop (Bagian 3)
│   │   ├── interaction_log.py  # SQLite learning.db (interactions, pending, eval_history, events)
│   │   ├── feedback.py         # Feedback Capture (up/down/correct/confirm)
│   │   ├── candidate_extractor.py # Ekstraktor kandidat + guard anti self-poisoning
│   │   ├── promotion_gate.py   # Dedupe + Code/Fact Verifier + Regression Gate
│   │   ├── learner.py          # Atomic commit ke KB + re-index + retrain + SDK stale hook
│   │   ├── active_learner.py   # Antrian prioritas "Teach Me" (sering abstain / rating down)
│   │   └── scheduler.py        # Auto re-eval saat SDK berubah & laporan mingguan
│   ├── eval/                   # Evaluasi & Regression Gate (Bagian 4)
│   │   ├── golden_set.json     # 100 kasus uji (20/bahasa: Dart, Python, JS, Go, Rust + abstain)
│   │   ├── metrics.py          # precision@1, recall@k, coverage, abstain, code_pass, hallucination, ECE
│   │   └── regression_gate.py  # Uji shadow KB sebelum promosi (tolak/karantina bila akurasi turun)
│   ├── brain/                  # BrainProvider Abstraction (Bagian 5)
│   │   ├── provider.py         # Interface BrainProvider + default FromScratchProvider
│   │   ├── local_llm_provider.py # Opt-in LocalLLMProvider (Ollama/llama.cpp lokal, default OFF)
│   │   └── registry.py         # Manajemen brain.mode + guard isolasi from_scratch
│   ├── nlp_engine.py           # Klasifikasi intent (TF-IDF + MultinomialNB) & ekstraksi variabel
│   ├── language_detector.py    # Deteksi bahasa (file aktif VS Code + keyword + rapidfuzz)
│   ├── knowledge_base.py       # Loader/searcher/writer knowledge_base.json (version-aware + stale)
│   ├── knowledge_base.json     # Basis pengetahuan lokal + entri self-learned terverifikasi
│   ├── template_engine.py      # Auto-discovery & renderer template Jinja2 lintas bahasa
│   ├── browser_agent.py        # Local Browser Agent + Tech Stack Detector + rekaman .webm
│   ├── coding_agent.py         # Autonomous Coding Agent (workspace scan + safe CLI)
│   ├── structure_scaffolder.py # Generator folder & struktur proyek dari prompt / @file.md
│   ├── local_utilities.py      # Utilitas deterministik instan (matematika, persen, unit, jam)
│   ├── file_inspector.py       # Inspektor file deterministik (hitung baris, struktur, RAG grounding)
│   ├── error_analyzer.py       # Mobile Error Analyzer lokal (Flutter/Dart 3.x & Kotlin/Android)
│   ├── online_docs.py          # Pencari dokumentasi resmi opsional (pub.dev, StackOverflow + cache)
│   ├── local_llm_client.py     # Klien Ollama lokal (teks + multimodal Vision + parser)
│   ├── remote_llm_client.py    # Klien server OpenAI-compatible lokal/LAN (LM Studio/llama.cpp)
│   ├── system_profiler.py      # Profiler CPU/RAM/GPU lintas OS & katalog 6 tier model Ollama adaptif
│   ├── image_analyzer.py       # Analisis visual (Pillow+NumPy) + RapidOCR ONNX lintas OS
│   ├── brain_manager.py        # Memori sesi lokal, media screenshot, & pembersih cache
│   ├── os_navigator.py         # Navigasi folder OS lintas platform & proteksi file sensitif
│   ├── sdk_scanner.py          # Pemindai API SDK lokal & workspace
│   ├── doc_indexer.py          # Pengindeks CHANGELOG/README/docs (SHA-256 + TF-IDF + watchdog)
│   ├── package_scanner.py      # Pemindai cache package lokal (pub-cache, site-packages, dll.)
│   ├── version_tracker.py      # Deteksi perubahan versi SDK & re-index otomatis
│   ├── db_manager.py           # Skema SQLite lokal (backend/data/index.db)
│   ├── task_executor.py        # Eksekutor perintah lokal aman berbasis WHITELIST (shell=False)
│   ├── requirements.txt        # Dependensi Python backend
│   ├── templates/              # Template kode Jinja2 per bahasa (dart, kotlin, python, js, go, rust)
│   ├── data/                   # Data runtime lokal (diabaikan git: index.db, learning.db, brain/)
│   └── tests/
│       └── test_backend.py     # 29 pengujian otomatis end-to-end (termasuk Accuracy & Self-Learning)
└── extension/
    ├── package.json            # Manifest VS Code Extension (Secondary Side Bar & 17 Command)
    ├── tsconfig.json           # Konfigurasi TypeScript
    ├── media/icon.svg          # Ikon panel kanan
    ├── src/
    │   ├── extension.ts        # Registrasi perintah, Flag, Model Picker, Hardware Advisor
    │   ├── sidebarProvider.ts  # Webview panel chat, + Add Context (Files/Gambar), @ mention
    │   ├── changeManager.ts    # Live editor staging, highlight diff hijau, Accept/Reject
    │   ├── apiClient.ts        # HTTP client axios + tipe respons & error handling
    │   └── backendManager.ts   # Start/Stop proses Python backend + Output Channel
    └── webview/
        ├── index.html          # UI panel chat kanan, composer, popover Add Context & @ mention
        ├── script.js           # Logika UI, Compare Mode, & syntax highlighter 100% offline
        └── style.css           # Styling adaptif mengikuti tema warna VS Code
```

---

## 3. Panduan Install Step-by-Step (Linux, Windows, & macOS)

### Prasyarat
Pastikan perangkat lunak berikut sudah terpasang di komputer Anda:
1. **Git** (`git --version`)
2. **Python 3.10 atau lebih baru** (`python3 --version` di Linux/macOS, atau `python --version` di Windows)
3. **Node.js 18+ dan npm** (`node --version && npm --version`)
4. **Visual Studio Code 1.106+** (mendukung Secondary Side Bar di sebelah kanan; pastikan perintah `code --version` bisa dijalankan dari terminal)
5. **Ollama *(Opsional — hanya bila ingin memakai Opsi 2 / Compare Mode)***: Unduh di https://ollama.com

---

### Langkah 1 — Clone Repository

```bash
git clone https://github.com/<username-anda>/<nama-repo-anda>.git
cd <nama-repo-anda>
```

*(Jika folder proyek ada di dalam subfolder `universal-local-assistant`, masuklah ke folder tersebut terlebih dahulu.)*

---

### Langkah 2 — Setup Backend Python (Virtual Environment + Dependensi)

Masuk ke folder `backend`, buat virtual environment `.venv`, lalu install seluruh dependensi (termasuk **RapidOCR ONNX** yang otomatis bekerja offline lintas OS):

**Di Linux / macOS:**
```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
```

**Di Windows (PowerShell):**
```powershell
cd backend
python -m venv .venv
.venv\Scripts\pip.exe install --upgrade pip
.venv\Scripts\pip.exe install -r requirements.txt
```

> **Catatan Lintas OS:** Modul `rapidocr-onnxruntime` pada `requirements.txt` sudah menyertakan model OCR ONNX di dalam `.venv`. Anda **tidak perlu** menginstall `tesseract-ocr` lewat `apt`, `brew`, atau installer Windows terpisah.

---

### Langkah 3 — Verifikasi Backend dengan Pengujian Otomatis

Masih di folder `backend`, jalankan seluruh 14 unit test untuk memastikan backend siap:

**Linux / macOS:**
```bash
.venv/bin/python -m unittest discover -s tests -v
```

**Windows (PowerShell):**
```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Pastikan output di bagian akhir menampilkan:
```text
Ran 14 tests in ...s
OK
```

*(Opsional: tes jalankan server manual dengan `.venv/bin/python server.py`, lalu buka `http://127.0.0.1:5000/health` di browser — harus muncul `"status": "OK"`.)*

---

### Langkah 4 — Build & Package VS Code Extension (`.vsix`)

Buka terminal di folder `extension`:

```bash
cd ../extension
npm install
npm run compile
npm run package
```

Jika berhasil, akan muncul file **`universal-local-assistant-1.0.0.vsix`** di dalam folder `extension/`.

---

### Langkah 5 — Install Extension `.vsix` ke VS Code

Pilih salah satu cara berikut:

**Cara A — Lewat Terminal (Paling Cepat):**
```bash
code --install-extension universal-local-assistant-1.0.0.vsix --force
```

**Cara B — Lewat Menu UI VS Code:**
1. Buka VS Code lalu tekan `Ctrl+Shift+X` (macOS: `Cmd+Shift+X`) untuk membuka tab **Extensions**.
2. Klik ikon titik tiga (`...`) di pojok kanan atas tab Extensions.
3. Pilih **Install from VSIX...**.
4. Pilih file `extension/universal-local-assistant-1.0.0.vsix`.
5. Tekan `Ctrl+Shift+P` → jalankan **`Developer: Reload Window`**.

---

### Langkah 6 — Atur Lokasi Folder Backend di VS Code Settings (Wajib Sekali Saja)

Agar tombol **`Start`** di panel asisten tetap tahu lokasi folder `backend/` meskipun Anda sedang membuka proyek lain (Flutter, Kotlin, Web, dll.):

1. Di VS Code, tekan `Ctrl+,` (macOS: `Cmd+,`) → cari **`universalAssistant.backendDir`**.
2. Isi dengan path absolut folder `backend` di komputer Anda, atau tambahkan ke `settings.json`:

**Contoh Linux / macOS:**
```json
{
  "universalAssistant.backendDir": "/home/username/dwd-ai-assistant/backend",
  "universalAssistant.backendUrl": "http://127.0.0.1:5000",
  "universalAssistant.autoStartBackend": false,
  "universalAssistant.cacheThresholdMb": 200
}
```

**Contoh Windows:**
```json
{
  "universalAssistant.backendDir": "C:\\Users\\Username\\dwd-ai-assistant\\backend",
  "universalAssistant.backendUrl": "http://127.0.0.1:5000",
  "universalAssistant.autoStartBackend": false,
  "universalAssistant.cacheThresholdMb": 200
}
```

> Extension otomatis mendeteksi interpreter `.venv` di dalam `backendDir` (`.venv/bin/python` di Linux/macOS atau `.venv\Scripts\python.exe` di Windows), sehingga Anda tidak perlu mengatur `pythonPath` secara manual.

---

### Langkah 7 (Opsional) — Mengaktifkan Opsi 2 (Hybrid Local Ollama)

Lewati langkah ini jika Anda hanya ingin memakai **Opsi 1 (`Classic Local`)**.

1. **Install Ollama** dari https://ollama.com (di Linux: `curl -fsSL https://ollama.com/install.sh | sh`).
2. Pastikan service Ollama berjalan:
   - Di Linux/macOS/Windows biasanya sudah berjalan otomatis di background pada port `11434`.
   - Cek dengan `ollama list`. Jika muncul error koneksi, jalankan `ollama serve` di terminal terpisah.
   - *(Jika `ollama serve` memunculkan `bind: address already in use`, artinya Ollama **sudah aktif** di background — langsung lanjut ke tahap berikutnya.)*
3. **Unduh Model Sesuai Spek Laptop Anda** (asisten otomatis menyaring & mengunci model yang terlalu berat):

| Tier Hardware | Spesifikasi Laptop / PC | Model yang Disarankan | Perintah Unduh |
| :--- | :--- | :--- | :--- |
| **Tier 0** | CPU-only, RAM < 12 GB | `qwen2.5-coder:0.5b` (~0.4 GB) | `ollama pull qwen2.5-coder:0.5b` |
| **Tier 1** | CPU-only, RAM 12–16 GB | **`qwen2.5-coder:1.5b`** (~1.0 GB) | `ollama pull qwen2.5-coder:1.5b` |
| **Tier 2** | GPU 4–6 GB VRAM / CPU RAM >= 24 GB | **`qwen2.5-coder:3b`** (~1.9 GB) | `ollama pull qwen2.5-coder:3b` |
| **Tier 3** | GPU >= 8 GB VRAM (RTX 3060/4060+) / Mac 16 GB | **`qwen2.5-coder:7b`** (~4.7 GB) | `ollama pull qwen2.5-coder:7b` |
| **Tier 4** | GPU 12–16 GB VRAM / Mac Pro 24–36 GB | **`qwen2.5-coder:14b`** (~9.0 GB) | `ollama pull qwen2.5-coder:14b` |
| **Tier 5** | Workstation >= 24 GB VRAM / Mac 48 GB+ | **`qwen2.5-coder:32b`** (~19.8 GB) | `ollama pull qwen2.5-coder:32b` |

*(Anda juga bisa langsung mengklik tombol model di pojok kanan bawah panel chat — asisten otomatis menawarkan tombol 1-klik download di Terminal VS Code sesuai tier laptop Anda.)*

---

## 4. Cara Menggunakan Sehari-hari

1. **Buka Panel Kanan**: Tekan `Ctrl+Alt+U` (macOS: `Cmd+Alt+U`) atau klik ikon **Universal Assistant** di sisi kanan atas VS Code.
2. **Nyalakan Backend**: Klik tombol **`Start`** di header panel kanan hingga lampu indikator berubah hijau (**Running**).
3. **Sync SDK Lokal (Pertama Kali)**: Klik ikon **Sync** (↻) di header agar asisten memindai SDK lokal (Flutter, Kotlin, Python, Go, Rust, Node) ke `backend/data/index.db`.
4. **Lampirkan Konteks dengan `+` atau `@`**:
   - Klik **`+`** di kiri bawah composer → pilih **`Files`** untuk memasukkan screenshot/gambar atau file kode apa saja.
   - Ketik **`@nama_file`** (atau `@~/Documents/...`) langsung di kotak chat untuk menautkan file workspace maupun folder OS.
   - Tekan **`Ctrl+V`** di kotak input untuk menempel screenshot dari clipboard.
5. **Ganti Mode dengan Flag**:
   - Klik **`Classic`** di kanan bawah untuk berpindah ke **`Ollama`** atau **`Compare`**.
   - Klik **`Offline`** untuk mengaktifkan/mematikan **`Online Docs`**.
   - Saat di mode `Ollama`/`Compare`, klik pill versi model (mis. **`1.5b`** / **`7b`**) untuk memilih model coding sesuai spek laptop.
6. **Review Perubahan Kode di Editor**:
   - Ketika asisten mengusulkan edit file, perubahan langsung ditampilkan di editor utama dengan highlight hijau.
   - Klik **Diff** untuk melihat perbandingan berdampingan, lalu klik **Accept** (simpan permanen) atau **Reject** (kembalikan persis seperti semula).
7. **Kelola Cache & Brain**: Klik ikon **Brain/Cache** di header panel untuk melihat ukuran cache lokal atau menghapus gambar/sesi lama tanpa menghapus `knowledge_base.json`.

---

## 5. Daftar Endpoint Backend & Command Palette VS Code

### Endpoint Backend (`http://127.0.0.1:5000`)
| Method | Endpoint | Fungsi |
| :--- | :--- | :--- |
| `GET` | `/health` | Cek status backend, model NLP, statistik indeks lokal, & cache Brain |
| `POST` | `/chat` | Chat utama (Classic / Hybrid Ollama / Compare + File Inspector + Error Analyzer + OCR + Online Docs) |
| `GET` | `/system/specs` | Inspeksi CPU, RAM, GPU/VRAM, status Ollama, 6-tier catalog (`supported_models` & `locked_models`) |
| `POST` | `/execute` | Jalankan perintah lokal aman berbasis WHITELIST (`shell=False`) |
| `POST` | `/learn` | Tambah pengetahuan baru (Self-Learning) & re-train model NLP |
| `GET` | `/languages` | Daftar bahasa pemrograman yang terdaftar |
| `GET` | `/templates` | Daftar template Jinja2 hasil auto-discovery |
| `POST` | `/generate` | Render template tertentu dengan variabel kustom |
| `POST` | `/sync` | Jalankan Local Knowledge Sync (deteksi versi + scan SDK/package/docs) |
| `POST` | `/sync/pull-remote` | Tarik & gabungkan pengetahuan terverifikasi terbaru hasil GitHub Actions dari `origin/main` secara non-destruktif |
| `GET` | `/versions` | Cek versi SDK terinstall vs versi terakhir diindeks |
| `GET` | `/whatsnew` | Ringkasan changelog, breaking changes, & API `@Deprecated` |
| `GET` / `POST` | `/brain/stats`, `/brain/sessions`, `/brain/clear`, `/brain/record-accept` | Manajemen memori sesi lokal & pembersih cache |
| `GET` / `POST` | `/os/info`, `/os/browse`, `/os/read` | Navigasi folder OS lintas platform & pembacaan file aman |
| `POST` | `/feedback` | Kirim feedback pengguna (`up`, `down`, `correct`, `confirm`) + verifikasi & antrian kandidat |
| `GET` / `POST` | `/eval` | Jalankan evaluasi golden set (100 kasus, 5 bahasa) atau lihat riwayat evaluasi |
| `GET` | `/metrics` | Dashboard metrik akurasi (`precision@1`, `recall@k`, `abstain_accuracy`, `code_pass_rate`, `hallucination_rate`, `ECE`) & tren |
| `POST` | `/promote` | Promosikan kandidat pending melalui `PromotionGate` (dedupe + verifikasi + Regression Gate) atau tolak |
| `GET` | `/pending` | Daftar kandidat pending, kandidat dikarantina, & antrian prioritas Active Learning ("Teach Me") |
| `GET` / `POST` | `/brain-mode` | Cek / ubah mode otak (`from_scratch` default bebas pre-trained vs `local_llm` opt-in) |
| `GET` | `/learning-report` | Laporan berkala "Apa yang Dipelajari", entry stale, & tren pembelajaran |

### Perintah Command Palette VS Code (`Ctrl+Shift+P`)
1. `Universal Assistant: Open Chat Panel` (`Ctrl+Alt+U`)
2. `Universal Assistant: Ask Question`
3. `Universal Assistant: Generate Code Snippet`
4. `Universal Assistant: Run Current File`
5. `Universal Assistant: Create New Project`
6. `Universal Assistant: Start Backend Server`
7. `Universal Assistant: Stop Backend Server`
8. `Universal Assistant: Teach Me Something`
9. `Universal Assistant: Switch Language Context`
10. `Universal Assistant: Sync Knowledge`
11. `Universal Assistant: Show Current SDK Versions`
12. `Universal Assistant: What's New`
13. `Universal Assistant: Manage Brain & Cache`
14. `Universal Assistant: Browse OS Folder / Reference Project`
15. `Universal Assistant: Switch Engine Flag (Classic / Ollama / Compare)`
16. `Universal Assistant: Select Coding Agent Model (Auto by Laptop Specs)`
17. `Universal Assistant: Show Hardware Specs & Model Recommendation`
18. `Universal Assistant: Rate Answer (up/down)`
19. `Universal Assistant: Correct Answer`
20. `Universal Assistant: Confirm Pending Knowledge`
21. `Universal Assistant: Run Evaluation`
22. `Universal Assistant: Show Accuracy Metrics`
23. `Universal Assistant: Show Learning Report`
24. `Universal Assistant: Toggle Brain Mode (from_scratch / local_llm)`
25. `Universal Assistant: Pull Latest Knowledge from GitHub`

---

## 6. Accuracy Engine, True Self-Learning Loop, Continuous GitHub Bot, & Brain Mode

### Belajar Otomatis 24/7 Lintas Semua Bahasa di GitHub (Gratis via GitHub Actions, Tetap Jalan Saat Laptop Mati)
- Workflow [`.github/workflows/continuous-learning.yml`](.github/workflows/continuous-learning.yml) berjalan otomatis **4x sehari setiap 6 jam** (`cron: '0 */6 * * *'`) dengan rotasi topik & halaman otomatis (dan bisa dipicu manual kapan saja di tab **Actions → Continuous Verified Knowledge Learning → Run workflow**).
- Sumber konfigurasi ada di `backend/learning/harvester_sources.json` (tanpa perlu edit kode Python):
  - **Polyglot GitHub Open-Source Discovery (20+ Bahasa + Any-Language Discovery)**: otomatis menemukan proyek open-source berlisensi permisif (`MIT`, `Apache-2.0`, `BSD`, `ISC`, `MPL-2.0`) lintas **semua bahasa pemrograman** (Dart/Flutter, Python, TypeScript, JavaScript, PHP/Laravel, Java/Spring, Kotlin, Swift, Go, Rust, C#, C/C++, Ruby, SQL, Bash, Elixir, Zig, HTML/CSS/Tailwind, Vue, Svelte, dll.) — bahasa baru otomatis didaftarkan ke `knowledge_base.json['languages']`.
  - **Rilis Resmi & 6 Registry**: GitHub Releases 16 framework utama + `pub.dev`, `PyPI`, `npm`, `crates.io`, `Packagist` (PHP), dan `RubyGems` (Ruby).
- **Anti-Poisoning Wajib**: setiap kandidat melewati filter injeksi, dedupe, `CodeVerifier` (cek sintaks/kompilasi sandbox), **`RegressionGate`** (100 kasus `golden_set.json`), serta unit test sebelum di-commit otomatis (atau via Pull Request jika `create_pr=true`).
- **Auto-Pull Aman di Laptop Anda**: jalankan **`Universal Assistant: Pull Latest Knowledge from GitHub`** (atau aktifkan setting `universalAssistant.autoPullKnowledgeOnStart: true`) untuk menarik update dari GitHub dan menggabungkannya secara **non-destruktif** tanpa pernah menimpa entri lokal yang Anda ajarkan sendiri.

### Definisi Jujur "Belajar Sendiri" (True Self-Learning)
Di proyek ini, **"belajar sendiri"** berarti **akumulasi pengetahuan terverifikasi + perbaikan indeks retrieval (BM25/TF-IDF) dan classifier dari feedback pengguna**, **BUKAN** pelatihan ulang bobot neural atau peningkatan kemampuan menalar generatif.
- **Anti Self-Poisoning:** Sistem **tidak pernah** auto-belajar dari output model sendiri yang belum lulus verifikasi dan belum dikonfirmasi pengguna.
- **Knowledge Permanen Terverifikasi:** Setiap koreksi wajib melewati **Code Verifier** (cek kompilasi/sintaks sandbox), **Fact Verifier** (cek simbol & versi SDK aktif), dedupe, dan **Regression Gate** pada `eval/golden_set.json` sebelum boleh ditulis ke `knowledge_base.json`.

### Cara Mengaktifkan / Menonaktifkan `LocalLLMProvider` (Opt-In, Default OFF)
- **Mode Default (`brain.mode = "from_scratch"`):** 100% bebas model pre-trained dan bebas jaringan ke layanan AI. Dijaga oleh guard otomatis (`BrainProviderRegistry.check_from_scratch_isolation()`).
- **Mode Opt-In (`brain.mode = "local_llm"`):** Hanya aktif bila Anda mengaktifkannya secara eksplisit melalui command **`Universal Assistant: Toggle Brain Mode (from_scratch / local_llm)`** atau `POST /brain-mode`:
  ```bash
  # Aktifkan LocalLLMProvider memakai Ollama lokal (offline)
  curl -X POST http://127.0.0.1:5000/brain-mode \
    -H "Content-Type: application/json" \
    -d '{"mode": "local_llm", "backend": "ollama", "model": "qwen2.5-coder:7b", "url": "http://127.0.0.1:11434"}'

  # Atau memakai llama.cpp server lokal (OpenAI-compatible)
  # llama-server -m qwen2.5-coder-7b-instruct-q4_k_m.gguf --host 127.0.0.1 --port 8080
  curl -X POST http://127.0.0.1:5000/brain-mode \
    -H "Content-Type: application/json" \
    -d '{"mode": "local_llm", "backend": "llama_cpp", "model": "qwen2.5-coder-7b-instruct-q4_k_m.gguf", "url": "http://127.0.0.1:8080/v1"}'

  # Kembali ke mode default from_scratch (0 model pre-trained)
  curl -X POST http://127.0.0.1:5000/brain-mode \
    -H "Content-Type: application/json" \
    -d '{"mode": "from_scratch"}'
  ```
- **Trade-off Kualitas vs Aturan:** Mengaktifkan `LocalLLMProvider` berarti Anda memilih memakai **model pre-trained open-weight lokal** (mengubah aturan murni "tanpa AI jadi"). Keuntungannya: penjelasan dan refactoring kode bebas lebih luwes; kekurangannya: butuh RAM/VRAM lebih besar dan tetap lebih lambat dibanding `from_scratch`. Lapisan from-scratch (`HybridRetriever`, `CodeVerifier`, `FactVerifier`, `InteractionLogDB`) tetap bekerja sebagai RAG & verifikator di atasnya. Koneksi ke layanan AI cloud publik tetap diblokir.

### Cara Membaca Metrik Evaluasi (`GET /metrics` & `POST /eval`)
| Metrik | Arti | Target Sehat |
| :--- | :--- | :--- |
| **`precision@1`** | Persentase kasus *in-domain* yang jawabannya tepat pada peringkat teratas (#1) | >= 90% |
| **`recall@k`** | Persentase kasus *in-domain* yang bukti benarnya masuk top-5 retrieval | >= 95% |
| **`coverage`** | Persentase kasus *in-domain* yang dijawab (tidak false-abstain) | >= 90% |
| **`abstain_accuracy`** | Persentase kasus *out-of-domain* (`should_abstain: true`) yang berhasil ditolak dengan jujur | >= 95% |
| **`hallucination_rate`** | Persentase kasus tanpa bukti yang nekat dijawab tanpa abstain | <= 5% (target 0%) |
| **`code_pass_rate`** | Persentase snippet kode teruji yang lolos pengecekan sintaks deterministik (`CodeVerifier`) | 100% |
| **`calibration_error` (ECE)** | Selisih rata-rata antara skor keyakinan terkalibrasi dengan akurasi aktual | < 0.15 |

### Instruksi Uji End-to-End Loop Belajar
Anda dapat memverifikasi ketiga skenario berikut secara otomatis lewat `.venv/bin/python -m unittest discover -s tests -v` (`test_25`–`test_29`) atau manual lewat `curl`:

1. **Skenario (a) — Tanya → Abstain → User Confirm/Correct → Verifikasi → Promote → Tanya Lagi:**
   - Kirim `POST /chat` dengan pertanyaan belum terindeks (`"cara setup koneksi hypermatrixdb lokal di python"`) → respons `abstained: true`, `verified_status: "abstained"`, pesan `"Saya belum punya data terverifikasi untuk ini."`
   - Kirim `POST /feedback` dengan `action: "correct"`, `corrected_answer`, dan `corrected_code` Python valid → tersimpan di `GET /pending` dengan `verification_status: "passed"`.
   - Kirim `POST /promote` dengan `candidate_id` → lulus `CodeVerifier` + `FactVerifier` + `RegressionGate` → masuk `knowledge_base.json` + re-index otomatis.
   - Ulangi `POST /chat` dengan pertanyaan yang sama → kini dijawab akurat (`abstained: false`, `verified_status: "verified"`) disertai sitasi sumber terverifikasi.
2. **Skenario (b) — Batch Belajar Buruk → Regression Gate Menolak / Karantina → Laporan:**
   - Kandidat dengan kode rusak sintaks ditolak oleh `CodeVerifier` saat `/promote` dan tidak masuk KB produksi.
   - Batch kandidat yang membajak atau menurunkan `precision@1` / menaikkan `hallucination_rate` pada `eval/golden_set.json` ditolak & dikarantina oleh `RegressionGate` lengkap dengan laporan delta metrik di `GET /learning-report`.
3. **Skenario (c) — Versi SDK Naik → Entry Stale Ditandai → Re-Index → Eval Ulang:**
   - Jalankan `POST /sync` setelah versi SDK lokal naik (mis. Flutter `3.19.0 → 3.24.0`).
   - Entry dengan `max_sdk_version` lebih rendah otomatis ditandai `stale: true`, indeks `HybridRetriever` dibangun ulang, dan evaluasi ulang otomatis tercatat di `eval_history` serta tampil di `GET /learning-report`.

---

## 7. Menambah Bahasa & Template Baru (Tanpa Ubah Kode Python)

1. Tambahkan metadata bahasa di objek `"languages"` pada `backend/knowledge_base.json`.
2. Buat file template baru di `backend/templates/<bahasa>/nama_template.j2` dengan header `{# description: ... #}`.
3. Tambahkan entri pengetahuan baru di `"entries"` pada `backend/knowledge_base.json` (atau lewat fitur **Ajari Bot** / **Correct Answer**).
4. Klik tombol **Sync** — bahasa, template, dan classifier otomatis aktif.

---

## 8. Keamanan & Realistic Expectations

### Keamanan Bawaan
- **Task Executor (`task_executor.py`)**: Selalu memakai `subprocess.run(..., shell=False)`, menolak operator shell (`;`, `&&`, `|`, `$()`, dll.) dan perintah destruktif (`rm`, `sudo`, `dd`, `chmod`, `curl`, dll.), serta mencatat semua eksekusi ke `backend/data/execution.log`.
- **Code Verifier Sandbox (`verification/code_verifier.py`)**: Setiap verifikasi kode dijalankan pada `TemporaryDirectory` terpisah dengan timeout ketat (<= 10 detik) dan `shell=False`.
- **Proteksi File Sensitif**: File kredensial (`.env`, `.env.*`, `id_rsa`, `id_ed25519`, `*.pem`, `*.key`, `*.p12`) otomatis diblokir agar tidak terbaca atau terlampir ke chat.
- **Privasi Data Lokal**: Dalam mode default `from_scratch` + `Offline`, **0% data dikirim ke internet** dan **0% panggilan ke model pre-trained**.

### Realistic Expectations

> "Sistem ini meningkatkan CAKUPAN dan PRESISI seiring pemakaian melalui akumulasi pengetahuan terverifikasi, bukan meningkatkan kemampuan menalar generatif. Dalam mode from-scratch, kualitas dibatasi oleh data yang terindex; untuk mendekati kualitas LLM pada tugas coding, aktifkan LocalLLMProvider (opt-in, model open-weight lokal). Tidak ada mode yang menyamai model frontier secara umum."

- **Mode `from_scratch` (Default)**: Unggul pada presisi tinggi di dalam domain yang terindeks, kecepatan (< 100 ms), gerbang **ABSTAIN** jujur saat bukti kurang, verifikasi kode/fakta SDK, dan kepatuhan penuh terhadap aturan tanpa model pre-trained. Tidak dapat menyamai penalaran terbuka LLM frontier untuk masalah di luar data terindeks.
- **Mode `local_llm` (`LocalLLMProvider`, Opt-In)**: Memakai model open-weight lokal (Ollama / llama.cpp) di atas bukti terindeks yang sama. Kualitas & kecepatan sangat bergantung pada ukuran model serta hardware lokal Anda (CPU-only nyaman di `1.5b`–`3b`; untuk `7b`–`32b` disarankan GPU >= 8–24 GB VRAM atau Apple Silicon >= 16–48 GB).

---

## 8. Troubleshooting Cepat

- **"Server backend sedang tidak berjalan"**: Pastikan `universalAssistant.backendDir` di Settings VS Code sudah mengarah ke folder `backend/`, lalu klik **`Start`**.
- **Port `5000` bentrok dengan aplikasi lain**: Jalankan backend dengan `ULA_PORT=5055 .venv/bin/python server.py` lalu ubah `universalAssistant.backendUrl` ke `http://127.0.0.1:5055`.
- **`ollama serve` menampilkan `bind: address already in use`**: Itu berarti daemon Ollama **sudah berjalan di background** — Anda tidak perlu menjalankan `ollama serve` lagi, cukup langsung `ollama pull <model>`.
- **Melihat log backend secara live**: Tekan `Ctrl+Shift+U` di VS Code → pilih tab Output → channel **`Universal Assistant`**.
