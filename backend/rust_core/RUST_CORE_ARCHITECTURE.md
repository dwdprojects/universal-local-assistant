# Native Rust Acceleration Core (`backend/rust_core/` — `ula_rust_core`)

Dokumen ini menjelaskan arsitektur hybrid **Python + Rust (PyO3 + Maturin)** untuk mempercepat operasi CPU-bound pada Universal Local Coding Assistant sambil mempertahankan **fallback Python 100% otomatis** agar kode tetap berjalan mulus di mesin tanpa toolchain Rust.

## 1. Struktur File
- [Cargo.toml](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/rust_core/Cargo.toml) & [pyproject.toml](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/rust_core/pyproject.toml) — konfigurasi crate `cdylib + rlib` dengan fitur `extension-module` (aktif saat build Maturin, nonaktif saat `cargo test` agar unit test Rust murni jalan tanpa error linker Python).
- [lib.rs](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/rust_core/src/lib.rs) — entry point modul PyO3 `ula_rust_core` (`RustBM25Index`, `scan_workspace_symbols`, `search_workspace_code`, `engine_info`).
- [bm25.rs](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/rust_core/src/bm25.rs) — indeks Okapi BM25 berbasis inverted posting list dengan tokenizer zero-regex identik `[a-zA-Z0-9_+#.-]{2,}` dan pelepasan GIL (`py.allow_threads`).
- [workspace_search.rs](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/rust_core/src/workspace_search.rs) — pemindai simbol & pencarian kode lintas-file paralel berbasis **Rayon** dengan pemblokiran otomatis folder build (`.git`, `node_modules`, `.venv`, `target`, `.dart_tool`) dan file rahasia (`.env*`, `.pem`, `.key`, `id_rsa`).
- [native_bridge.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/native_bridge.py) — jembatan Python tunggal yang otomatis memakai `ula_rust_core` bila terpasang atau jatuh ke implementasi pure-Python identik bila belum di-compile.

## 2. Alur Kerja & Integrasi
1. **Retrieval (`backend/accuracy/retriever.py`)**:
   - `_BM25Index` mengecek `native_bridge.create_rust_bm25(k1, b)`. Bila modul Rust aktif, `fit()`, `score_sparse()`, dan `score_all()` langsung dieksekusi di native Rust (dengan stopword & ekspansi akronim tetap berasal dari satu sumber kebenaran di Python agar paritas 100 golden cases tetap `precision@1 = 1.0`, `hallucination_rate = 0.0`).
2. **Workspace Context (`backend/services/workspace_snapshot.py`)**:
   - `build_workspace_snapshot()` menambahkan ringkasan jumlah simbol proyek hasil `scan_workspace_symbols` (di-cache 15 detik).
   - `search_workspace_context(workspace_path, query)` mencari definisi simbol/kode relevan lintas file secara paralel (`< 5 ms` di Rust) untuk memperkaya konteks RAG.
3. **Observabilitas (`GET /health`)**:
   - Field `native_engine` melaporkan `"rust_enabled": true`, `"backend": "rust_pyo3"`, versi crate, dan jumlah thread Rayon (atau `"backend": "python_fallback"` bila modul Rust belum dipasang).

## 3. Cara Build & Uji
```bash
# 1. Jalankan unit test murni Rust
cd backend/rust_core
cargo test

# 2. Kompilasi & pasang ekstensi native release ke virtualenv backend
../.venv/bin/maturin develop --release

# 3. Verifikasi dari Python
../.venv/bin/python -c "import ula_rust_core; print(ula_rust_core.engine_info())"
```

## 4. Edge Cases & Keamanan
- **Isolasi `from_scratch` 100% terjaga**: `ula_rust_core` hanya memakai algoritma deterministik murni (`std` + `rayon` + `pyo3`), **0** model ML pre-trained dan **0** panggilan jaringan.
- **Proteksi rahasia**: file `.env*`, `.pem`, `.key`, `id_rsa`, `credentials.json`, file biner (null byte), dan file `> 256 KB` otomatis dilewati saat scan workspace.
- **Graceful fallback**: jika lingkungan (mis. CI atau mesin tanpa `rustc`) belum membangun `ula_rust_core`, semua endpoint dan test tetap berjalan 100% normal menggunakan fallback Python.
