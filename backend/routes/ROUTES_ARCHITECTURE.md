# Arsitektur Routing & Layanan Backend (`backend/routes/` & `backend/services/`)

Dokumen ini menjelaskan struktur modular server HTTP Flask setelah dipecah dari `server.py` monolitik (3.800+ baris) menjadi *composition root* tipis, Flask Blueprints per domain, dan lapisan service yang terpisah.

## 1. Struktur Folder & Tanggung Jawab

```text
backend/
├── server.py                        # Composition root (~220 baris): wiring komponen, CORS, X-ULA-Token, Waitress WSGI
├── routes/
│   ├── __init__.py                  # get_ula() + register_all_blueprints(app) + errorhandler 404/500
│   ├── core_routes.py               # /health, /chat, /execute, /languages, /templates, /generate, /providers/local, /system/specs
│   ├── brain_os_routes.py           # /brain/* (stats, sessions, clear, maintenance, record-accept), /os/*, /pc-index/*
│   ├── agent_routes.py              # /browser/audit, /browser/recordings, /agent/run
│   └── learning_sync_routes.py      # /learn, /sync, /sync/pull-remote, /feedback, /eval, /metrics, /promote, /pending, /brain-mode, /learning-report, /versions, /whatsnew
└── services/
    ├── chat_orchestrator.py         # ChatOrchestrator (~270 baris): koordinator tipis pipeline /chat
    ├── chat_local_handlers.py       # Fast-path lokal (< 20 ms): unggah gambar + Vision Cache, Brain memory, status belajar, OS Navigator, Local PC Indexer
    ├── chat_mention_resolver.py     # Resolver @file & @image lokal lintas workspace + fallback FTS5 PC Index
    ├── chat_tool_dispatchers.py     # Dispatcher utilitas lokal, casual chat, Browser/Coding Agent, scaffolder, & multi-file creator
    ├── chat_file_handlers.py        # Handler Ctrl+L selected snippet, Mobile Error Analyzer, inspeksi/edit file, HTML5, & gambar lokal
    ├── chat_llm_finalizer.py        # Tahap akhir: Web Search opsional, Vision 2-tahap (moondream -> coder), Ollama/LAN LLM, Interaction Log, Brain record
    ├── html_transformer.py          # Transformasi lokal HTML5 / dark mode non-destruktif
    └── proposal_builder.py          # Penyusun saran file Create/Modify untuk tombol Accept/Reject di VS Code
```

## 2. Alur Request HTTP (`/chat`)

1. **Auth Guard (`server.py`)**: Jika env `ULA_API_TOKEN` aktif (otomatis di-generate `BackendManager` VS Code tiap start), setiap endpoint selain `GET /health` & `OPTIONS` memverifikasi header `X-ULA-Token` memakai `hmac.compare_digest` (`401` bila tidak cocok).
2. **Route Blueprint (`routes/core_routes.py`)**: Memvalidasi JSON payload dan meneruskan ke `app.extensions["ula"]["chat_orchestrator"].build_response(...)`.
3. **Orkestrasi (`services/chat_orchestrator.py`)**:
   - Tahap 1: Ingest gambar unggahan (`chat_local_handlers.ingest_uploaded_images`).
   - Tahap 2: Fast-path deterministik lokal (Brain memory, learning status, OS Navigator, Local PC Indexer).
   - Tahap 3: Resolve `@file`/`@image` (`chat_mention_resolver.resolve_attached_and_mentions`) + `NLPEngine.analyze`.
   - Tahap 4: Tool deterministik (utilitas lokal, casual chat, Browser Agent, Coding Agent, scaffolder, file creator, snippet/file editor, mobile error analyzer, file inspector, HTML5 transformer).
   - Tahap 5: Accuracy Engine (`ContextResolver` → `HybridRetriever` → `BrainProvider` → Abstain / Grounded Verified).
   - Tahap 6: Finalisasi (`chat_llm_finalizer.finalize_and_record`): Web Search bila flag aktif, Vision 2-tahap / Ollama / LAN LLM bila mode LLM aktif, pencatatan ke `learning.db` dan `brain/<sid>/session.json`.

## 3. Catatan Pemeliharaan & Pengujian
- Semua dependensi tetap tersimpan di `app.extensions["ula"]`, sehingga seluruh unit test dan skrip eksternal yang memanggil `create_app(...)` 100% tetap kompatibel tanpa perubahan API.
- Saat dijalankan langsung (`python backend/server.py`), server memakai **Waitress WSGI** (8 threads, `channel_timeout=180s`) dengan fallback otomatis ke Flask dev server jika `waitress` belum terpasang, serta menjalankan thread daemon *startup maintenance* (`auto_prune` Brain, `web_cache`, `learning.db`, dan WAL checkpoint).
