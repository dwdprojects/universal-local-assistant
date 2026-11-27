# Accuracy Engine, Verification Layer, True Self-Learning Loop, & BrainProvider Flow

Dokumen ini menjelaskan arsitektur, alur data langkah demi langkah, contoh konkret, serta edge case untuk modul-modul baru di dalam `backend/` yang ditambahkan untuk meningkatkan **akurasi terukur dalam domain terindeks** dan membangun **loop pembelajaran terverifikasi** secara jujur.

> **Prinsip Kejujuran Teknis:** Sistem ini meningkatkan **CAKUPAN** dan **PRESISI** seiring pemakaian melalui akumulasi pengetahuan terverifikasi + pembaruan indeks/classifier — bukan meningkatkan kemampuan menalar generatif seperti frontier LLM.

---

## 1. Pemetaan Modul & Tanggung Jawab Per File

### A. `backend/accuracy/` — Lapisan Retrieval, Grounding, & Kalibrasi
- `accuracy/retriever.py` (`HybridRetriever`):
  - Menggabungkan 4 sinyal lokal 100% from-scratch: **Exact SDK Symbol Lookup** (SQLite `symbols`), **Okapi BM25** (normalisasi absolut berbasis token topik agar kata bahasa tunggal seperti `"nodejs"` tidak menggelembung ke `1.0`), **TF-IDF Cosine Similarity**, dan **Fuzzy Token Match** (`rapidfuzz`).
  - Melakukan **Reciprocal Rank Fusion (RRF, k=60)** lalu rerank berdasarkan:
    1. **Otoritas sumber**: `sdk_symbol (1.25)` > `sdk_doc (1.15)` > `package_doc (1.10)` > `verified_kb (1.06)` > `user_kb (1.00)`.
    2. **Kesesuaian versi SDK**: mengecek `min_sdk_version` & `max_sdk_version` terhadap versi SDK aktif (`is_version_compatible`); menurunkan skor & menandai `version_stale=True` jika entry usang.
    3. **Guard entitas asing (OOV)**: jika query menyebut simbol/library asing yang belum pernah terindeks (`df == 0`) dan cakupan token topik rendah, skor konten diredam drastis agar gerbang ABSTAIN bekerja.
- `accuracy/grounding.py` (`EvidenceGrounder`):
  - Menyusun jawaban **hanya** dari bukti teratas hasil `HybridRetriever` lengkap dengan sitasi eksplisit `[Sumber: ... | SDK v...]`.
  - Merender kode melalui `TemplateEngine` dengan sanitasi variabel regex aman (`_SAFE_IDENT_RE`), bukan generasi bebas.
- `accuracy/calibration.py` (`ConfidenceCalibrator`):
  - Memetakan skor mentah retrieval ke probabilitas terkalibrasi melalui **Platt Sigmoid** (`fit()` via gradient descent 1D, disimpan di `data/calibration.json`).
  - Menjalankan **Gerbang ABSTAIN**: bila bukti kurang (`evidence_count == 0`, `content_score < 0.20`, atau `calibrated_confidence < 0.48`), mengembalikan `abstain=True` dengan pesan `"Saya belum punya data terverifikasi untuk ini."` dan menawarkan mode koreksi/ajari bot.

### B. `backend/verification/` — Verifikasi Deterministik Kode & Fakta SDK
- `verification/code_verifier.py` (`CodeVerifier`):
  - Menjalankan pengecekan sintaks deterministik di dalam `TemporaryDirectory` terisolasi (`shell=False`, timeout <= 10 detik, whitelist binary per bahasa):
    - `python`: `python -m py_compile`
    - `javascript`: `node --check`
    - `typescript`: `tsc --noEmit` (bila tersedia)
    - `dart`: `dart analyze` (bila tersedia)
    - `go`: `gofmt -e` / `go vet`
    - `rust`: `rustc --edition 2021 --crate-type lib`
    - `json`: `json.loads` murni Python
  - Mengembalikan status `passed`, `failed`, atau `not_testable` beserta log eksekusi.
- `verification/fact_verifier.py` (`FactVerifier`):
  - Mengekstrak simbol API dalam backtick dan deklarasi class/tipe dari jawaban/kode lalu mencocokkannya dengan tabel `symbols` & `sdk_versions` SQLite.
  - Melaporkan `verified_symbols`, `deprecated_symbols` (beserta saran penggantinya), serta `version_issues`.

### C. `backend/eval/` — Evaluasi Terukur & Regression Gate
- `eval/golden_set.json`:
  - 100 kasus uji terstruktur (20 per bahasa: Dart, Python, JavaScript, Go, Rust), terdiri dari 80 kasus *in-domain* dan 20 kasus *out-of-domain* (`should_abstain: true`).
- `eval/metrics.py` (`EvaluationRunner`):
  - Menghitung `precision_at_1`, `recall_at_k`, `coverage`, `abstention_rate`, `abstain_accuracy`, `code_pass_rate`, `hallucination_rate`, dan `calibration_error` (ECE) beserta rincian per bahasa.
- `eval/regression_gate.py` (`RegressionGate`):
  - Sebelum kandidat belajar baru masuk ke `knowledge_base.json` produksi, membuat **shadow copy sementara** dari KB + `HybridRetriever`, lalu membandingkan skor evaluasi *baseline* vs *candidate*.
  - Menolak & mengkarantina batch jika `precision_at_1`, `recall_at_k`, atau `code_pass_rate` turun melebihi toleransi, atau `hallucination_rate` naik.

### D. `backend/learning/` — True Self-Learning Loop
- `learning/interaction_log.py` (`InteractionLogDB`, `data/learning.db`):
  - Skema SQLite dengan 4 tabel: `interactions`, `pending_candidates`, `eval_history`, dan `learning_events`.
- `learning/feedback.py` (`FeedbackManager`):
  - Menangani `POST /feedback` (`up`, `down`, `correct`, `confirm`), mencatat rating pada `interactions`, memvalidasi kode via `CodeVerifier`, dan mengirim kandidat valid ke `pending_candidates` (atau langsung ke `PromotionGate` bila `auto_promote=true`).
- `learning/candidate_extractor.py` (`CandidateExtractor`):
  - Membentuk struktur kandidat entry (`question_examples`, `keywords`, `answer`, `code_snippet`, `min/max_sdk_version`).
  - **Guard Anti Self-Poisoning**: menolak otomatis (`blocked_self_poisoning=True`) setiap output milik model sendiri yang belum terverifikasi (`verified_passed=False`) dan belum dikonfirmasi eksplisit oleh pengguna.
- `learning/promotion_gate.py` (`PromotionGate`):
  - 4 tahap wajib sebelum promosi: (1) Dedupe kemiripan (`rapidfuzz` >= 88%), (2) `CodeVerifier` wajib tidak `failed`, (3) `FactVerifier` tidak melanggar versi SDK aktif, (4) `RegressionGate` lulus pada `golden_set.json`.
- `learning/learner.py` (`SelfLearner`):
  - Menulis entry terverifikasi ke `knowledge_base.json` secara atomic, memanggil `HybridRetriever.rebuild()` + `NLPEngine.train()`, serta menyediakan `mark_stale_on_sdk_change()` yang dipanggil otomatis dari `/sync`.
- `learning/active_learner.py` (`ActiveLearner`):
  - Memprioritaskan query yang sering abstain, confidence rendah, atau mendapat rating `down` menjadi antrian **"Teach Me"**.
- `learning/scheduler.py` (`LearningScheduler`):
  - Mengorkestrasi `run_evaluation()`, `on_sdk_versions_changed()`, dan `generate_learning_report(days=7)`.

### E. `backend/brain/` — BrainProvider Abstraction & Isolation Guard
- `brain/provider.py` (`BrainProvider`, `FromScratchProvider`):
  - Antarmuka seragam `answer(query, context, evidence) -> BrainAnswer`.
  - Default **`FromScratchProvider`** hanya memakai `EvidenceGrounder` + `ConfidenceCalibrator` + `CodeVerifier` + `FactVerifier` (0 pre-trained model, 0 jaringan AI).
- `brain/local_llm_provider.py` (`LocalLLMProvider` — **OPT-IN, DEFAULT OFF**):
  - Hanya di-import secara lazy saat `brain.mode = "local_llm"`.
  - Hanya menerima URL localhost/LAN (Ollama / llama.cpp); menolak host cloud AI publik (`is_local_or_lan_url`).
  - Tetap berjalan di atas bukti `HybridRetriever` dan memverifikasi hasilnya melalui `CodeVerifier` + `FactVerifier`.
- `brain/registry.py` (`BrainProviderRegistry`):
  - Menyimpan konfigurasi di `data/brain_mode.json` (default `"from_scratch"`).
  - Menyediakan `check_from_scratch_isolation()` yang memverifikasi tidak ada library pre-trained (`transformers`, `torch`, `llama_cpp`, `openai`, dll.) di `sys.modules` saat mode `from_scratch`.

### F. `backend/snippet_editor.py` — Deterministic Local Snippet & File Direct Editor
- `is_edit_selection_request(message)`: Membedakan perintah edit (`ubah`, `ganti`, `replace`, `hapus`, `edit`, `perbaiki`) dari pertanyaan penjelasan (`berfungsi untuk apa`, `jelaskan`) agar potongan kode terpilih (`Ctrl+L`, mis. `index.html#L28-31`) tidak salah diarahkan ke `explain_selection`.
- `try_edit_selected_snippets()` & `try_edit_file_content()`:
  - Mendukung pola `ubah/ganti/replace <LAMA> menjadi/jadi/ke/with <BARU>`, `hapus <TARGET>`, serta ubah tag HTML (`h1`, `p`, `pre`, `button`, dll.) & properti CSS (`color`, `background`, `padding`, dll.).
  - Menggunakan pencocokan 3 lapis: **Exact** → **Case-insensitive** → **Fuzzy (`rapidfuzz` >= 75%)** untuk mentoleransi typo kecil seperti `Memuat try.josn...` → `Memuat try.json...`.
- `splice_snippet_into_file()`: Menyisipkan hasil edit tepat pada baris `startLine..endLine` file asli di disk (dengan proteksi file sensitif) sehingga VS Code langsung menampilkan kartu **MODIFIED Diff + Accept/Reject** tanpa menimpa baris lain di file.

### G. Continuous Learning 24/7 via GitHub Actions & Kontinuitas Multi-Giliran
- `accuracy/context_resolver.py` (`ConversationContextResolver`): Mendeteksi pertanyaan lanjutan (`lanjutkan`, `tambahkan`, `ubah jadi ...`, `bagian itu`, `yang tadi`) dan memperkaya query retrieval + konteks RAG dari memori sesi `BrainManager` (termasuk `last_code_excerpt`) agar percakapan multi-giliran tetap koheren (*nyambung*).
- `learning/harvester_sources.json` & `learning/web_harvester.py` (`OpenSourceKnowledgeHarvester`): Konfigurasi polyglot dinamis (tanpa edit Python) untuk memanen pola kode dari 20+ bahasa + penemuan otomatis *any-language* di repositori GitHub Open-Source berlisensi permisif (`MIT`, `Apache-2.0`, `BSD`, `ISC`, `MPL-2.0`) dengan rotasi halaman & slice otomatis setiap 6 jam, 16 rilis GitHub resmi, serta 6 registry resmi (`pub.dev`, `PyPI`, `npm`, `crates.io`, `Packagist`, `RubyGems`). Dilengkapi filter anti prompt-injection & kode berbahaya.
- `learning/ci_continuous_learn.py` & `.github/workflows/continuous-learning.yml`: Dijalankan gratis oleh GitHub Actions 4x sehari (`0 */6 * * *`, atau manual lewat *Run workflow*) walau laptop mati. Otomatis mendaftarkan bahasa pemrograman baru ke `knowledge_base.json['languages']`, serta memverifikasi setiap kandidat lewat dedupe + `CodeVerifier` + `RegressionGate` (100 kasus golden set) + unit tests sebelum di-commit secara **sharded per bahasa** ke `backend/knowledge/<lang>.jsonl` (format JSONL, 1 entri per baris), manifest `knowledge_base.json` (tetap ringkas!), dan `eval/learning_history.json`.
- **Arsitektur Penyimpanan Sharded + Canonical Upsert (`knowledge_base.py`)**: `knowledge_base.json` hanya menyimpan konfigurasi inti (`languages`, `topics`, `intent_seeds`) dan entri kurasi inti/`self_learned` milik user, sedangkan seluruh hasil belajar otomatis (`oss_*`, `official_*`) dipisah otomatis per bahasa ke `backend/knowledge/<lang>.jsonl`. Update versi library/rilis resmi (`fastapi`, `flutter_bloc`, `next.js`, dll.) diperbarui **in-place** via `canonical_entry_key()` (tidak menumpuk versi lama), disertai batas retensi aman `max_sharded_per_language=200` (entri inti & `self_learned` user tidak pernah dihapus) serta pre-filter sparse TF-IDF agar pencarian tetap `< 20 ms` di skala ribuan entri.
- `learning/remote_sync.py` (`RemoteKnowledgeSyncer` → `POST /sync/pull-remote`): Menarik manifest `knowledge_base.json` beserta seluruh shard `backend/knowledge/*.jsonl` terbaru dari `origin/main` via `git fetch` + `git ls-tree` + `git show` lalu menggabungkannya secara **non-destruktif** (tidak pernah menimpa entri `self_learned` lokal milik user dan bebas konflik merge!).

---

## 2. Alur Langkah Demi Langkah

### Alur A — Menjawab Pertanyaan (`POST /chat`)
1. Request melewati router deterministik lokal (matematika lokal, OS navigator, browser agent, coding agent, file scaffolder/creator, selected snippet, error analyzer, file inspector).
2. Untuk pertanyaan pengetahuan coding umum, `HybridRetriever.retrieve()` mencari bukti lintas KB + indeks SDK/docs lokal.
3. `BrainProviderRegistry.get_active_provider()` memilih `FromScratchProvider` (default) atau `LocalLLMProvider` (hanya bila user opt-in).
4. `EvidenceGrounder` menyusun jawaban + sitasi, `ConfidenceCalibrator.decide()` mengevaluasi ambang abstain, lalu `CodeVerifier` + `FactVerifier` memverifikasi snippet dan simbol API.
5. Interaksi dicatat ke `data/learning.db` (`interactions`), dan `interaction_id`, `verified_status` (`verified`/`unverified`/`abstained`), serta `confidence` dikembalikan ke UI.

### Alur B — Loop Belajar Terverifikasi (`abstain -> correct -> verify -> promote`)
1. User bertanya topik baru (mis. `"cara koneksi hypermatrixdb lokal di python"`). Sistem **ABSTAIN** (`verified_status="abstained"`).
2. User mengirim koreksi melalui UI (`Koreksi / Confirm`) atau `POST /feedback` dengan `action="correct"`, jawaban benar, dan kode Python valid.
3. `CandidateExtractor` memvalidasi guard anti self-poisoning; `CodeVerifier` menjalankan `python -m py_compile` pada snippet; kandidat masuk `pending_candidates`.
4. Saat user klik Confirm (`POST /promote`), `PromotionGate` menjalankan dedupe + `CodeVerifier` + `FactVerifier` + `RegressionGate` pada shadow KB.
5. Jika lulus: entry ditulis ke `knowledge_base.json` (`verified=True`), `HybridRetriever.rebuild()` & `NLPEngine.train()` dijalankan. Pertanyaan yang sama kini dijawab akurat dengan status `verified` dan sitasi sumber.

### Alur C — Kenaikan Versi SDK (`POST /sync`)
1. `version_tracker.sync()` mendeteksi versi SDK berubah (mis. Dart/Flutter `3.19.0 -> 3.24.0`).
2. `server.py` memanggil `learning_scheduler.on_sdk_versions_changed(...)`.
3. `kb.mark_stale_for_sdk_version()` menandai semua entry dengan `max_sdk_version < 3.24.0` sebagai `stale=True`.
4. `HybridRetriever.rebuild()` & `NLPEngine.train()` dijalankan ulang, lalu `run_evaluation()` menyimpan skor evaluasi terbaru ke `eval_history`.

---

## 3. Contoh Konkret Input/Output

- **Abstain jujur (out-of-domain):**
  - Input: `POST /chat {"message": "cara memakai crate QuantumTachyon99 di rust"}`
  - Output: `{"status": "needs_clarification", "abstained": true, "verified_status": "abstained", "answer": "Saya belum punya data terverifikasi untuk ini..."}`
- **Hasil evaluasi golden set (100 kasus, 5 bahasa):**
  - Input: `POST /eval {}`
  - Output: `{"precision_at_1": 1.0, "recall_at_k": 1.0, "abstain_accuracy": 1.0, "hallucination_rate": 0.0, "code_pass_rate": 1.0, "calibration_error": 0.0579}`

---

## 4. Edge Cases & Catatan Penting

- **Anti Self-Poisoning:** Menekan tombol `👍` (`action="up"`) pada jawaban model yang tidak memiliki kode terverifikasi atau belum dikonfirmasi eksplisit oleh user akan **diblokir** dari pembuatan kandidat permanen (`blocked_self_poisoning=True`).
- **Compiler Tidak Terpasang:** Jika compiler bahasa tertentu (mis. `rustc` atau `dart`) tidak tersedia di mesin user, `CodeVerifier` mengembalikan `not_testable` secara jujur (bukan `passed` palsu) sehingga user tahu butuh konfirmasi manual sebelum promosi.
- **Karantina Regression Gate:** Jika sebuah kandidat baru ternyata membajak query bahasa lain di `golden_set.json` sehingga `precision_at_1` turun atau `hallucination_rate` naik, status kandidat diubah menjadi `quarantined` dan `knowledge_base.json` produksi **tidak disentuh sama sekali**.
- **Guard Cloud AI:** `LocalLLMProvider` menolak URL cloud publik (`api.openai.com`, `api.anthropic.com`, `generativelanguage.googleapis.com`, dll.) dan otomatis fallback ke `FromScratchProvider`.
- **Prioritas File & Gambar Lokal (`@mention` / Web Search Guard):** Pertanyaan yang me-mention file/gambar lokal (mis. `@10.jpeg ini gambar apa ?`, `@notes.json ini file apa ?`) atau menanyakan isi gambar/file lokal diselesaikan lebih dulu di disk lokal (termasuk subfolder workspace & EXIF/OCR via `LocalImageAnalyzer`) dan **memblokir Web Search (`online_docs`)** meskipun toggle Web Search aktif, kecuali user secara eksplisit meminta pencarian internet (`cari di web` / `google`). Jika file `@mention` tidak ditemukan di disk lokal, sistem melaporkan jujur folder yang diperiksa tanpa mencari ke Google/Wikipedia.
- **Local PC Knowledge Indexer & Vision Cache (`backend/local_pc_indexer.py`):** Indeks SQLite FTS5 persisten (`backend/data/local_pc_index.db`, 100% lokal & melewati `.env`/kunci SSH/`credentials*`) yang memindai folder standar OS (`Documents`, `Downloads`, `Desktop`, `Pictures`, `Music`, `Videos`) di latar belakang saat server berjalan, mendeteksi proyek coding di seluruh laptop, serta menyimpan cache deskripsi Vision LLM + OCR per gambar. Query data laptop (`isi data laptop saya`, `proyek coding apa saja di laptop saya`, `cari foto air terjun di laptop saya`) maupun pertanyaan ulang pada gambar yang sudah dikenali berjalan melalui fast-path instan (`< 20 ms`) tanpa menunggu LLM CPU.

