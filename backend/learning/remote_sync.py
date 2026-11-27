"""Safe Remote Knowledge Pull & Non-Destructive Merge dari GitHub (Opsi A Auto-Sync).

Menarik hasil pembelajaran otomatis GitHub Actions (`backend/knowledge_base.json` &
`backend/eval/learning_history.json`) tanpa pernah:
- Menimpa entri `self_learned` lokal milik pengguna.
- Menimbulkan merge conflict pada perubahan lokal yang belum di-commit.
- Menjalankan perintah shell tidak aman (selalu `shell=False` dengan argumen eksplisit).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from knowledge_base import KnowledgeBase


def merge_remote_kb_data(
    kb: KnowledgeBase,
    remote_data: dict[str, Any],
) -> dict[str, Any]:
    """Menggabungkan entri terverifikasi dari KB remote ke KB lokal secara non-destruktif."""
    if not isinstance(remote_data, dict):
        return {"ok": False, "error": "Format remote knowledge_base.json tidak valid."}

    local_entries = list(kb.data.get("entries", []))
    local_by_id: dict[str, int] = {
        str(e.get("id") or ""): idx
        for idx, e in enumerate(local_entries)
        if e.get("id")
    }

    added_ids: list[str] = []
    updated_ids: list[str] = []
    skipped_unverified = 0

    for r_entry in remote_data.get("entries") or []:
        if not isinstance(r_entry, dict):
            continue
        eid = str(r_entry.get("id") or "").strip()
        if not eid:
            continue
        # Hanya terima entri remote yang berstatus verified=True
        if not bool(r_entry.get("verified", True)):
            skipped_unverified += 1
            continue

        if eid not in local_by_id:
            local_entries.append(dict(r_entry))
            local_by_id[eid] = len(local_entries) - 1
            added_ids.append(eid)
        else:
            idx = local_by_id[eid]
            cur_entry = local_entries[idx]
            # Jangan pernah menimpa entri yang diajarkan manual oleh user di laptop lokal!
            cur_tags = set(cur_entry.get("tags") or [])
            if "self_learned" in cur_tags and "continuous_learned" not in cur_tags:
                continue
            # Perbarui bila isi answer/code berubah pada entri resmi/continuous_learned
            if (
                cur_entry.get("answer") != r_entry.get("answer")
                or cur_entry.get("code_snippet") != r_entry.get("code_snippet")
            ):
                local_entries[idx] = dict(r_entry)
                updated_ids.append(eid)

    # Gabungkan definisi bahasa baru (jika ada) tanpa menghapus bahasa lokal
    local_langs = dict(kb.data.get("languages") or {})
    added_langs: list[str] = []
    for lkey, lmeta in (remote_data.get("languages") or {}).items():
        if lkey not in local_langs and isinstance(lmeta, dict):
            local_langs[lkey] = lmeta
            added_langs.append(str(lkey))

    if added_ids or updated_ids or added_langs:
        kb.data["entries"] = local_entries
        kb.data["languages"] = local_langs
        kb._save_atomic()

    return {
        "ok": True,
        "added_count": len(added_ids),
        "updated_count": len(updated_ids),
        "added_ids": added_ids,
        "updated_ids": updated_ids,
        "added_languages": added_langs,
        "skipped_unverified": skipped_unverified,
        "total_entries": len(local_entries),
    }


class RemoteKnowledgeSyncer:
    """Penarik & penggabung pengetahuan terverifikasi dari GitHub remote secara aman."""

    def __init__(self, repo_root: str | Path, kb: KnowledgeBase) -> None:
        self.repo_root = Path(repo_root)
        self.kb = kb

    def _run_git(self, args: list[str], timeout: int = 25) -> tuple[bool, str, str]:
        try:
            proc = subprocess.run(
                ["git", *args],
                cwd=str(self.repo_root),
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
            )
            return proc.returncode == 0, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired:
            return False, "", f"Perintah git melebihi timeout ({timeout}s)."
        except Exception as exc:
            return False, "", str(exc)

    def pull_from_github(
        self,
        remote: str = "origin",
        branch: str = "main",
        kb_rel_path: str = "backend/knowledge_base.json",
        history_rel_path: str = "backend/eval/learning_history.json",
    ) -> dict[str, Any]:
        """Fetch dari GitHub remote lalu non-destructive merge `knowledge_base.json` tanpa konflik git."""
        if not (self.repo_root / ".git").exists():
            return {
                "ok": False,
                "error": f"Folder `{self.repo_root}` bukan repositori Git.",
                "solution": "Pastikan proyek berada di repositori Git yang terhubung ke GitHub.",
            }

        ok_fetch, _out_f, err_f = self._run_git(["fetch", remote, branch], timeout=30)
        if not ok_fetch:
            return {
                "ok": False,
                "error": f"Gagal fetch dari `{remote}/{branch}`: {err_f.strip() or 'periksa koneksi internet / SSH key.'}",
                "solution": "Pastikan koneksi internet aktif dan remote GitHub dapat diakses.",
            }

        ok_show, raw_kb_json, err_show = self._run_git(["show", f"{remote}/{branch}:{kb_rel_path}"], timeout=15)
        if not ok_show or not raw_kb_json.strip():
            return {
                "ok": False,
                "error": f"Tidak menemukan `{kb_rel_path}` pada `{remote}/{branch}`: {err_show.strip()}",
            }

        try:
            remote_kb_data = json.loads(raw_kb_json)
        except json.JSONDecodeError as exc:
            return {"ok": False, "error": f"Remote knowledge_base.json bukan JSON valid: {exc}"}

        merge_res = merge_remote_kb_data(self.kb, remote_kb_data)

        # Ambil juga ringkasan riwayat learning dari GitHub Actions bila tersedia
        latest_ci_run = None
        ok_hist, raw_hist, _ = self._run_git(["show", f"{remote}/{branch}:{history_rel_path}"], timeout=10)
        if ok_hist and raw_hist.strip():
            try:
                hist_list = json.loads(raw_hist)
                if isinstance(hist_list, list) and hist_list:
                    latest_ci_run = hist_list[-1]
            except Exception:
                pass

        return {
            "ok": bool(merge_res.get("ok")),
            "remote": f"{remote}/{branch}",
            "latest_ci_run": latest_ci_run,
            **merge_res,
        }

