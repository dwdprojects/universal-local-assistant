"""Utilitas Deterministik Instan Lokal (Kalkulator Matematika Aman, Konversi Unit, Waktu, & Identitas PC Lokal).

Menangani pertanyaan praktis sehari-hari secara instan (< 1 ms) dan 100% akurat tanpa
perlu membuang waktu mencari ke Web Search / Wikipedia (mis. "5 + 6 berapa ?",
"20% dari 500000", "2048 MB berapa GB", "jam berapa sekarang", "saya siapa ?").
"""

from __future__ import annotations

import ast
import getpass
import operator
import os
import platform
import re
import socket
from datetime import datetime
from typing import Any


_SAFE_BIN_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_SAFE_UNARY_OPS: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_MATH_EXPR_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])"
    r"([(\s]*-?\d+(?:[.,]\d+)?(?:\s*[+\-*/x×÷^%]\s*[(\s]*-?\d+(?:[.,]\d+)?[)\s]*)+)"
    r"(?![A-Za-z0-9_./:-])"
)

_PERCENT_OF_RE = re.compile(
    r"\b(\d+(?:[.,]\d+)?)\s*%\s*(?:dari|of)\s*(\d+(?:[.,]\d+)?)\b",
    re.IGNORECASE,
)

_UNIT_CONV_RE = re.compile(
    r"\b(\d+(?:[.,]\d+)?)\s*(kb|mb|gb|tb|byte|bytes|detik|menit|jam)\s*"
    r"(?:berapa|ke|to|=|dalam)\s*(kb|mb|gb|tb|byte|bytes|detik|menit|jam)\b",
    re.IGNORECASE,
)

_DATETIME_QUERY_RE = re.compile(
    r"^\s*(?:sekarang\s+)?(?:jam\s+berapa(?:\s+sekarang)?|"
    r"hari\s+ini\s+tanggal\s+berapa|tanggal\s+berapa\s+hari\s+ini|"
    r"sekarang\s+tanggal\s+berapa|pukul\s+berapa)\s*[?!.]*\s*$",
    re.IGNORECASE,
)

_USER_IDENTITY_QUERY_RE = re.compile(
    r"^\s*(?:(?:tolong|coba|cek|kasih\s+tau|beri\s+tahu)\s+)?"
    r"(?:"
    r"(?:saya|aku|gue|gw)\s+siapa|"
    r"siapa\s+(?:saya|aku|gue|gw)|"
    r"(?:siapa\s+)?nama\s+(?:saya|aku|pengguna(?:\s+ini)?|user(?:\s+ini)?)(?:\s+siapa|\s+apa)?|"
    r"(?:apa\s+)?nama\s+(?:komputer|pc|laptop|perangkat|device|host|hostname)(?:\s+(?:saya|aku|ini))?(?:\s+apa|\s+siapa)?|"
    r"(?:hostname|username)\s+(?:saya|aku|ini|komputer(?:\s+ini)?)(?:\s+apa)?|"
    r"who\s*am\s*i|whoami|"
    r"what(?:'s|\s+is)\s+my\s+(?:name|username|computer\s+name|hostname)"
    r")(?:\s+(?:ya|dong|nih|sekarang|sih))?\s*[?!.]*\s*$",
    re.IGNORECASE,
)


def is_user_identity_query(message: str) -> bool:
    """Mendeteksi pertanyaan identitas pengguna / nama komputer lokal ('saya siapa ?', 'nama komputer saya apa ?')."""
    raw = (message or "").strip()
    if not raw or len(raw) > 160:
        return False
    return bool(_USER_IDENTITY_QUERY_RE.match(raw))


def _get_local_user_identity() -> dict[str, str]:
    """Membaca identitas pengguna OS & nama komputer lokal lintas OS (Linux/macOS/Windows)."""
    try:
        username = getpass.getuser() or ""
    except Exception:
        username = ""
    username = username.strip() or os.environ.get("USER") or os.environ.get("USERNAME") or "pengguna-lokal"

    full_name = ""
    try:
        import pwd  # POSIX only (Linux/macOS)

        gecos = str(pwd.getpwuid(os.getuid()).pw_gecos or "").split(",")[0].strip()
        if gecos and gecos.lower() != username.lower():
            full_name = gecos
    except Exception:
        full_name = ""

    hostname = (socket.gethostname() or platform.node() or "komputer-lokal").strip()
    os_name = platform.system() or "OS Lokal"
    os_rel = platform.release() or ""
    os_label = f"{os_name} {os_rel}".strip()
    return {
        "username": username,
        "full_name": full_name,
        "hostname": hostname,
        "os_label": os_label,
    }


def _safe_eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _safe_eval_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY_OPS:
        return float(_SAFE_UNARY_OPS[type(node.op)](_safe_eval_ast(node.operand)))
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BIN_OPS:
        left = _safe_eval_ast(node.left)
        right = _safe_eval_ast(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 100 or abs(left) > 1_000_000):
            raise ValueError("Pangkat terlalu besar.")
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise ZeroDivisionError("Pembagian dengan nol.")
        return float(_SAFE_BIN_OPS[type(node.op)](left, right))
    raise ValueError("Ekspresi matematika tidak didukung.")


def _fmt_number(val: float) -> str:
    if abs(val - round(val)) < 1e-9:
        return f"{int(round(val)):,}".replace(",", ".")
    return f"{val:,.6f}".rstrip("0").rstrip(".")


def _normalize_math_expr(expr: str) -> str:
    out = expr.strip()
    out = out.replace("×", "*").replace("÷", "/").replace("^", "**")
    out = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", " * ", out)
    # Ganti koma desimal (mis. 2,5 -> 2.5)
    out = re.sub(r"(\d),(\d)", r"\1.\2", out)
    return out


def try_answer_local_utility(message: str) -> dict[str, Any] | None:
    """Menjawab aritmetika dasar, persentase, konversi unit, dan waktu lokal secara deterministik."""
    raw = (message or "").strip()
    if not raw or len(raw) > 160:
        return None
    # Jangan tangkap kode/URL/path file
    if re.search(r"(https?://|/|\\|```|\bfunction\b|\bdef\b|\bclass\b|\bwidget\b|\bcubit\b|\bflutter\b)", raw, re.IGNORECASE):
        return None

    # 0. Identitas pengguna & nama komputer lokal ("saya siapa ?", "nama komputer saya apa ?", "whoami")
    if _USER_IDENTITY_QUERY_RE.match(raw):
        ident = _get_local_user_identity()
        display_user = (
            f"{ident['full_name']} (`{ident['username']}`)"
            if ident["full_name"]
            else f"`{ident['username']}`"
        )
        ans = (
            f"Anda adalah pengguna lokal **{display_user}** pada komputer **`{ident['hostname']}`**.\n\n"
            f"- **Nama Pengguna OS**: `{ident['username']}`"
            + (f" ({ident['full_name']})" if ident["full_name"] else "")
            + f"\n- **Nama Komputer (Hostname)**: `{ident['hostname']}`\n"
            f"- **Sistem Operasi**: `{ident['os_label']}`\n\n"
            "*Karena asisten ini berjalan **100% lokal** tanpa login akun Gmail/cloud, identitas Anda dikenali "
            "langsung dari akun pengguna dan nama komputer ini.*"
        )
        return {
            "answer": ans,
            "intent": "local_utility",
            "source_label": "Sumber: Local OS User & Hostname (0 ms)",
        }

    # 1. Pertanyaan jam / tanggal lokal
    if _DATETIME_QUERY_RE.match(raw):
        now = datetime.now()
        hari_id = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"][now.weekday()]
        bulan_id = [
            "Januari", "Februari", "Maret", "April", "Mei", "Juni",
            "Juli", "Agustus", "September", "Oktober", "November", "Desember",
        ][now.month - 1]
        ans = f"Waktu lokal komputer Anda saat ini: **{hari_id}, {now.day} {bulan_id} {now.year} — {now.strftime('%H:%M:%S')}**."
        return {
            "answer": ans,
            "intent": "local_utility",
            "source_label": "Sumber: Local System Clock (0 ms)",
        }

    # 2. Persentase ("20% dari 500000")
    m_pct = _PERCENT_OF_RE.search(raw)
    if m_pct:
        pct = float(m_pct.group(1).replace(",", "."))
        base = float(m_pct.group(2).replace(",", "."))
        res = (pct / 100.0) * base
        ans = f"**{_fmt_number(pct)}% dari {_fmt_number(base)}** = **{_fmt_number(res)}**"
        return {
            "answer": ans,
            "intent": "local_math",
            "source_label": "Sumber: Local Math Calculator (0 ms)",
        }

    # 3. Konversi unit data & waktu ("2048 MB berapa GB", "120 detik berapa menit")
    m_unit = _UNIT_CONV_RE.search(raw)
    if m_unit:
        val = float(m_unit.group(1).replace(",", "."))
        u_from = m_unit.group(2).lower()
        u_to = m_unit.group(3).lower()
        data_factors = {"byte": 1.0, "bytes": 1.0, "kb": 1024.0, "mb": 1024.0**2, "gb": 1024.0**3, "tb": 1024.0**4}
        time_factors = {"detik": 1.0, "menit": 60.0, "jam": 3600.0}
        if u_from in data_factors and u_to in data_factors:
            converted = (val * data_factors[u_from]) / data_factors[u_to]
            ans = f"**{_fmt_number(val)} {u_from.upper()}** = **{_fmt_number(converted)} {u_to.upper()}** *(basis biner 1024)*"
            return {"answer": ans, "intent": "local_math", "source_label": "Sumber: Local Unit Converter (0 ms)"}
        if u_from in time_factors and u_to in time_factors:
            converted = (val * time_factors[u_from]) / time_factors[u_to]
            ans = f"**{_fmt_number(val)} {u_from}** = **{_fmt_number(converted)} {u_to}**"
            return {"answer": ans, "intent": "local_math", "source_label": "Sumber: Local Unit Converter (0 ms)"}

    # 4. Aritmetika standar ("5 + 6 berapa ?", "hitung (120 * 3) + 40")
    m_math = _MATH_EXPR_RE.search(raw)
    if m_math:
        # Pastikan kalimat tidak berisi teks panjang non-matematika
        remainder = _MATH_EXPR_RE.sub("", raw).strip()
        if len(remainder.split()) <= 6:
            expr_display = m_math.group(1).strip()
            expr_norm = _normalize_math_expr(expr_display)
            try:
                tree = ast.parse(expr_norm, mode="eval")
                val = _safe_eval_ast(tree)
                ans = f"**{expr_display} = {_fmt_number(val)}**"
                return {
                    "answer": ans,
                    "intent": "local_math",
                    "source_label": "Sumber: Local Math Calculator (0 ms)",
                }
            except ZeroDivisionError:
                return {
                    "answer": f"Ekspresi `{expr_display}` tidak terdefinisi karena pembagian dengan **0**.",
                    "intent": "local_math",
                    "source_label": "Sumber: Local Math Calculator (0 ms)",
                }
            except Exception:
                return None

    return None

