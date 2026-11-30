# Auditor & Auto-Fixer Kode Lokal 100% Offline (`backend/services/code_diagnostics.py`)

Dokumen ini menjelaskan cara kerja deteksi masalah kode deterministik (duplikat simbol, salah posisi `import`, ketidakseimbangan kurung kurawal, `SyntaxError` Python, dan error merah langsung dari VS Code) serta perbaikan otomatis lokal untuk mode **Classic Local** (`< 10 ms`, tanpa LLM) dan pengayaan konteks bagi **Auto AI / Ollama**.

## 1. File Terkait
- [code_diagnostics.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/services/code_diagnostics.py) — auditor statis multi-bahasa, formatter diagnosis bernomor baris, & auto-fixer duplikat/`import`.
- [chat_file_handlers.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/services/chat_file_handlers.py) — memanggil `build_local_code_diagnostic_or_fix()` saat ada potongan terpilih (`Ctrl+L`) atau file `@terlampir`.
- [file_inspector.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/file_inspector.py) — menyisipkan peringatan masalah terdeteksi ke hasil `analyze_selected_snippets()` bila kode yang dijelaskan memiliki bug statis/error IDE.
- [extension.ts](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/extension/src/extension.ts) & [sidebarProvider.ts](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/extension/src/sidebarProvider.ts) — mengirim daftar `diagnostics` nyata dari `vscode.languages.getDiagnostics(uri)` di payload `context`.

## 2. Alur Langkah demi Langkah
1. **Pengumpulan Diagnostik IDE**: setiap kali user mengirim chat, extension VS Code mengumpulkan maksimal 20 `Error`/`Warning` aktif dari file editor, snippet `Ctrl+L`, dan file `@terlampir`, lalu mengirimkannya dalam `context.diagnostics`.
2. **Audit Statis Deterministik (`audit_code_issues`)**:
   - Memindai file penuh (jika tersedia di `@attached_files` atau disk) atau potongan terpilih untuk menemukan:
     1. **Simbol duplikat** (`duplicate_symbols`) pada level top-level (`brace_depth == 0` atau AST `tree.body` Python), beserta nomor baris pastinya.
     2. **`import` duplikat** (`duplicate_imports`) & **`import` salah posisi** (`misplaced_imports` — muncul setelah deklarasi kode pada Dart/Java/Kotlin/Go/JS/TS/Swift).
     3. **Masalah sintaks** (`SyntaxError` Python via `ast.parse` atau ketidakseimbangan `{` dan `}`).
     4. **Error asli dari VS Code** (`ide_errors`), diprioritaskan pada rentang baris yang diblok user.
3. **Diagnosis Langsung (`kenapa banyak duplikat`, `kenapa begini`, `kenapa merah`)**:
   - Mengembalikan laporan akar masalah terstruktur bernomor baris (`L202`, `L205`, `L224`, dst.) alih-alih daftar generik `Menjalankan operasi asynchronous`.
4. **Auto-Fix Instan (`hapus duplikat`, `rapikan`, `perbaiki import`)**:
   - `auto_fix_duplicates_and_imports()` mengangkat seluruh `import` unik ke bagian paling atas file, menghapus blok deklarasi fungsi/class duplikat sambil mempertahankan definisi pertama, lalu men-stage pratinjau diff (`Accept` / `Reject`) langsung di VS Code dalam `< 15 ms`.

## 3. Contoh Nyata
- **Input**: User memblok `generated_dart.dart#L202-238` (yang memuat `import 'dart:convert';` dan `readJsonFile` terduplikasi 2 kali di bawah `class _LoginViewState`) lalu mengetik `"kenapa di @generated_dart.dart banyak duplikat"` atau `"kenapa begini"` di mode **Classic Local**.
- **Output**:
  - Menyebutkan tepat: `readJsonFile` dideklarasikan **2 kali** di **L205, L224**; `import 'dart:convert';` dan `import 'dart:io';` berulang & berada di posisi salah (**L202, L203, L221, L222**); serta menampilkan pesan error asli dari VS Code Dart Analyzer jika ada.
- **Lanjutan**: User mengetik `"hapus duplikat"` → `auto_fix_duplicates_and_imports()` mengangkat `import 'dart:convert';` & `import 'dart:io';` ke atas file, menghapus salinan kedua `readJsonFile`, dan menampilkan Diff + tombol **Accept / Reject**.

## 4. Edge Cases & Catatan
- Perintah edit eksplisit (`ubah X menjadi Y`) tetap dieksekusi lebih dulu oleh `snippet_editor.py` sehingga tidak pernah tertimpa oleh auto-fixer.
- Jika kode tidak mengandung error statis maupun diagnostik IDE, mode diagnosis melaporkannya dengan jujur lalu tetap melampirkan ringkasan struktural potongan kode agar jawaban tetap membantu.
