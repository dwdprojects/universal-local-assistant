"""Handler lokal cepat (< 20 ms) untuk gambar unggahan, memori Brain, status belajar, OS Navigator, & PC Index."""

from __future__ import annotations

import json
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from local_utilities import is_user_identity_query

from services.chat_mention_resolver import IMAGE_EXTENSIONS


def ingest_uploaded_images(
    ula: dict[str, Any],
    sid: str,
    images: list[dict[str, Any]] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str], list[str]]:
    """Menyimpan gambar unggahan ke brain/<sid>/media/ dan menganalisisnya (memakai Vision Cache jika tersedia)."""
    brain = ula["brain"]
    pc_indexer = ula["pc_indexer"]
    image_analyzer = ula["image_analyzer"]

    saved_images: list[dict[str, Any]] = []
    image_analyses: list[dict[str, Any]] = []
    ocr_chunks: list[str] = []
    raw_images_b64: list[str] = []

    for img_item in (images or [])[:4]:
        b64 = str(img_item.get("dataBase64") or img_item.get("data_base64") or "").strip()
        if not b64:
            continue
        raw_images_b64.append(b64)
        fname = str(img_item.get("fileName") or img_item.get("file_name") or "screenshot.png")
        mime = str(img_item.get("mimeType") or img_item.get("mime_type") or "image/png")
        try:
            saved = brain.save_media_image(sid, fname, b64, mime)
            saved_images.append(saved)
            saved_p = Path(saved["file_path"])
            saved_sz = int(saved_p.stat().st_size) if saved_p.exists() else 0
            fast_vis_cache = pc_indexer.get_image_vision_cache(
                file_name=fname,
                size_bytes=saved_sz,
                file_path=saved["file_path"],
            )
            if fast_vis_cache and int(fast_vis_cache.get("image_width") or 0) > 0:
                analyzed: dict[str, Any] = {
                    "ok": True,
                    "file_name": fname,
                    "original_file_name": fname,
                    "stored_name": saved["stored_name"],
                    "file_path": saved["file_path"],
                    "local_path": fast_vis_cache.get("path") or saved["file_path"],
                    "format": Path(fname).suffix.lstrip(".").upper() or "IMAGE",
                    "width": int(fast_vis_cache["image_width"]),
                    "height": int(fast_vis_cache["image_height"]),
                    "file_size_kb": round(saved_sz / 1024, 1),
                    "orientation": (
                        "Portrait"
                        if int(fast_vis_cache["image_height"]) > int(fast_vis_cache["image_width"])
                        else "Landscape"
                    ),
                    "theme": "Cached",
                    "dominant_colors": [],
                    "visual_hints": [],
                    "ocr_available": True,
                    "ocr_engine": "Local PC Vision Cache",
                    "ocr_lines": [],
                    "ocr_text": str(fast_vis_cache.get("ocr_text") or ""),
                    "vision_description": str(fast_vis_cache.get("vision_caption") or ""),
                    "vision_model": str(fast_vis_cache.get("vision_model") or "vision_cache"),
                    "interpretation": {
                        "category": "Gambar Terindeks Lokal",
                        "summary": str(fast_vis_cache.get("vision_caption") or ""),
                        "detected_files": [],
                        "ui_actions": [],
                        "error_lines": [],
                    },
                }
            else:
                analyzed = image_analyzer.analyze(saved["file_path"])
                analyzed["original_file_name"] = fname
                analyzed["file_name"] = fname
                analyzed["stored_name"] = saved["stored_name"]
                analyzed["file_path"] = saved["file_path"]
            image_analyses.append(analyzed)
            if analyzed.get("ocr_text"):
                ocr_chunks.append(analyzed["ocr_text"])
        except Exception as exc:
            image_analyses.append({"ok": False, "file_name": fname, "original_file_name": fname, "error": str(exc)})

    return saved_images, image_analyses, ocr_chunks, raw_images_b64


def try_handle_memory_query(
    ula: dict[str, Any],
    sid: str,
    message: str,
    session_mem: dict[str, Any],
    saved_images: list[dict[str, Any]],
    cache_threshold_mb: float,
) -> dict[str, Any] | None:
    """Menjawab pertanyaan memori konteks sesi aktif dari `brain/<sid>` secara instan."""
    msg_l = (message or "").lower()
    if saved_images or not re.search(
        r"\b(tadi bahas apa|ingat konteks|konteks sesi|ringkasan sesi|file apa yang terakhir|riwayat sesi|apa yang tadi|memori brain)\b",
        msg_l,
    ):
        return None

    recent_f = ", ".join(f"`{f['fileName']}`" for f in session_mem["recent_files"]) or "belum ada"
    accepted_f = ", ".join(f"`{f['fileName']}` ({f['mode']})" for f in session_mem["accepted_files"]) or "belum ada"
    last_topics = [m["user"][:80] for m in session_mem["recent_messages"][-3:]]
    topics_md = "\n".join(f"- {t}" for t in last_topics) if last_topics else "- Belum ada percakapan sebelumnya di sesi ini."
    mem_answer = (
        f"**Memori Sesi Aktif (`brain/{sid}`):**\n"
        f"- **Jumlah giliran**: {session_mem['turns_count']} pesan | **Gambar tersimpan**: {session_mem['images_count']}\n"
        f"- **Bahasa terakhir**: `{session_mem['last_language'] or 'belum terdeteksi'}` | **Topik terakhir**: `{session_mem['last_topic'] or 'umum'}`\n"
        f"- **File terakhir dibahas**: {recent_f}\n"
        f"- **File yang sudah di-Accept**: {accepted_f}\n\n"
        f"**Percakapan Terakhir:**\n{topics_md}"
    )
    cache_stats = ula["brain"].get_cache_stats(threshold_mb=cache_threshold_mb)
    return {
        "status": "ok",
        "needs_clarification": False,
        "can_learn": False,
        "answer": mem_answer,
        "code": "",
        "code_language": session_mem["last_language"] or "plaintext",
        "proposed_change": None,
        "image_analyses": [],
        "sources": [{"type": "brain_memory", "label": f"Sumber: Local Brain ({sid})", "sdk_version": None, "score": 1.0}],
        "deprecated_warnings": [],
        "version_info": {"installed_sdk_version": None, "compatible": True},
        "brain_context": {
            "session_id": sid,
            "turns_count": session_mem["turns_count"],
            "last_language": session_mem["last_language"],
            "recent_files": [f["fileName"] for f in session_mem["recent_files"]],
            "cache_mb": cache_stats["cache_mb"],
            "exceeds_threshold": cache_stats["exceeds_threshold"],
            "threshold_mb": cache_stats["threshold_mb"],
        },
        "analysis": {
            "language": session_mem["last_language"] or "general",
            "language_confidence": 1.0,
            "language_source": "brain_memory",
            "intent": "general_qa",
            "intent_confidence": 1.0,
            "topic": session_mem["last_topic"] or "general",
            "best_score": 1.0,
        },
    }


def try_handle_learning_status_query(
    ula: dict[str, Any],
    sid: str,
    message: str,
    safe_message_for_memory: str,
    saved_images: list[dict[str, Any]],
    cache_threshold_mb: float,
    norm_mode: str,
    online_docs_enabled: bool,
    ollama_model: str,
    req_started: float,
) -> dict[str, Any] | None:
    """Menjawab pertanyaan riwayat/hasil belajar mandiri AI secara 100% lokal (0 Wikipedia)."""
    msg_l = (message or "").lower()
    if saved_images or not re.search(
        r"\b(apa\s+yang\s+(?:telah|sudah)\s+di\s*pelajari|"
        r"(?:sudah|telah)\s+belajar\s+apa(?:\s+saja|\s+aja)?|"
        r"(?:hasil|riwayat|laporan|progress|progres)\s+belajar|"
        r"(?:materi|ilmu|pengetahuan)\s+(?:baru|apa\s+saja)|"
        r"bahasa\s+(?:pemrograman\s+)?apa\s+saja\s+yang\s+(?:kamu\s+)?(?:kuasai|tahu|pelajari|dipelajari)|"
        r"what\s+did\s+you\s+learn|learning\s+(?:history|report|status))\b",
        msg_l,
    ):
        return None

    base_dir: Path = Path(ula["base_dir"])
    kb = ula["kb"]
    brain = ula["brain"]
    brain_registry = ula["brain_registry"]
    learning_scheduler = ula["learning_scheduler"]
    learning_db = ula["learning_db"]

    hist_path = base_dir / "eval" / "learning_history.json"
    ci_runs: list[dict[str, Any]] = []
    if hist_path.exists():
        try:
            raw_hist = json.loads(hist_path.read_text(encoding="utf-8"))
            if isinstance(raw_hist, list):
                ci_runs = [r for r in raw_hist if isinstance(r, dict)]
        except Exception:
            ci_runs = []

    all_entries = kb.get_all_entries()
    langs_map = kb.get_languages()
    auto_entries = [e for e in all_entries if str(e.get("id", "")).startswith(("oss_", "official_"))]
    today_str = datetime.now().strftime("%Y-%m-%d")
    today_runs = [r for r in ci_runs if str(r.get("run_at", "")).startswith(today_str)]
    target_runs = today_runs or ci_runs[-2:]

    lines_md = [
        "**Laporan Pengetahuan & Hasil Belajar Mandiri Lokal:**",
        f"- **Total Pengetahuan Terverifikasi di KB**: `{len(all_entries)}` entri (`{len(auto_entries)}` hasil belajar otomatis GitHub Actions) lintas **`{len(langs_map)}` bahasa** (`{', '.join(sorted(langs_map.keys()))}`)",
        f"- **Total Siklus GitHub Actions Tercatat**: `{len(ci_runs)}` siklus (`{len(today_runs)}` siklus pada `{today_str}`)",
    ]

    if target_runs:
        total_promoted_shown = sum(int(r.get("promoted_count", 0)) for r in target_runs)
        lines_md.append(
            f"\n**Materi Baru yang Dipelajari ({'Hari Ini ' + today_str if today_runs else 'Siklus Terbaru'} — `{total_promoted_shown}` entri lulus verifikasi):**"
        )
        shown_items = 0
        for run_item in reversed(target_runs):
            run_ts = str(run_item.get("run_at", ""))[:19].replace("T", " ")
            srcs = run_item.get("sources") or []
            pids = run_item.get("promoted_ids") or []
            lines_md.append(f"- **Siklus `{run_ts} UTC`** (+`{run_item.get('promoted_count', len(pids))}` entri):")
            for src_txt in srcs[:15]:
                lines_md.append(f"  - {src_txt}")
                shown_items += 1
            if not srcs and pids:
                for pid in pids[:15]:
                    lines_md.append(f"  - `{pid}`")
                    shown_items += 1
            if shown_items >= 25:
                break
    else:
        lines_md.append(
            "\nBelum ada riwayat siklus otomatis di `eval/learning_history.json`. "
            "Jalankan `git pull` atau klik **Universal Assistant: Pull Latest Knowledge from GitHub** untuk menarik hasil belajar terbaru."
        )

    local_rep = learning_scheduler.generate_learning_report(days=7)
    local_ev_cnt = int((local_rep.get("summary") or {}).get("total_events", 0))
    pending_cnt = len(learning_db.list_candidates(status="pending", limit=200))
    lines_md.append(
        f"\n- **Self-Learning Lokal (7 hari terakhir)**: `{local_ev_cnt}` aktivitas tercatat · `{pending_cnt}` kandidat menunggu konfirmasi."
    )

    learn_ans = "\n".join(lines_md)
    updated_sess = brain.record_turn(
        session_id=sid,
        user_message=safe_message_for_memory,
        assistant_answer=learn_ans,
        language="general",
        intent="learning_status",
        topic="self_learning",
        attached_files=[],
        saved_images=[],
        code_snippet="",
    )
    c_stats = brain.get_cache_stats(threshold_mb=cache_threshold_mb)
    total_latency_ms = int((time.monotonic() - req_started) * 1000)
    return {
        "status": "ok",
        "needs_clarification": False,
        "abstained": False,
        "can_learn": False,
        "verified_status": "verified",
        "confidence": 1.0,
        "answer": learn_ans,
        "code": "",
        "code_language": "plaintext",
        "proposed_change": None,
        "image_analyses": [],
        "web_references": [],
        "flags": {
            "engine_mode": norm_mode,
            "engine_used": "classic_local",
            "brain_mode": brain_registry.mode,
            "online_docs_enabled": bool(online_docs_enabled),
            "online_docs_used": False,
            "error_analyzer_hit": False,
            "ollama_model": ollama_model,
            "classic_latency_ms": total_latency_ms,
            "latency_ms": total_latency_ms,
        },
        "brain_mode": brain_registry.mode,
        "sources": [
            {
                "type": "learning_history",
                "label": f"Sumber: Local Knowledge Base & Learning History ({len(all_entries)} entri, {len(ci_runs)} siklus CI)",
                "sdk_version": None,
                "score": 1.0,
            }
        ],
        "deprecated_warnings": [],
        "version_info": {"installed_sdk_version": None, "compatible": True},
        "brain_context": {
            "session_id": sid,
            "turns_count": len(updated_sess.get("messages", [])),
            "last_language": updated_sess.get("last_language"),
            "current_dir": updated_sess.get("current_dir"),
            "recent_files": [f["fileName"] for f in updated_sess.get("recent_files", [])[:4]],
            "cache_mb": c_stats["cache_mb"],
            "exceeds_threshold": c_stats["exceeds_threshold"],
            "threshold_mb": c_stats["threshold_mb"],
        },
        "analysis": {
            "language": "general",
            "language_confidence": 1.0,
            "language_source": "learning_history",
            "intent": "learning_status",
            "intent_confidence": 1.0,
            "topic": "self_learning",
            "extracted_vars": {},
            "best_score": 1.0,
        },
    }


def _inspect_os_navigation_query(
    ula: dict[str, Any],
    sid: str,
    message: str,
    context: dict[str, Any],
    session_mem: dict[str, Any],
    saved_images: list[dict[str, Any]],
    ollama_url: str | None,
) -> dict[str, Any] | None:
    if saved_images:
        return None
    msg_l = (message or "").lower()
    if re.search(r"https?://\S+", msg_l):
        return None
    if re.search(
        r"\b(?:buat(?:kan)?|bikin(?:kan)?|create|tambah(?:kan)?)\s+(?:(?:sebuah|beberapa|\d+)\s+)?file(?:\s+baru)?\b",
        msg_l,
    ):
        return None

    os_nav = ula["os_nav"]
    brain = ula["brain"]
    sdk_scanner = ula["sdk_scanner"]
    doc_indexer = ula["doc_indexer"]
    hybrid_retriever = ula["hybrid_retriever"]
    image_analyzer = ula["image_analyzer"]
    nlp = ula["nlp"]
    sys_profiler = ula["sys_profiler"]

    os_info = os_nav.get_os_info()
    ws_path = context.get("workspacePath") or context.get("workspace_path")
    cur_dir = session_mem.get("current_dir") or ws_path or os_info["home_dir"]

    # A. Cek posisi folder & OS saat ini
    if re.search(
        r"\b(lagi di folder mana|berada di mana|posisi folder|folder sekarang|direktori sekarang|os apa ini|sistem operasi|pwd)\b",
        msg_l,
    ):
        std_lines = "\n".join(f"- **{k.capitalize()}**: `{v}`" for k, v in os_info["standard_folders"].items())
        ans = (
            f"**Informasi OS & Lokasi Aktif:**\n"
            f"- **Sistem Operasi**: `{os_info['os_label']}` ({os_info['system']} {os_info['architecture']})\n"
            f"- **Lokasi Aktif Sesi (`current_dir`)**: `{cur_dir}`\n"
            f"- **Workspace VS Code**: `{ws_path or 'Belum dibuka'}`\n\n"
            f"**Folder Standar Terdeteksi:**\n{std_lines}"
        )
        return {
            "answer": ans,
            "code": "",
            "code_language": "plaintext",
            "source_label": f"Sumber: OS Navigator ({os_info['os_label']})",
            "current_dir": cur_dir,
        }

    # B. Cari file / proyek di folder OS
    m_find = re.search(
        r"\b(?:cari|temukan|find|search)\s+(?:proyek|project|folder|file)?\s*([a-zA-Z0-9_.-]+)(?:\s+(?:di|dalam|in)\s+(?:folder\s+)?(.+))?$",
        message.strip(),
        re.IGNORECASE,
    )
    if m_find and re.search(r"\b(folder|direktori|documents|dokumen|downloads|desktop|proyek|project|di sini|home)\b", msg_l):
        kw = m_find.group(1).strip()
        raw_where = (m_find.group(2) or "").strip()
        if raw_where.lower() in ("", "sini", "di sini"):
            search_root = Path(cur_dir)
        else:
            search_root = os_nav.resolve_path(raw_where, current_dir=cur_dir, workspace_path=ws_path) or Path(cur_dir)
        hits = os_nav.find_in_directory(search_root, kw)
        if hits:
            hit_lines = [
                f"- `{h['relative_path']}` ({h['project_type'] or h['kind']}) -> `{h['path']}`"
                for h in hits[:15]
            ]
            ans = f"Ditemukan **{len(hits)}** hasil untuk `{kw}` di `{search_root}`:\n\n" + "\n".join(hit_lines)
        else:
            ans = f"Tidak ditemukan file/proyek dengan nama `{kw}` di `{search_root}` (kedalaman maks 4 level)."
        return {
            "answer": ans,
            "code": "",
            "code_language": "plaintext",
            "source_label": f"Sumber: OS Search ({search_root})",
            "current_dir": str(search_root),
        }

    # C. Arahkan / buka / lihat isi / baca folder atau proyek lain di OS
    nav_patterns = [
        r"\b(?:arahkan|pindah|masuk|buka|cek|lihat isi|lihat|tampilkan|explore|scan|baca proyek|baca project|baca folder|cd|ls)\s+(?:ke\s+)?(?:isi\s+)?(?:folder|direktori|dir|proyek|project|program|path)?\s*(.+)$",
        r"\b(?:isi|daftar)\s+(?:folder|direktori)\s+(.+)$",
        r"\b(?:ada\s+apa(?:\s+saja|\s+aja)?|apa\s+isi(?:nya)?)\s+(?:di\s+)?(?:dalam\s+)?(?:folder|direktori)\s+(.+)$",
    ]
    target_raw = None
    explicit_abs_path = os_nav.extract_explicit_os_path(message)
    wants_index_proj = bool(re.search(r"\b(baca proyek|baca project|pelajari proyek|index|scan|contoh program)\b", msg_l))

    if explicit_abs_path:
        target_raw = explicit_abs_path
    else:
        for pat in nav_patterns:
            m_nav = re.search(pat, message.strip(), re.IGNORECASE)
            if m_nav:
                cand = m_nav.group(1).strip().rstrip("?.!")
                cand = re.sub(
                    r"\s+(?:dong|ya|sekarang|di os|di linux|di ubuntu|di windows|di mac|di laptop|di komputer)$",
                    "",
                    cand,
                    flags=re.IGNORECASE,
                ).strip()
                if cand:
                    target_raw = cand
                    break

    if target_raw:
        resolved = os_nav.resolve_path(target_raw, current_dir=cur_dir, workspace_path=ws_path)
        if resolved and resolved.is_dir():
            wants_size_gb = bool(
                re.search(
                    r"\b(berapa\s+(?:gb|mb|kb|byte|besar|ukuran)|total\s+(?:semua\s+)?(?:file|ukuran|size)|ukuran\s+(?:total|folder)|size)\b",
                    msg_l,
                )
            )
            if wants_size_gb:
                sz_info = os_nav.compute_recursive_size(resolved)
                if sz_info.get("ok"):
                    brain.set_current_dir(sid, str(resolved))
                    size_headline = (
                        f"**{sz_info['total_gb']} GB** (`{sz_info['total_mb']} MB`)"
                        if sz_info["total_gb"] >= 0.1
                        else f"**{sz_info['total_mb']} MB**"
                    )
                    largest_lines = "\n".join(
                        f"- `{lf['relative_path']}` ({lf['size_mb']} MB)"
                        for lf in sz_info.get("largest_files", [])
                    )
                    trunc_note = " *(dibatasi 80.000 file pertama)*" if sz_info.get("truncated") else ""
                    ans = (
                        f"**Total Ukuran Folder (`{resolved}`):**\n"
                        f"- **Total Ukuran Rekursif**: {size_headline}{trunc_note}\n"
                        f"- **Total File**: `{sz_info['total_files']:,}` file di dalam `{sz_info['total_dirs']:,}` subfolder\n"
                        + (f"\n**5 File Terbesar:**\n{largest_lines}" if largest_lines else "")
                    )
                    return {
                        "answer": ans,
                        "code": "",
                        "code_language": "plaintext",
                        "source_label": f"Sumber: OS Disk Calculator ({resolved})",
                        "current_dir": str(resolved),
                    }

            dir_info = os_nav.inspect_directory(resolved)
            brain.set_current_dir(sid, str(resolved), project_info=dir_info.get("current_project"))
            md = os_nav.format_directory_markdown(dir_info, os_info)

            if dir_info.get("is_project") or wants_index_proj:
                scan_res = sdk_scanner.scan_workspace(resolved, max_files=60)
                doc_indexer.index_directory(
                    resolved,
                    language=(dir_info.get("current_project") or {}).get("language", "general"),
                    source_name=f"RefProject:{resolved.name}",
                )
                doc_indexer.rebuild_search_index()
                hybrid_retriever.rebuild()
                if scan_res["symbols_indexed"] > 0:
                    md += (
                        f"\n\n**Otomatis Di-Index ke Pengetahuan Lokal:** "
                        f"`{scan_res['symbols_indexed']}` simbol kode dari `{scan_res['files_scanned']}` file "
                        f"di proyek `{resolved.name}` sekarang sudah bisa Anda tanyakan langsung!"
                    )
            return {
                "answer": md,
                "code": "",
                "code_language": "plaintext",
                "source_label": f"Sumber: OS Navigator ({resolved})",
                "current_dir": str(resolved),
            }
        if resolved and resolved.is_file():
            if resolved.suffix.lower() in IMAGE_EXTENSIONS:
                brain.set_current_dir(sid, str(resolved.parent))
                analyzed_os_img = image_analyzer.analyze(resolved)
                analyzed_os_img["local_path"] = str(resolved)
                return {
                    "answer": image_analyzer.format_analysis_markdown(analyzed_os_img),
                    "code": "",
                    "code_language": "plaintext",
                    "source_label": f"Sumber: Local Image Analyzer ({resolved})",
                    "current_dir": str(resolved.parent),
                    "intent": "image_analysis",
                    "image_analyses": [analyzed_os_img],
                }
            file_res = os_nav.read_file_safe(resolved)
            if file_res.get("ok"):
                brain.set_current_dir(sid, str(resolved.parent))
                ext_lang = nlp.language_detector.detect_from_context({"filePath": str(resolved)}) or "plaintext"
                ans = (
                    f"**Membaca File Lokal:** `{resolved}` ({file_res['lines']} baris, {file_res['size_bytes']} byte)"
                    + (" — *sebagian dipotong karena panjang.*" if file_res.get("truncated") else "")
                )
                return {
                    "answer": ans,
                    "code": file_res["content"],
                    "code_language": ext_lang,
                    "source_label": f"Sumber: OS File Reader ({resolved})",
                    "current_dir": str(resolved.parent),
                }
            return {
                "answer": file_res.get("error", "Gagal membaca file."),
                "code": "",
                "code_language": "plaintext",
                "source_label": f"Sumber: OS File Reader ({resolved})",
                "current_dir": cur_dir,
            }
        if explicit_abs_path:
            return {
                "answer": os_nav.describe_missing_path(explicit_abs_path),
                "code": "",
                "code_language": "plaintext",
                "source_label": f"Sumber: OS Navigator ({os_info['os_label']})",
                "current_dir": cur_dir,
            }

    # D. Pertanyaan spesifikasi komputer / laptop lokal
    if re.search(
        r"\b(spek\s+(?:laptop|komputer|pc)|spesifikasi\s+(?:laptop|komputer|pc)|ram\s+(?:saya|laptop|komputer)\s+berapa|"
        r"cpu\s+(?:saya|laptop)|gpu\s+(?:saya|laptop)|penyimpanan\s+(?:tersisa|laptop)|disk\s+(?:tersisa|usage))\b",
        msg_l,
    ):
        rep = sys_profiler.get_full_report(ollama_url=ollama_url)
        du = shutil.disk_usage(os_nav.home_dir)
        free_gb = round(du.free / (1024 ** 3), 1)
        total_disk_gb = round(du.total / (1024 ** 3), 1)
        rec = rep["recommendation"]
        ans = (
            f"**Spesifikasi Komputer Lokal Anda ({os_info['os_label']}):**\n"
            f"- **CPU**: `{rep['cpu']['model']}` ({rep['cpu']['logical_cores']} threads)\n"
            f"- **RAM**: `{rep['ram']['total_gb']} GB` total (`{rep['ram']['available_gb']} GB` tersedia)\n"
            f"- **GPU**: `{rep['gpu']['name']}` ({rep['gpu']['accelerator']})\n"
            f"- **Penyimpanan (`{os_nav.home_dir}`)**: `{free_gb} GB` bebas dari `{total_disk_gb} GB`\n"
            f"- **Tier & Rekomendasi Ollama**: `{rec['tier']}` → **`{rec['recommended_model']}`**"
        )
        return {
            "answer": ans,
            "code": "",
            "code_language": "plaintext",
            "source_label": f"Sumber: Local System Profiler ({os_info['os_label']})",
            "current_dir": cur_dir,
            "intent": "system_info",
        }

    return None


def try_handle_os_and_pc_query(
    ula: dict[str, Any],
    sid: str,
    message: str,
    context: dict[str, Any],
    session_mem: dict[str, Any],
    saved_images: list[dict[str, Any]],
    cache_threshold_mb: float,
    norm_mode: str,
    online_docs_enabled: bool,
    ollama_model: str,
    ollama_url: str | None,
    req_started: float,
    browser_task_pre: dict[str, Any] | None,
    recordings_query_pre: bool,
    agent_task_pre: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Menjalankan OS Navigator & Local PC Indexer (SQLite FTS5) lalu mengembalikan respons siap pakai."""
    if is_user_identity_query(message):
        return None
    msg_l = (message or "").lower()
    is_create_local_pre = bool(
        re.search(
            r"\b(?:buat(?:kan)?|bikin(?:kan)?|create|bangun|scaffold|mkdir)\s+"
            r"(?:(?:sebuah|beberapa|\d+)\s+)?(?:file|folder|direktori|dir|struktur|"
            r"[a-z0-9_/-]+\.[a-z0-9]{1,6})\b",
            msg_l,
        )
    )
    os_nav_hit = (
        None
        if (browser_task_pre or recordings_query_pre or agent_task_pre or is_create_local_pre)
        else _inspect_os_navigation_query(
            ula=ula,
            sid=sid,
            message=message,
            context=context,
            session_mem=session_mem,
            saved_images=saved_images,
            ollama_url=ollama_url,
        )
    )
    if (
        os_nav_hit is None
        and not saved_images
        and not browser_task_pre
        and not recordings_query_pre
        and not agent_task_pre
        and not is_create_local_pre
    ):
        ws_for_pc = context.get("workspacePath") or context.get("workspace_path")
        pc_hit = ula["pc_indexer"].answer_pc_query(message, extra_workspace=ws_for_pc)
        if pc_hit is not None:
            os_nav_hit = {
                "answer": pc_hit["answer"],
                "code": "",
                "code_language": "plaintext",
                "source_label": pc_hit["source_label"],
                "current_dir": session_mem.get("current_dir") or ws_for_pc or str(ula["os_nav"].home_dir),
                "intent": "local_pc_index",
            }
    if os_nav_hit is None:
        return None

    brain = ula["brain"]
    updated_sess = brain.record_turn(
        session_id=sid,
        user_message=message,
        assistant_answer=os_nav_hit["answer"],
        language=(
            os_nav_hit["code_language"]
            if os_nav_hit["code_language"] != "plaintext"
            else session_mem.get("last_language")
        ),
        intent="os_navigation",
        topic="file_io",
        attached_files=[],
        saved_images=[],
        code_snippet=os_nav_hit["code"],
    )
    c_stats = brain.get_cache_stats(threshold_mb=cache_threshold_mb)
    total_latency_ms = int((time.monotonic() - req_started) * 1000)
    return {
        "status": "ok",
        "needs_clarification": False,
        "can_learn": False,
        "answer": os_nav_hit["answer"],
        "code": os_nav_hit["code"],
        "code_language": os_nav_hit["code_language"],
        "proposed_change": None,
        "image_analyses": os_nav_hit.get("image_analyses", []),
        "web_references": [],
        "flags": {
            "engine_mode": norm_mode,
            "engine_used": "classic_local",
            "online_docs_enabled": bool(online_docs_enabled),
            "online_docs_used": False,
            "error_analyzer_hit": False,
            "ollama_model": ollama_model,
            "classic_latency_ms": total_latency_ms,
            "latency_ms": total_latency_ms,
        },
        "sources": [{"type": "os_navigator", "label": os_nav_hit["source_label"], "sdk_version": None, "score": 1.0}],
        "deprecated_warnings": [],
        "version_info": {"installed_sdk_version": None, "compatible": True},
        "brain_context": {
            "session_id": sid,
            "turns_count": len(updated_sess.get("messages", [])),
            "last_language": updated_sess.get("last_language"),
            "current_dir": os_nav_hit.get("current_dir") or updated_sess.get("current_dir"),
            "recent_files": [f["fileName"] for f in updated_sess.get("recent_files", [])[:4]],
            "cache_mb": c_stats["cache_mb"],
            "exceeds_threshold": c_stats["exceeds_threshold"],
            "threshold_mb": c_stats["threshold_mb"],
        },
        "analysis": {
            "language": os_nav_hit["code_language"],
            "language_confidence": 0.98,
            "language_source": "os_navigator",
            "intent": os_nav_hit.get("intent", "os_navigation"),
            "intent_confidence": 0.98,
            "topic": "file_io",
            "best_score": 1.0,
        },
    }

