# Alur Percakapan Nyambung, Workspace Snapshot, & Smart Auto-Web (`backend/services/`)

Dokumen ini menjelaskan bagaimana layanan `/chat` menggabungkan kecepatan lokal, pengetahuan hasil belajar GitHub Actions, konteks proyek aktif, dan pencarian internet otomatis bergaya Antigravity IDE.

## 1. File Utama
- [workspace_snapshot.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/services/workspace_snapshot.py) — mendeteksi stack proyek (`Flutter/Dart`, `Node/JS`, `Go`, `Rust`, `Python`, `PHP`, `Kotlin/Gradle`) dan daftar file utama workspace secara ringan (cache 15 detik, `< 320` karakter).
- [chat_llm_finalizer.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/services/chat_llm_finalizer.py) — mengatur **Smart Auto-Web**, **RAG Bridge (`_kb_rag`)**, eskalasi mode **`Auto AI`**, serta injeksi `Workspace Aktif` ke Ollama.
- [chat_file_handlers.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/services/chat_file_handlers.py) — menangani potongan terpilih (`Ctrl+L`) termasuk keluhan percakapan alami (`"masa buat disini"`, `"bukan disini"`, `"salah tempat"`) agar tidak membalas kaku.
- [domain_prompts.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/domain_prompts.py) & [local_llm_client.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/local_llm_client.py) — system prompt nyambung lintas giliran (3–4 giliran memori percakapan) & pemisahan teks vs blok kode.

## 2. Alur Langkah demi Langkah
1. **Smart Auto-Web**: saat `Web Search` aktif (`online_docs_enabled=True`), jika KB lokal sudah sangat yakin (`confidence >= 0.78` dan tidak abstain) serta user tidak meminta informasi terbaru/rilis (`terbaru`, `2026`, `cari di web`), scraping web dilewati agar jawaban tetap instan `< 50 ms`. Jika KB abstain / ragu / info terbaru, sistem otomatis mencari web lalu menggabungkannya dengan KB GitHub.
2. **Eskalasi Mode `Auto AI`**: pertanyaan random (`abstained`), hasil web (`online_used`), atau diskusi atas potongan kode (`explain_selection`) otomatis diteruskan ke Ollama lokal lengkap dengan **Workspace Snapshot** + **Top-3 KB GitHub (`[KB-1..3]`)** + **Web Live (`[1..3]`)** + **Riwayat Chat**.
3. **Keluhan Percakapan Alami**: bila user memblok kode sambil protes (`"masa buat disini"`), di mode `Classic` sistem memberi jawaban ramah (cara `Reject` / `Ctrl+Z` / buat file baru), dan di mode `Auto AI` Ollama langsung merespons nyambung terhadap giliran sebelumnya.
4. **Tombol 1-Klik `Aktifkan Auto AI + Web & Jawab Ulang`**: muncul pada kartu `Abstained` saat user berada di mode `Classic`, sehingga 1 klik langsung mengaktifkan `Auto AI` + Smart Web dan menjawab ulang pertanyaan tersebut.

## 3. Contoh & Edge Cases
- **Contoh 1**: Tab aktif `main.dart` di proyek Flutter + `flutter_bloc` → Ollama menerima `Workspace Aktif: flutter_app (Flutter/Dart (flutter_bloc)) | Tab Editor Aktif: main.dart (dart)`.
- **Contoh 2**: Tanya `"apakah tau tentang KMP di kotlin ?"` saat `Web Search` ON → KB yakin (`>= 0.78`), 0 panggilan web, langsung terjawab instan dari shard `kotlin.jsonl`.
- **Edge Case**: Saat `online_docs_enabled=False`, 0 panggilan jaringan dilakukan (100% offline murni terjaga).

