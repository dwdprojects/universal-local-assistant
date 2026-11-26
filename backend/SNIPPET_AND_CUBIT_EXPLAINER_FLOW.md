# Alur Penjelasan Potongan Kode, CSS, & Flutter Cubit/BLoC (`SNIPPET_AND_CUBIT_EXPLAINER_FLOW`)

Dokumen ini menjelaskan cara kerja fitur analisis potongan kode terpilih (`Ctrl+L` → `file#Lstart-end`), penjelasan mendalam CSS/HTML & Flutter Cubit/BLoC di **Opsi 1 (Classic Local)**, serta grounding konteks untuk **Opsi 2 (Hybrid Ollama)**.

## File yang Terlibat

- `file_inspector.py` — Parser struktural lintas bahasa (`_explain_python_ast`, `_explain_css_rules`, `_explain_dart_flutter_snippet`, `_explain_kotlin_snippet`, `analyze_selected_snippets`, `format_snippet_rag_context`).
- `error_analyzer.py` — Diagnosa deterministik error runtime Flutter/Dart (`flutter_bloc_emit_after_close`, `flutter_bloc_provider_not_found`, dll.) & Kotlin/Android.
- `knowledge_base.json` — Entri Q&A lokal untuk Flutter Cubit, perbedaan `BlocBuilder`/`BlocListener`/`BlocConsumer`/`BlocSelector`, `context.read` vs `context.watch`, serta struktur Clean Architecture BLoC/Cubit.
- `templates/dart/dart_cubit_feature.j2` — Generator kode siap pakai untuk `Cubit`, `Equatable` immutable `State` (`copyWith`), guard `if (isClosed) return;`, dan `BlocProvider` + `BlocConsumer`.

## Alur Kerja Langkah demi Langkah

1. **User memblok kode di editor VS Code** lalu menekan **`Chat (Ctrl+L)`**:
   - Extension mengirim payload `context.selectedSnippets[]` berisi `fileName`, `startLine`, `endLine`, `languageId`, dan `content`.
2. **Routing di `server.py`**:
   - Jika `selectedSnippets` ada, intent diarahkan ke `explain_selection` dan `skip_web_search = True` (tidak membocorkan kode lokal ke internet).
3. **Opsi 1 (`Classic Local` — 0% LLM, < 50 ms)**:
   - `analyze_selected_snippets()` mendeteksi bahasa dari ekstensi/ID file:
     - **Python** → `_explain_python_ast()` membedah fungsi, argumen keyword, assignment, dan `return`.
     - **HTML / CSS** → `_explain_css_rules()` membaca selector (mis. `.card`) dan menjelaskan **setiap properti CSS** (`max-width`, `margin: ... auto`, `padding`, `background`, `color`, `border-radius`, `border`, `display`, dll.).
     - **Dart / Flutter** → `_explain_dart_flutter_snippet()` mendeteksi `Cubit<State>`, `Bloc<Event, State>`, `on<Event>`, `emit(...)` (+ peringatan otomatis bila `emit` dipakai bersama `await` tanpa cek `isClosed`), `copyWith`, `BlocProvider`/`BlocBuilder`/`BlocListener`/`BlocConsumer`/`BlocSelector`, `context.read`/`watch`/`select`, `Equatable`, `sealed class`, dan `.fold(...)`.
     - **Kotlin / Compose** → `_explain_kotlin_snippet()` mendeteksi `@Composable`, `remember`/`mutableStateOf`, `StateFlow`, Coroutines, dan `MethodChannel`.
   - Bila user bertanya **tanpa memblok kode** (mis. *"bedanya BlocBuilder dan BlocListener"* atau paste error `Cannot emit new states after calling close`), request dijawab dari `error_analyzer.py` atau `knowledge_base.json` + template `dart_cubit_feature.j2`.
4. **Opsi 2 (`Ollama` / `Compare` — Penalaran Bebas dengan LLM Lokal)**:
   - `format_snippet_rag_context()` menyuntikkan potongan kode bernomor baris asli + **5 baris konteks sebelumnya** ke prompt Ollama, sehingga model lokal (`qwen2.5-coder:1.5b` / `qwen2.5:1.5b` atau model lebih besar di GPU) dapat melakukan debugging mendalam, diskusi alur bisnis, dan refactoring bebas.

## Contoh Input & Output

- **Input 1 (HTML/CSS Selection):** Blok `cobaa.html#L26-34` (`.card { max-width: 680px; margin: 24px auto; ... }`) + *"dibagian ini berfungsi untuk apa?"*
  - **Output Opsi 1:** Menjelaskan blok `.card` beserta arti setiap properti satu per satu (`max-width`, `margin: 24px auto` menengahkan elemen horizontal, `padding`, `background`, `color`, `border-radius`, `border`).
- **Input 2 (Flutter Cubit Selection):** Blok `AuthCubit extends Cubit<AuthState>` dengan `await _loginUseCase(...)` dan `emit(...)` tanpa `isClosed`.
  - **Output Opsi 1:** Menjelaskan peran `AuthCubit`, jumlah & isi `emit(...)`, penggunaan `copyWith` immutable, pola `fold(failure, data)`, sekaligus memberi **Catatan Keamanan Cubit/BLoC** agar menambahkan `if (isClosed) return;`.
- **Input 3 (Runtime Error Flutter):** *"Bad state: Cannot emit new states after calling close"*
  - **Output Opsi 1:** Diagnosa `flutter_bloc_emit_after_close` + contoh perbaikan `if (isClosed) return;`.

## Edge Cases & Catatan

- **CSS di dalam file `.html`**: File berekstensi `.html` yang diblok tepat di dalam `<style>...</style>` tidak mengandung tag `<...>`; `_explain_generic_snippet()` mendeteksi keberadaan `{ ... }` atau pasangan `prop: value;` lalu langsung meneruskannya ke `_explain_css_rules()`.
- **Sub-bullet Markdown**: `analyze_selected_snippets()` mengecek `n.lstrip().startswith("- ")` agar sub-poin properti CSS tidak berubah menjadi bullet ganda (`-   - ...`).
- **Batas Opsi 1 vs Opsi 2**: Opsi 1 bersifat deterministik (aturan + AST + KB lokal) sehingga cepat dan akurat pada pola yang dikenali, tetapi tidak bisa menalar logika bisnis kustom lintas banyak file; gunakan mode **`Ollama`** atau **`Compare`** untuk analisis dan refactor mendalam.

