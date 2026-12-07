# Arsitektur Retrieval & Retensi Disk (`backend/accuracy/` & Storage)

Dokumen ini menjelaskan cara kerja mesin pencarian hibrida (`HybridRetriever`), perlindungan thread-safety saat rebuild model, serta mekanisme retensi disk & rotasi log agar asisten tetap cepat dan ringan untuk pemakaian jangka panjang.

## 1. Hybrid Retrieval 2-Tahap (`backend/accuracy/retriever.py`)

### Alur Kerja
- **Fast-Path Pengenalan Bahasa Umum (`backend/accuracy/language_overview.py`)**: pertanyaan umum seperti `"jelasin tentang go"`, `"apa itu rust"`, atau `"seputar python"` langsung dirangkum dari manifest bahasa + seluruh entri & library terverifikasi di shard `knowledge/<lang>.jsonl` (tetap mengembalikan `Abstained` untuk bahasa fiktif yang tidak terdaftar).
0. **Stage -1 — Developer Acronym Expansion (`backend/accuracy/query_expansion.py`)**
   - Sebelum pencarian dijalankan, `expand_query_acronyms()` memperluas singkatan teknis umum secara deterministik (mis. `KMP` → `kotlin multiplatform`, `CMP` → `compose multiplatform`, `ORM`, `SSR`, `JWT`, `gRPC`, `MVVM`, `SOLID`, `K8s`, dll.) tanpa model pre-trained.
   - **Guard preposisi Bahasa Indonesia**: kata pendek `"di"` (seperti `"di kotlin"`, `"di flutter"`) **tidak** diekspansi menjadi `"dependency injection"` kecuali ditulis kapital `DI` atau terdapat konteks `dependency/inject/koin/hilt/get_it`.
   - **Anti-halusinasi OOV tetap terjaga**: guard `unknown_entities` mengevaluasi token topik asli dan menerima kecocokan dari sinonim ekspansi, sehingga istilah asing fiktif tetap jujur `Abstained`.
   - Fungsi `expand_search_query_for_web()` juga dipakai oleh [online_docs.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/online_docs.py) agar pencarian web untuk `"KMP di kotlin"` mengarah ke **Kotlin Multiplatform**, bukan algoritma *Knuth-Morris-Pratt*.
1. **Stage 0 — Exact Symbol Lookup (`_query_exact_symbols`)**
   - Mencari nama simbol persis (*case-insensitive*) di tabel `symbols` SQLite hasil `Local Knowledge Sync` (otoritas tertinggi `1.25x`).
2. **Stage 1 — Fast Candidate Recall (`_BM25Index` Native Rust PyO3 + Sparse TF-IDF)**
   - `_BM25Index` menggunakan **Inverted Posting List** (`term -> [(doc_idx, tf)]`) sehingga kompleksitas query hanya proporsional terhadap dokumen yang benar-benar memuat kata kunci (`O(sum(df))`), bukan memindai seluruh korpus.
   - Secara otomatis mendelegasikan `fit()` dan `score_*()` ke akselerator native Rust **`ula_rust_core.RustBM25Index`** ([bm25.rs](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/rust_core/src/bm25.rs), melepas GIL Python) melalui [native_bridge.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/native_bridge.py), dan otomatis jatuh ke implementasi pure-Python identik bila modul Rust belum di-compile.
   - `TfidfVectorizer` menghitung *cosine similarity* sparse tervektorisasi pada seluruh korpus.
   - Bila total dokumen `> candidate_pool_size` (default `120`), sistem mengambil gabungan top-60 BM25 + top-60 TF-IDF.
   - **Safety-net typo**: jika recall exact/sparse menghasilkan `< 20` kandidat (misalnya query banyak salah ketik), sistem menambahkan kandidat berbahasa sama hingga batas pool agar fuzzy tetap menangkap typo.
3. **Stage 2 — Fuzzy + RRF Rerank & Soft Active-File Language Tie-Breaker**
   - `rapidfuzz`, guard *out-of-domain / OOV*, pengecekan kesesuaian versi SDK (`min_sdk_version`/`max_sdk_version`), dan *Reciprocal Rank Fusion (RRF, k=60)* hanya dijalankan pada kandidat Stage 1 — bukan seluruh ribuan entri.
   - **Soft Tie-Breaker Bahasa Tab Aktif (`language_source`)**: ketika bahasa terdeteksi hanya sebagai *fallback* pasif dari tab editor (`active_file`, `brain_memory`, atau `default`) dan bukan disebut eksplisit di pertanyaan user, entri lintas bahasa dari hasil belajar GitHub Actions yang memiliki kecocokan konten kuat (`content_sc >= 0.42`) hanya mendapat pengali ringan `0.86x` (bukan penalti keras `0.35x`). Contoh: saat tab `generated_dart.dart` terbuka, pertanyaan `"apa itu Fetch API"` atau `"cara menggunakan perintah nginx"` di mode `Classic Local` tetap terjawab instan (`< 80 ms`, `Verified`) tanpa terblokir penalti bahasa Dart.
4. **Indeks Dokumen SQLite Tanpa Batas 400**
   - `HybridRetriever.rebuild()` memuat dokumen terbaru hingga `max_indexed_docs=5000` (`ORDER BY updated_at DESC LIMIT ?`), menggantikan batas lama `LIMIT 400`.

### Thread-Safety (`RLock` + Atomic Swap)
- `HybridRetriever` ([retriever.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/accuracy/retriever.py)) dan `NLPEngine` ([nlp_engine.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/nlp_engine.py)) membangun indeks/pipeline baru di variabel lokal terlebih dahulu, lalu menukarnya secara **atomic** di bawah `threading.RLock()`.
- Request `/chat` paralel membaca snapshot konsisten sehingga tidak pernah bentrok saat `/sync` atau `/promote` melakukan rebuild.

## 2. Retensi Disk, Rotasi Log, & WAL Checkpoint

| Komponen | File | Aturan Retensi / Proteksi |
|---|---|---|
| Log Eksekusi | [task_executor.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/task_executor.py) | `RotatingFileHandler` (maks **5 MB**, `backupCount=3`) — maksimal ~20 MB total. |
| Interaction Log | [interaction_log.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/learning/interaction_log.py) | `prune_old_records()`: simpan maks 5.000 interaksi / 90 hari, 2.000 event, 200 eval; **melindungi** interaksi ber-feedback & kandidat aktif (`pending`/`quarantined`). |
| SQLite WAL | [db_manager.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/db_manager.py), [local_pc_indexer.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/local_pc_indexer.py) | `PRAGMA wal_checkpoint(TRUNCATE)` otomatis setelah bulk insert / PC scan & maintenance. |
| Web Cache | [online_docs.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/online_docs.py) | File kedaluwarsa (> 24 jam) dihapus saat terbaca + `prune_expired_cache(max_files=300)` tiap 25 penulisan. |
| Brain & Artifak | [brain_manager.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/brain_manager.py) | `get_cache_stats()` & `clear_cache()` mencakup `browser_recordings/` & `html_artifacts/`; `auto_prune()` membatasi sesi (50 / 60 hari), rekaman (25), dan artifak HTML (50). |

## 3. Contoh Pemakaian Maintenance
- Otomatis berjalan ringan (non-blocking di background thread) saat server lokal dijalankan.
- Dapat dipicu manual lewat endpoint `POST /brain/maintenance` (mengembalikan ringkasan jumlah file/baris yang dipangkas & status WAL checkpoint).

