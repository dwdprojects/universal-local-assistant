"""Utilitas Deterministik Instan Lokal (Kalkulator Matematika Aman, Konversi Unit, & Waktu Lokal).

Menangani pertanyaan praktis sehari-hari secara instan (< 1 ms) dan 100% akurat tanpa
perlu membuang waktu mencari ke Web Search / Wikipedia (mis. "5 + 6 berapa ?",
"20% dari 500000", "2048 MB berapa GB", "jam berapa sekarang").
"""

from __future__ import annotations

import ast
import operator
import re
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

