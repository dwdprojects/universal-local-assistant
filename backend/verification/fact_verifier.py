"""Fact Verifier berbasis Symbol Index SDK Lokal (Bagian 2.2).

Mencocokkan simbol/API yang disebut dalam jawaban atau potongan kode dengan tabel `symbols`
dan `sdk_versions` di `IndexDatabase`:
- Menandai simbol yang terkonfirmasi ada di SDK versi aktif.
- Menandai simbol yang berstatus `deprecated` lengkap dengan saran penggantinya.
- Memverifikasi rentang `min_sdk_version` / `max_sdk_version` terhadap SDK lokal terpasang.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from accuracy.retriever import is_version_compatible
from db_manager import IndexDatabase


_BACKTICK_SYMBOL_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_.]{2,60})(?:\(\))?`")


@dataclass
class FactVerificationResult:
    """Hasil pemeriksaan fakta API terhadap indeks SDK lokal."""

    status: str  # 'passed' | 'warning' | 'unverified'
    language: str
    active_sdk_version: str
    verified_symbols: list[str] = field(default_factory=list)
    deprecated_symbols: list[dict[str, str]] = field(default_factory=list)
    version_issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "language": self.language,
            "active_sdk_version": self.active_sdk_version,
            "verified_symbols": self.verified_symbols,
            "deprecated_symbols": self.deprecated_symbols,
            "version_issues": self.version_issues,
        }


class FactVerifier:
    """Pemeriksa klaim API terhadap indeks simbol SDK lokal SQLite."""

    def __init__(self, db: IndexDatabase) -> None:
        self.db = db

    def get_active_sdk_version(self, language: str) -> str:
        norm = (language or "").strip().lower()
        if not norm or norm in ("general", "unknown"):
            return ""
        try:
            with self.db.connect() as conn:
                row = conn.execute(
                    "SELECT version FROM sdk_versions WHERE lower(language) = ?",
                    (norm,),
                ).fetchone()
                return str(row["version"]) if row and row["version"] else ""
        except Exception:
            return ""

    def verify(
        self,
        answer_text: str,
        code: str = "",
        language: str = "general",
        min_sdk_version: str = "",
        max_sdk_version: str = "",
    ) -> FactVerificationResult:
        """Memverifikasi simbol API & kesesuaian versi SDK aktif."""
        norm_lang = (language or "general").strip().lower()
        active_ver = self.get_active_sdk_version(norm_lang)

        verified_syms: list[str] = []
        deprecated_syms: list[dict[str, str]] = []
        version_issues: list[str] = []

        # 1. Cek kompatibilitas versi min/max SDK
        if active_ver and (min_sdk_version or max_sdk_version):
            ok_v, msg_v = is_version_compatible(active_ver, min_sdk_version, max_sdk_version)
            if not ok_v and msg_v:
                version_issues.append(msg_v)

        # 2. Ekstrak kandidat simbol API dari backtick jawaban + deklarasi kode
        candidates: list[str] = []
        for m in _BACKTICK_SYMBOL_RE.finditer(answer_text or ""):
            sym = m.group(1).split(".")[-1]
            if sym not in candidates:
                candidates.append(sym)
        for m in re.finditer(r"\b([A-Z][A-Za-z0-9_]{2,40})\b", code or ""):
            sym = m.group(1)
            if sym not in candidates:
                candidates.append(sym)

        if candidates and norm_lang not in ("", "general", "unknown"):
            try:
                with self.db.connect() as conn:
                    for sym in candidates[:20]:
                        row = conn.execute(
                            """
                            SELECT symbol_name, deprecated, deprecated_replacement, source_name, sdk_version
                            FROM symbols
                            WHERE lower(language) = ? AND lower(symbol_name) = lower(?)
                            LIMIT 1
                            """,
                            (norm_lang, sym),
                        ).fetchone()
                        if row:
                            verified_syms.append(str(row["symbol_name"]))
                            if row["deprecated"]:
                                deprecated_syms.append(
                                    {
                                        "symbol": str(row["symbol_name"]),
                                        "replacement": str(row["deprecated_replacement"] or "Gunakan API pengganti terbaru."),
                                        "source": str(row["source_name"] or "SDK Lokal"),
                                    }
                                )
            except Exception:
                pass

        if deprecated_syms or version_issues:
            status = "warning"
        elif verified_syms or not candidates:
            status = "passed"
        else:
            # Belum ada simbol SDK lokal terindeks untuk bahasa ini — tidak menuduh salah, tandai passed/unverified jujur
            status = "passed" if not active_ver else "unverified"

        return FactVerificationResult(
            status=status,
            language=norm_lang,
            active_sdk_version=active_ver,
            verified_symbols=verified_syms,
            deprecated_symbols=deprecated_syms,
            version_issues=version_issues,
        )

