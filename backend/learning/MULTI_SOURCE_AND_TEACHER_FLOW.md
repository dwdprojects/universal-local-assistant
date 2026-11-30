# Arsitektur Multi-Source Harvester (Paket 1) & Verified AI Teacher Synthesizer (Paket 2)

Dokumen ini menjelaskan bagaimana siklus belajar mandiri di GitHub Actions ([continuous-learning.yml](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/.github/workflows/continuous-learning.yml)) memanen pengetahuan dari berbagai sumber terbuka resmi dan (opsional) menyaringnya menggunakan *Teacher AI* sebelum masuk ke shard `backend/knowledge/<lang>.jsonl`.

## 1. Komponen & Tanggung Jawab
- [multi_source_harvester.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/learning/multi_source_harvester.py) — harvester 100% Python stdlib tanpa API key untuk 5 keluarga sumber terbuka tambahan:
  1. **StackOverflow API v2.3** (*CC-BY-SA 4.0*): pertanyaan ber-score tinggi dengan *Accepted Answer* + blok kode solusi error nyata.
  2. **MDN Web Docs API** (*CC-BY-SA / MIT*): standar HTML, CSS, JavaScript, Fetch, CORS, WebSockets, Accessibility.
  3. **tldr-pages** (*MIT*): panduan perintah CLI praktis (`git`, `docker`, `kubectl`, `adb`, `ffmpeg`, `psql`, `sqlite3`, dll.).
  4. **OWASP Cheat Sheet Series + Wikipedia REST API** (*CC-BY-SA 4.0*): keamanan aplikasi (SQLi, XSS, Auth, Docker) & konsep CS/arsitektur (SOLID, CAP Theorem, ACID, GraphQL, REST, OAuth, Big-O).
  5. **Official Docs `/llms.txt`**: indeks dokumentasi Markdown/teks resmi modern (Flutter, Kotlin/KMP, FastAPI, Next.js, Svelte, Hono).
- [teacher_synthesizer.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/learning/teacher_synthesizer.py) — *Verified Teacher–Student Distillation* opsional (100% Python stdlib `urllib.request`, **0 library ML pre-trained**):
  - **Prioritas Provider Resmi**:
    1. **Gemini API** (`GEMINI_API_KEY` via header `x-goog-api-key`, default `gemini-2.5-flash`) — opsional di GitHub Secrets.
    2. **Custom OpenAI-Compatible** (`ULA_TEACHER_API_URL` + `ULA_TEACHER_API_KEY`) — opsional di GitHub Secrets.
    3. **GitHub Models API** (`https://models.github.ai/inference/chat/completions`) — **otomatis gratis** memakai `GITHUB_TOKEN` bawaan GitHub Actions dengan izin `permissions: models: read` (`openai/gpt-4o-mini` → fallback `meta/llama-3.3-70b-instruct`).
  - **Dua Tugas**:
    - `enrich_harvested_candidates()`: merangkum & menerjemahkan materi mentah hasil panen ke Bahasa Indonesia yang jernih tanpa mengubah URL referensi atau versi rilis.
    - `synthesize_curriculum_and_active_topics()`: menyusun panduan terstruktur untuk topik coding valid di `eval/active_learning_topics.json` dan `teacher_curriculum_topics` di [harvester_sources.json](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/learning/harvester_sources.json).
- [ci_continuous_learn.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/learning/ci_continuous_learn.py) — orkestrator CLI (`--enable-teacher`, `--max-entries`, `--languages`, `--dry-run`).

## 2. Alur Anti-Halusinasi & Verifikasi Ketat
1. **Panen & Rotasi**: `OpenSourceKnowledgeHarvester.harvest_all()` merotasi slice setiap 6 jam (`rotation_seed`) lintas GitHub OSS, Releases, 6 Package Registry, dan 5 Multi-Source terbuka.
2. **Teacher Distillation (Opsional)**: bila `--enable-teacher` aktif dan provider tersedia, Teacher AI mensintesis maksimal 2 topik kurikulum/abstain + memperkaya maksimal 4 kandidat mentah ke Bahasa Indonesia.
3. **Dedupe & CodeVerifier**: setiap `code_snippet` (termasuk output Teacher AI!) diuji sintaks/kompilasi nyata di sandbox. Kode yang rusak langsung ditolak (`rejected_code`).
4. **RegressionGate (100 Golden Cases)**: seluruh batch diuji pada shadow KB terhadap `eval/golden_set.json`. Jika ada entri yang menurunkan akurasi atau menaikkan halusinasi, entri itu dikarantina.
5. **Atomic Shard Commit**: hanya entri lulus 100% yang ditulis ke `backend/knowledge/<lang>.jsonl` dan diaudit ke `backend/eval/learning_history.json`.

## 3. Contoh Alur Kerja & Fallback
- **Dengan `GITHUB_TOKEN` saja (tanpa setup manual)**: GitHub Actions otomatis memakai **GitHub Models** (izin `models: read`) + seluruh sumber Paket 1.
- **Dengan `GEMINI_API_KEY` di GitHub Secrets**: GitHub Actions otomatis memprioritaskan `gemini-2.5-flash` lewat header `x-goog-api-key`.
- **Tanpa internet / kuota habis / tanpa key**: `VerifiedTeacherSynthesizer` melakukan fallback senyap tanpa menggagalkan CI, dan hasil Paket 1 tetap dipromosikan normal.

## 4. Edge Cases & Keamanan
- **Filter Noise Active Learning**: `is_valid_coding_curriculum_topic()` menyaring pertanyaan obrolan/pribadi non-coding (`"siapa indra"`, `"lagi ngapain"`, `"@10 jpeg"`) agar Teacher AI tidak membuang kuota untuk hal di luar coding.
- **Anti Prompt-Injection**: konten mengandung instruksi jailbreak atau `rm -rf /` langsung ditolak di level harvester maupun teacher.
- **Isolasi `from_scratch` Lokal**: karena `teacher_synthesizer.py` hanya memakai `urllib.request`, tidak ada modul `openai`/`google.genai`/`torch` yang pernah dimuat ke memori runtime.

## 5. RAG Bridge ke Ollama & Export Dataset LoRA/GGUF
- **RAG Bridge pada Pertanyaan Random** ([chat_orchestrator.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/services/chat_orchestrator.py), [chat_llm_finalizer.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/services/chat_llm_finalizer.py)): saat `Classic` abstain pada pertanyaan coding bebas/random, top-3 bukti relevan (`score >= 0.14`, termasuk kode terverifikasi) dari `knowledge/*.jsonl` tetap diteruskan ke Ollama sebagai konteks RAG (`_kb_rag`) dan sitasi sumbernya dicantumkan pada respons `Auto AI`.
- **Kapasitas Belajar Online**: batas default siklus CI ditingkatkan menjadi **25 entri per siklus** (~100 entri terverifikasi/hari, maksimal 40 via dispatch) dengan cakupan lebih luas untuk StackOverflow, MDN, tldr-pages, OWASP, Wikipedia, dan Teacher Synthesizer (`max_topics=4`, `max_enrich=6`).
- **Export Dataset LoRA/GGUF** ([dataset_exporter.py](file:///home/dwddiki/Documents/Programming/Python/DWD%20AI/universal-local-assistant/backend/learning/dataset_exporter.py), `POST /learning/export-dataset`):
  - CLI: `python backend/learning/dataset_exporter.py --format chatml` (atau `--format alpaca`)
  - Menghasilkan file `.jsonl` siap pakai untuk Unsloth/TRL LoRA fine-tuning (Google Colab / Kaggle GPU gratis) beserta `Modelfile.universal-coder` untuk perintah `ollama create universal-coder -f Modelfile.universal-coder`.


