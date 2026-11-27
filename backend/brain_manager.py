"""Manajer Memori Lokal (`brain/`) dan Cache untuk Universal Local Coding Assistant.

Terinspirasi dari arsitektur `brain/` pada Antigravity IDE (100% lokal di disk):
  backend/data/brain/
  └── <session_id>/
      ├── session.json   # Riwayat percakapan, bahasa terakhir, file terakhir, topik, edit diterima
      └── media/         # Cache gambar/screenshot yang diunggah/di-paste di sesi tersebut

Fitur utama:
1. Mengingat konteks sesi coding aktif (bahasa, file yang baru dibahas/diubah, topik terakhir).
2. Menyimpan & mengelola sesi percakapan agar konteks tetap bertahan lintas reload VS Code.
3. Menghitung ukuran cache lokal secara akurat (session JSON, media gambar, execution.log, index.db).
4. Menyediakan fitur pembersihan cache per kategori (media, sesi lama, log, atau semua cache brain)
   tanpa pernah menghapus `knowledge_base.json` (pengetahuan utama & hasil Self-Learning tetap aman).
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dir_size_bytes(path: Path) -> int:
    """Menghitung ukuran total file dalam satu direktori (byte)."""
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return total


class BrainManager:
    """Penyimpanan memori sesi lokal (`brain/`) dan pengelola cache disk."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.brain_dir = self.data_dir / "brain"
        self.brain_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    @staticmethod
    def sanitize_session_id(session_id: str | None) -> str:
        """Memastikan session_id aman digunakan sebagai nama folder."""
        if not session_id:
            return f"session_{uuid.uuid4().hex[:10]}"
        cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", str(session_id))[:48]
        return cleaned or f"session_{uuid.uuid4().hex[:10]}"

    def _session_dir(self, session_id: str) -> Path:
        return self.brain_dir / self.sanitize_session_id(session_id)

    def _session_file(self, session_id: str) -> Path:
        return self._session_dir(session_id) / "session.json"

    def _default_session(self, session_id: str) -> dict[str, Any]:
        now = _utc_now()
        return {
            "session_id": session_id,
            "title": "Sesi Baru",
            "created_at": now,
            "updated_at": now,
            "last_language": None,
            "last_topic": None,
            "last_intent": None,
            "current_dir": None,
            "reference_projects": [],
            "recent_files": [],
            "accepted_files": [],
            "images": [],
            "messages": [],
        }

    def load_session(self, session_id: str) -> dict[str, Any]:
        """Membaca state sesi dari `brain/<session_id>/session.json` (atau buat baru)."""
        sid = self.sanitize_session_id(session_id)
        with self._lock:
            sfile = self._session_file(sid)
            if not sfile.exists():
                return self._default_session(sid)
            try:
                data = json.loads(sfile.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data.setdefault("session_id", sid)
                    data.setdefault("messages", [])
                    data.setdefault("recent_files", [])
                    data.setdefault("accepted_files", [])
                    data.setdefault("images", [])
                    return data
            except (OSError, json.JSONDecodeError):
                pass
            return self._default_session(sid)

    def _save_session(self, session_data: dict[str, Any]) -> None:
        sid = self.sanitize_session_id(session_data.get("session_id"))
        sdir = self._session_dir(sid)
        sdir.mkdir(parents=True, exist_ok=True)
        session_data["updated_at"] = _utc_now()
        sfile = sdir / "session.json"
        tmp = sdir / "session.json.tmp"
        tmp.write_text(json.dumps(session_data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(sfile)

    def save_media_image(
        self,
        session_id: str,
        file_name: str,
        data_base64: str,
        mime_type: str = "image/png",
    ) -> dict[str, Any]:
        """Menyimpan gambar/screenshot ke `brain/<session_id>/media/` secara lokal."""
        sid = self.sanitize_session_id(session_id)
        media_dir = self._session_dir(sid) / "media"
        media_dir.mkdir(parents=True, exist_ok=True)

        # Hapus prefix data URI jika ada (`data:image/png;base64,...`)
        raw_b64 = data_base64.split(",", 1)[1] if "," in data_base64 else data_base64
        raw_bytes = base64.b64decode(raw_b64)

        ext_map = {
            "image/png": ".png",
            "image/jpeg": ".jpg",
            "image/jpg": ".jpg",
            "image/webp": ".webp",
            "image/gif": ".gif",
            "image/bmp": ".bmp",
        }
        orig_ext = Path(file_name or "").suffix.lower()
        ext = orig_ext if orig_ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp") else ext_map.get(mime_type.lower(), ".png")
        safe_stem = re.sub(r"[^a-zA-Z0-9_-]", "_", Path(file_name or "screenshot").stem)[:32] or "screenshot"
        stored_name = f"{safe_stem}_{uuid.uuid4().hex[:8]}{ext}"
        target_path = media_dir / stored_name
        target_path.write_bytes(raw_bytes)

        return {
            "file_name": file_name or stored_name,
            "stored_name": stored_name,
            "file_path": str(target_path),
            "size_bytes": len(raw_bytes),
            "mime_type": mime_type,
            "saved_at": _utc_now(),
        }

    def record_turn(
        self,
        session_id: str,
        user_message: str,
        assistant_answer: str,
        language: str | None = None,
        intent: str | None = None,
        topic: str | None = None,
        attached_files: list[dict[str, Any]] | None = None,
        saved_images: list[dict[str, Any]] | None = None,
        code_snippet: str = "",
    ) -> dict[str, Any]:
        """Mencatat satu giliran percakapan ke `brain/<session_id>/session.json`."""
        sid = self.sanitize_session_id(session_id)
        with self._lock:
            session = self.load_session(sid)

            # Set judul sesi dari pertanyaan pertama yang bermakna
            if not session["messages"] and user_message.strip():
                session["title"] = user_message.strip()[:64]

            if language and language != "unknown":
                session["last_language"] = language
            if intent:
                session["last_intent"] = intent
            if topic and topic != "general":
                session["last_topic"] = topic

            # Catat file yang baru dibahas / di-mention
            for f in attached_files or []:
                fpath = str(f.get("filePath") or f.get("file_path") or "")
                fname = str(f.get("fileName") or f.get("file_name") or Path(fpath).name)
                if fpath:
                    entry = {
                        "fileName": fname,
                        "relativePath": str(f.get("relativePath") or fname),
                        "filePath": fpath,
                        "languageId": str(f.get("languageId") or ""),
                    }
                    # Pindahkan ke urutan teratas (terbaru)
                    session["recent_files"] = [
                        item for item in session["recent_files"] if item.get("filePath") != fpath
                    ]
                    session["recent_files"].insert(0, entry)
                    session["recent_files"] = session["recent_files"][:12]

            for img in saved_images or []:
                session["images"].insert(0, img)
                session["images"] = session["images"][:20]

            session["messages"].append(
                {
                    "timestamp": _utc_now(),
                    "user": user_message[:1500],
                    "assistant": assistant_answer[:2000],
                    "language": language or "unknown",
                    "intent": intent or "general_qa",
                    "topic": topic or "general",
                    "has_code": bool(code_snippet.strip()),
                    "code_excerpt": (code_snippet or "")[:1200],
                    "files": [f.get("fileName") for f in (attached_files or []) if f.get("fileName")],
                    "images": [img.get("file_name") for img in (saved_images or [])],
                }
            )
            # Batasi 60 giliran terakhir per sesi agar file JSON tetap ringan
            session["messages"] = session["messages"][-60:]
            self._save_session(session)
            return session

    def record_accepted_file(self, session_id: str, file_path: str, mode: str) -> dict[str, Any]:
        """Mencatat file yang baru dibuat/diubah dan disetujui (Accept) user."""
        sid = self.sanitize_session_id(session_id)
        with self._lock:
            session = self.load_session(sid)
            item = {
                "filePath": file_path,
                "fileName": Path(file_path).name,
                "mode": mode,
                "accepted_at": _utc_now(),
            }
            session["accepted_files"] = [
                x for x in session["accepted_files"] if x.get("filePath") != file_path
            ]
            session["accepted_files"].insert(0, item)
            session["accepted_files"] = session["accepted_files"][:15]
            self._save_session(session)
            return session

    def set_current_dir(
        self, session_id: str, dir_path: str, project_info: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Menyimpan posisi folder OS aktif (`current_dir`) ke memori sesi Brain."""
        sid = self.sanitize_session_id(session_id)
        with self._lock:
            session = self.load_session(sid)
            session["current_dir"] = str(Path(dir_path).expanduser().resolve())
            if project_info:
                refs = list(session.get("reference_projects") or [])
                refs = [r for r in refs if r.get("path") != project_info.get("path")]
                refs.insert(
                    0,
                    {
                        "name": project_info.get("name"),
                        "path": project_info.get("path"),
                        "project_type": project_info.get("project_type"),
                        "language": project_info.get("language"),
                    },
                )
                session["reference_projects"] = refs[:10]
            self._save_session(session)
            return session

    def get_session_memory_summary(self, session_id: str) -> dict[str, Any]:
        """Mengembalikan ringkasan memori sesi untuk dipakai sebagai konteks follow-up."""
        session = self.load_session(session_id)
        recent_msgs = session.get("messages", [])[-5:]
        last_code_excerpt = ""
        for m in reversed(recent_msgs):
            if m.get("code_excerpt"):
                last_code_excerpt = str(m["code_excerpt"])
                break
        return {
            "session_id": session["session_id"],
            "title": session.get("title", "Sesi Baru"),
            "turns_count": len(session.get("messages", [])),
            "last_language": session.get("last_language"),
            "last_topic": session.get("last_topic"),
            "last_intent": session.get("last_intent"),
            "last_code_excerpt": last_code_excerpt,
            "current_dir": session.get("current_dir"),
            "reference_projects": session.get("reference_projects", [])[:5],
            "recent_files": session.get("recent_files", [])[:5],
            "accepted_files": session.get("accepted_files", [])[:5],
            "images_count": len(session.get("images", [])),
            "recent_messages": recent_msgs,
        }

    def list_sessions(self) -> list[dict[str, Any]]:
        """Mendaftar seluruh sesi brain yang tersimpan, diurutkan dari terbaru."""
        with self._lock:
            items: list[dict[str, Any]] = []
            if not self.brain_dir.exists():
                return items
            for sdir in self.brain_dir.iterdir():
                if not sdir.is_dir():
                    continue
                sfile = sdir / "session.json"
                size_bytes = _dir_size_bytes(sdir)
                media_bytes = _dir_size_bytes(sdir / "media")
                data = self.load_session(sdir.name) if sfile.exists() else self._default_session(sdir.name)
                items.append(
                    {
                        "session_id": sdir.name,
                        "title": data.get("title", sdir.name),
                        "updated_at": data.get("updated_at", ""),
                        "last_language": data.get("last_language"),
                        "turns_count": len(data.get("messages", [])),
                        "images_count": len(data.get("images", [])),
                        "size_bytes": size_bytes,
                        "media_bytes": media_bytes,
                    }
                )
            items.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
            return items

    def delete_session(self, session_id: str) -> bool:
        """Menghapus satu folder sesi brain beserta media cache-nya."""
        sid = self.sanitize_session_id(session_id)
        with self._lock:
            sdir = self._session_dir(sid)
            if sdir.exists() and sdir.is_dir():
                shutil.rmtree(sdir, ignore_errors=True)
                return True
            return False

    def get_cache_stats(self, threshold_mb: float = 200.0) -> dict[str, Any]:
        """Menghitung ukuran riil cache lokal (brain sessions, media gambar, log, index.db)."""
        with self._lock:
            sessions_bytes = 0
            media_bytes = 0
            sessions_count = 0
            media_files_count = 0

            if self.brain_dir.exists():
                for sdir in self.brain_dir.iterdir():
                    if not sdir.is_dir():
                        continue
                    if sdir.name == "web_cache":
                        for wf in sdir.rglob("*"):
                            if wf.is_file():
                                media_files_count += 1
                                media_bytes += wf.stat().st_size
                        continue
                    sessions_count += 1
                    sfile = sdir / "session.json"
                    if sfile.exists():
                        sessions_bytes += sfile.stat().st_size
                    mdir = sdir / "media"
                    if mdir.exists():
                        for mf in mdir.rglob("*"):
                            if mf.is_file():
                                media_files_count += 1
                                media_bytes += mf.stat().st_size

            log_file = self.data_dir / "execution.log"
            logs_bytes = log_file.stat().st_size if log_file.exists() else 0
            for rotated in self.data_dir.glob("execution.log.*"):
                if rotated.is_file():
                    try:
                        logs_bytes += rotated.stat().st_size
                    except OSError:
                        pass

            recordings_dir = self.data_dir / "browser_recordings"
            recordings_bytes = _dir_size_bytes(recordings_dir)
            artifacts_dir = self.data_dir / "html_artifacts"
            artifacts_bytes = _dir_size_bytes(artifacts_dir)

            index_db = self.data_dir / "index.db"
            index_bytes = sum(
                p.stat().st_size
                for p in (
                    index_db,
                    self.data_dir / "index.db-wal",
                    self.data_dir / "index.db-shm",
                )
                if p.exists()
            )

            # Total cache yang aman dibersihkan = brain sessions + media + recordings + html artifacts + log
            cache_bytes = sessions_bytes + media_bytes + logs_bytes + recordings_bytes + artifacts_bytes
            total_data_bytes = cache_bytes + index_bytes
            exact_cache_mb = cache_bytes / (1024 * 1024)
            cache_mb = round(exact_cache_mb, 2)
            total_mb = round(total_data_bytes / (1024 * 1024), 2)

            return {
                "brain_dir": str(self.brain_dir),
                "sessions_count": sessions_count,
                "media_files_count": media_files_count,
                "sessions_bytes": sessions_bytes,
                "media_bytes": media_bytes,
                "recordings_bytes": recordings_bytes,
                "artifacts_bytes": artifacts_bytes,
                "logs_bytes": logs_bytes,
                "index_db_bytes": index_bytes,
                "cache_bytes": cache_bytes,
                "cache_mb": cache_mb,
                "total_data_bytes": total_data_bytes,
                "total_data_mb": total_mb,
                "threshold_mb": threshold_mb,
                "exceeds_threshold": exact_cache_mb >= float(threshold_mb),
            }

    def clear_cache(
        self,
        scope: str = "all_cache",
        keep_session_id: str | None = None,
    ) -> dict[str, Any]:
        """Membersihkan cache lokal secara selektif tanpa menyentuh `knowledge_base.json`.

        scope:
        - 'media'      : hanya hapus gambar/screenshot di `brain/*/media/` & `web_cache/`
        - 'sessions'   : hapus seluruh sesi lama (kecuali `keep_session_id` bila diberikan)
        - 'logs'       : kosongkan `data/execution.log` & arsip rotasinya
        - 'recordings' : hapus rekaman `data/browser_recordings/`
        - 'artifacts'  : hapus laporan `data/html_artifacts/`
        - 'all_cache'  : bersihkan seluruh kategori di atas sekaligus
        """
        before = self.get_cache_stats()
        keep_sid = self.sanitize_session_id(keep_session_id) if keep_session_id else None
        removed_files = 0
        removed_sessions = 0

        with self._lock:
            if scope in ("media", "all_cache") and self.brain_dir.exists():
                web_cache = self.brain_dir / "web_cache"
                if web_cache.exists() and web_cache.is_dir():
                    for wf in list(web_cache.rglob("*")):
                        if wf.is_file():
                            wf.unlink(missing_ok=True)
                            removed_files += 1
                for sdir in self.brain_dir.iterdir():
                    if sdir.name == "web_cache":
                        continue
                    mdir = sdir / "media"
                    if mdir.exists() and mdir.is_dir():
                        for mf in list(mdir.rglob("*")):
                            if mf.is_file():
                                mf.unlink(missing_ok=True)
                                removed_files += 1
                        # Bersihkan daftar gambar di session.json
                        if sdir.is_dir() and (sdir / "session.json").exists():
                            data = self.load_session(sdir.name)
                            data["images"] = []
                            self._save_session(data)

            if scope in ("sessions", "all_cache") and self.brain_dir.exists():
                for sdir in list(self.brain_dir.iterdir()):
                    if not sdir.is_dir() or sdir.name == "web_cache":
                        continue
                    if keep_sid and sdir.name == keep_sid and scope == "sessions":
                        continue
                    shutil.rmtree(sdir, ignore_errors=True)
                    removed_sessions += 1

            if scope in ("recordings", "all_cache"):
                rec_dir = self.data_dir / "browser_recordings"
                if rec_dir.exists() and rec_dir.is_dir():
                    for item in list(rec_dir.iterdir()):
                        if item.is_dir():
                            shutil.rmtree(item, ignore_errors=True)
                            removed_files += 1
                        elif item.is_file():
                            item.unlink(missing_ok=True)
                            removed_files += 1

            if scope in ("artifacts", "all_cache"):
                art_dir = self.data_dir / "html_artifacts"
                if art_dir.exists() and art_dir.is_dir():
                    for item in list(art_dir.iterdir()):
                        if item.is_dir():
                            shutil.rmtree(item, ignore_errors=True)
                            removed_files += 1
                        elif item.is_file():
                            item.unlink(missing_ok=True)
                            removed_files += 1

            if scope in ("logs", "all_cache"):
                log_file = self.data_dir / "execution.log"
                if log_file.exists():
                    try:
                        log_file.write_text("", encoding="utf-8")
                    except OSError:
                        pass
                for rotated in self.data_dir.glob("execution.log.*"):
                    try:
                        rotated.unlink(missing_ok=True)
                        removed_files += 1
                    except OSError:
                        pass

        after = self.get_cache_stats()
        freed_bytes = max(0, before["cache_bytes"] - after["cache_bytes"])
        return {
            "status": "ok",
            "scope": scope,
            "removed_files": removed_files,
            "removed_sessions": removed_sessions,
            "freed_bytes": freed_bytes,
            "freed_mb": round(freed_bytes / (1024 * 1024), 2),
            "stats_after": after,
        }

    def auto_prune(
        self,
        max_sessions: int = 50,
        max_session_age_days: int = 60,
        max_recordings: int = 25,
        max_artifacts: int = 50,
        keep_session_id: str | None = None,
    ) -> dict[str, Any]:
        """Pemeliharaan retensi otomatis agar disk `backend/data/` tetap terkendali jangka panjang."""
        keep_sid = self.sanitize_session_id(keep_session_id) if keep_session_id else None
        cutoff_dt = datetime.now(timezone.utc) - timedelta(days=max(1, int(max_session_age_days)))
        cutoff_ts = time.time() - max(1, int(max_session_age_days)) * 86400
        pruned_sessions = 0
        pruned_recordings = 0
        pruned_artifacts = 0

        with self._lock:
            # 1. Pangkas sesi brain lama (> max_session_age_days atau di luar max_sessions terbaru)
            if self.brain_dir.exists():
                session_entries: list[tuple[float, Path]] = []
                for sdir in self.brain_dir.iterdir():
                    if not sdir.is_dir() or sdir.name == "web_cache":
                        continue
                    if keep_sid and sdir.name == keep_sid:
                        continue
                    sfile = sdir / "session.json"
                    try:
                        ts = sfile.stat().st_mtime if sfile.exists() else sdir.stat().st_mtime
                    except OSError:
                        ts = 0.0
                    # Jika tersedia updated_at di session.json, pakai bila valid
                    if sfile.exists():
                        try:
                            meta = json.loads(sfile.read_text(encoding="utf-8"))
                            raw_u = str(meta.get("updated_at") or "")
                            if raw_u:
                                dt = datetime.fromisoformat(raw_u.replace("Z", "+00:00"))
                                if dt.tzinfo is None:
                                    dt = dt.replace(tzinfo=timezone.utc)
                                ts = dt.timestamp()
                        except Exception:
                            pass
                    session_entries.append((ts, sdir))

                session_entries.sort(key=lambda x: x[0], reverse=True)
                for idx, (ts, sdir) in enumerate(session_entries):
                    if idx >= max(5, int(max_sessions)) or ts < cutoff_dt.timestamp():
                        shutil.rmtree(sdir, ignore_errors=True)
                        pruned_sessions += 1

            # 2. Batasi jumlah folder/file rekaman browser
            rec_dir = self.data_dir / "browser_recordings"
            if rec_dir.exists() and rec_dir.is_dir():
                rec_items: list[tuple[float, Path]] = []
                for item in rec_dir.iterdir():
                    try:
                        rec_items.append((item.stat().st_mtime, item))
                    except OSError:
                        continue
                rec_items.sort(key=lambda x: x[0], reverse=True)
                for idx, (ts, item) in enumerate(rec_items):
                    if idx >= max(5, int(max_recordings)) or ts < cutoff_ts:
                        if item.is_dir():
                            shutil.rmtree(item, ignore_errors=True)
                        else:
                            item.unlink(missing_ok=True)
                        pruned_recordings += 1

            # 3. Batasi jumlah file html_artifacts
            art_dir = self.data_dir / "html_artifacts"
            if art_dir.exists() and art_dir.is_dir():
                art_items: list[tuple[float, Path]] = []
                for item in art_dir.iterdir():
                    try:
                        art_items.append((item.stat().st_mtime, item))
                    except OSError:
                        continue
                art_items.sort(key=lambda x: x[0], reverse=True)
                for idx, (ts, item) in enumerate(art_items):
                    if idx >= max(10, int(max_artifacts)) or ts < cutoff_ts:
                        if item.is_dir():
                            shutil.rmtree(item, ignore_errors=True)
                        else:
                            item.unlink(missing_ok=True)
                        pruned_artifacts += 1

        return {
            "pruned_sessions": pruned_sessions,
            "pruned_recordings": pruned_recordings,
            "pruned_artifacts": pruned_artifacts,
            "total_pruned": pruned_sessions + pruned_recordings + pruned_artifacts,
        }
