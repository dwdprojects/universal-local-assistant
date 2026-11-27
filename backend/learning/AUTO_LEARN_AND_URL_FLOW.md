# Alur Auto-Escalation, URL Learner, & Active Learning Export (`backend/learning/`)

Dokumen ini menjelaskan bagaimana asisten menjawab topik baru apa pun tanpa jalan buntu (*zero-dead-end*), mempelajari dokumentasi langsung dari URL publik ke Knowledge Base offline, serta menghubungkan pertanyaan `Abstained` dengan siklus Continuous Learning GitHub Actions.

## 1. File yang Terlibat
- [url_learner.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/learning/url_learner.py) — deteksi perintah belajar dari URL (`pelajari link https://...`), validasi keamanan SSRF, scraping aman via `OnlineDocsFetcher`, dan penyimpanan ke shard `backend/knowledge/<lang>.jsonl`.
- [active_learner.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/learning/active_learner.py) — penyusunan antrean prioritas pertanyaan `abstained` / thumbs-down dan ekspor atomic ke `backend/eval/active_learning_topics.json`.
- [chat_llm_finalizer.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/services/chat_llm_finalizer.py) — eskalasi otomatis mode `Auto AI` ke Ollama lokal saat KB `Abstained`, flag `can_save_to_kb`, dan pemicu otomatis `export_active_topics()`.
- [learning_sync_routes.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/routes/learning_sync_routes.py) — endpoint `POST /learn/url` dan `POST /active-learning/export`.

## 2. Alur Kerja Langkah demi Langkah

### A. Mode `Auto AI` Zero-Dead-End Escalation
1. Pertanyaan cepat deterministik (`_AUTO_FAST_INTENTS`: kalkulator, sapaan, navigasi OS, inspeksi/edit file, status belajar, `learn_url`) langsung dijawab lokal `< 50 ms` tanpa menyentuh LLM.
2. Pertanyaan coding yang memiliki bukti kuat di KB/SDK lokal dijawab instan oleh `FromScratchProvider` (mode `from_scratch` default tetap terisolasi).
3. Bila di mode **`auto`** KB lokal mengembalikan `abstained=True` (topik baru yang belum ada di JSON/JSONL), `chat_llm_finalizer.py` **otomatis mengeskalasi ke Ollama lokal** (`qwen2.5-coder:3b` / `1.5b`) beserta konteks RAG (SDK, file aktif, dan Web Search bila aktif).
4. Bila mode **`classic`** dipilih secara eksplisit, Ollama **tidak pernah dipanggil** (100% deterministik `from_scratch`).

### B. Pembelajaran Langsung dari URL (`url_learner.py`)
1. User mengetik perintah alami di chat (contoh: `pelajari link https://kmp.jetbrains.com/?android=true&ios=true&iosui=compose&includeTests=true`) atau memanggil `POST /learn/url`.
2. `is_safe_public_http_url()` memverifikasi skema `http/https` serta menolak `localhost`, IP privat (`10.x`, `192.168.x`), dan IP metadata cloud (`169.254.169.254`) untuk mencegah SSRF.
3. `online_docs.scrape_page()` mengambil judul, `<meta name="description">`/`og:description` (penting untuk situs SPA), dan teks utama secara aman. Bila halaman diblokir CAPTCHA/anti-bot, proses berhenti jujur tanpa bypass.
4. Bahasa pemrograman dideteksi otomatis menggunakan `LanguageDetector` + `expand_query_acronyms()`, lalu entri disimpan via `kb.add_entry(...)` (otomatis masuk shard `backend/knowledge/<lang>.jsonl`), diikuti `retriever.rebuild()` dan `nlp.train()`.

### C. Tombol 1-Klik `Simpan ke KB` & Active Learning Export
1. Setiap jawaban sukses yang berasal dari **Web Search** atau **Local LLM (`Ollama`)** diberi flag `can_save_to_kb: true`, sehingga UI chat menampilkan tombol **Simpan ke KB** (memanggil `POST /learn`).
2. Setiap kali interaksi berakhir `abstained=True` atau diberi rating `down`, `ActiveLearner.export_active_topics()` mengekspor daftar topik bersih (bebas path lokal & kredensial, dengan akronim diperluas) secara atomic ke `eval/active_learning_topics.json` agar diprioritaskan oleh `OpenSourceKnowledgeHarvester.harvest_active_learning_topics()` di GitHub Actions.

## 3. Contoh Input & Output
- **Input Chat**: `apakah tau tentang KMP di kotlin ?`
  - **Ekspansi**: `KMP` → `kotlin multiplatform`
  - **Hasil Offline (`Classic`)**: `verified`, memaparkan arsitektur `commonMain`/`androidMain`/`iosMain`, `expect`/`actual`, Compose Multiplatform, dan tautan resmi `https://kmp.jetbrains.com/?android=true&ios=true&iosui=compose&includeTests=true`.
- **Input Chat**: `pelajari link https://kotlinlang.org/docs/multiplatform.html`
  - **Hasil**: Tersimpan di `backend/knowledge/kotlin.jsonl`, indeks BM25/TF-IDF langsung diperbarui, dapat dijawab 100% offline setelahnya.

## 4. Edge Cases & Keamanan
- **Isolasi `from_scratch`**: Mode `classic` dan `GET /brain-mode` default tidak memuat library ML pre-trained apa pun.
- **Anti-SSRF & Anti-CAPTCHA**: URL internal/privat langsung ditolak (`400`), halaman CAPTCHA ditolak (`403`) tanpa percobaan bypass.
- **Isolasi Test**: Pada test yang mengirim `db_path` sementara ke `create_app()`, `topics_export_path` diarahkan ke folder sementara tersebut agar file produksi `backend/eval/active_learning_topics.json` tidak tercemar.

