"""Penganalisis Gambar & OCR 100% Lokal Lintas OS (Linux, Windows, macOS).

Menggunakan:
1. RapidOCR ONNX (`rapidocr-onnxruntime`, pure pip wheel di `.venv`) sebagai mesin OCR utama
   100% offline lintas OS (Linux/Windows/macOS) tanpa perlu install `apt`/`brew`/`exe` manual.
2. Fallback otomatis ke binary `tesseract` lokal bila tersedia di OS.
3. Olah citra cerdas (`Pillow` + `NumPy`) dengan pra-pemrosesan Dark Mode (upscale +
   kontras/inversi otomatis) agar teks kecil pada screenshot IDE/HP terbaca jauh lebih tajam.
4. Interpreter data terstruktur: mengenali daftar file kode, perubahan diff (`+N -M`),
   tombol UI, pesan error/exception, angka/data, serta metadata visual (tema & palet HEX).
"""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

try:
    from PIL import ExifTags, Image, ImageOps
except ImportError:  # pragma: no cover
    ExifTags = None  # type: ignore[assignment]
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

try:
    from rapidocr_onnxruntime import RapidOCR as _RapidOCRClass
except ImportError:
    _RapidOCRClass = None  # type: ignore[assignment]


_FILE_NAME_RE = re.compile(
    r"\b([A-Za-z0-9_.-]+\.(?:py|dart|kt|kts|java|html|htm|css|scss|js|jsx|ts|tsx|"
    r"go|rs|json|yaml|yml|xml|md|txt|sql|php|swift|gradle|sh|vsix))\b",
    re.IGNORECASE,
)
_DIFF_STAT_RE = re.compile(r"([+-]\d+)\s*([+-]\d+)?")
_ERROR_KW_RE = re.compile(
    r"\b(error|exception|traceback|renderflex|overflowed|unbounded|failed|fatal|"
    r"nullpointer|unresolved|syntaxerror|typeerror|assertion|errno|404|500|403|401)\b",
    re.IGNORECASE,
)
_UI_ACTION_RE = re.compile(
    r"\b(accept all|reject all|accept file|accept|reject|save|cancel|submit|login|"
    r"sign in|retry|continue|files with changes|review changes|diff|copy|start|stop)\b",
    re.IGNORECASE,
)


class LocalImageAnalyzer:
    """Analyzer gambar & OCR lokal lintas OS berbasis RapidOCR + Pillow + NumPy."""

    def __init__(self) -> None:
        self._rapid_ocr: Any = None
        self._rapid_init_failed = False
        self.tesseract_bin = self._find_tesseract()

    @staticmethod
    def _find_tesseract() -> str | None:
        found = shutil.which("tesseract")
        if found:
            return found
        # Lokasi umum Tesseract di Windows & macOS Homebrew jika tidak masuk PATH
        candidates = [
            Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
            Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
            Path("/opt/homebrew/bin/tesseract"),
            Path("/usr/local/bin/tesseract"),
        ]
        for c in candidates:
            if c.exists() and c.is_file():
                return str(c)
        return None

    def _get_rapid_ocr(self) -> Any:
        if _RapidOCRClass is None or self._rapid_init_failed:
            return None
        if self._rapid_ocr is None:
            try:
                self._rapid_ocr = _RapidOCRClass()
            except Exception:
                self._rapid_init_failed = True
                return None
        return self._rapid_ocr

    def get_ocr_engine_name(self) -> str:
        if _RapidOCRClass is not None and not self._rapid_init_failed:
            return "RapidOCR (ONNX Lintas OS)"
        self.tesseract_bin = self._find_tesseract()
        if self.tesseract_bin:
            return "Tesseract OCR Lokal"
        return "none"

    def is_ocr_available(self) -> bool:
        return self.get_ocr_engine_name() != "none"

    @staticmethod
    def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
        return "#{:02x}{:02x}{:02x}".format(
            max(0, min(255, int(rgb[0]))),
            max(0, min(255, int(rgb[1]))),
            max(0, min(255, int(rgb[2]))),
        )

    @staticmethod
    def _rgb_to_color_name_id(rgb: tuple[int, int, int]) -> str:
        """Mengonversi nilai RGB ke nama warna Bahasa Indonesia yang mudah dipahami."""
        r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
        mx, mn = max(r, g, b), min(r, g, b)
        diff = mx - mn
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        if lum < 35:
            return "hitam/sangat gelap"
        if lum > 225 and diff < 25:
            return "putih/sangat terang"
        if diff < 22:
            return "abu gelap" if lum < 115 else "abu terang"
        if r >= g and r >= b:
            if g > 160 and b < 95:
                return "kuning"
            if g > 95 and b < 80:
                return "oranye/cokelat" if lum < 140 else "oranye"
            if b > 120:
                return "merah muda/magenta"
            return "merah tua" if lum < 100 else "merah"
        if g >= r and g >= b:
            if b > 140 and r < 90:
                return "toska/cyan"
            return "hijau tua" if lum < 100 else "hijau"
        if r > 120 and g < 100:
            return "ungu"
        return "biru tua" if lum < 105 else "biru"

    @staticmethod
    def _extract_exif_summary(img: Any) -> dict[str, str]:
        """Membaca metadata EXIF dasar secara aman (kamera, tanggal foto, software) 100% offline."""
        if ExifTags is None:
            return {}
        wanted = {
            "Make": "kamera_merek",
            "Model": "kamera_model",
            "DateTimeOriginal": "waktu_ambil",
            "DateTime": "waktu_file",
            "Software": "aplikasi",
        }
        out: dict[str, str] = {}
        try:
            exif_data = img.getexif()
            if not exif_data:
                return {}
            for tag_id, val in exif_data.items():
                tag_name = ExifTags.TAGS.get(tag_id, "")
                key = wanted.get(str(tag_name))
                if not key:
                    continue
                clean = str(val).strip().replace("\x00", "")
                if clean and key not in out:
                    out[key] = clean[:80]
        except Exception:
            return {}
        return out

    @staticmethod
    def _group_ocr_boxes_to_lines(raw_result: list[Any]) -> list[str]:
        """Mengelompokkan hasil deteksi RapidOCR ke urutan baris baca (atas->bawah, kiri->kanan)."""
        items: list[tuple[float, float, float, str]] = []
        for entry in raw_result or []:
            if not entry or len(entry) < 2:
                continue
            box = entry[0]
            text = str(entry[1]).strip()
            conf = float(entry[2]) if len(entry) >= 3 and entry[2] is not None else 1.0
            if not text or conf < 0.35:
                continue
            try:
                ys = [float(pt[1]) for pt in box]
                xs = [float(pt[0]) for pt in box]
                y_center = sum(ys) / len(ys)
                x_left = min(xs)
                box_h = max(ys) - min(ys)
                items.append((y_center, x_left, box_h, text))
            except Exception:
                items.append((0.0, 0.0, 14.0, text))

        if not items:
            return []

        items.sort(key=lambda t: (t[0], t[1]))
        lines: list[list[tuple[float, float, float, str]]] = []
        for item in items:
            if not lines:
                lines.append([item])
                continue
            prev_row = lines[-1]
            avg_y = sum(p[0] for p in prev_row) / len(prev_row)
            avg_h = max(10.0, sum(p[2] for p in prev_row) / len(prev_row))
            if abs(item[0] - avg_y) <= max(10.0, avg_h * 0.65):
                prev_row.append(item)
            else:
                lines.append([item])

        merged: list[str] = []
        for row in lines:
            row.sort(key=lambda t: t[1])
            line_text = " ".join(t[3] for t in row).strip()
            if line_text:
                merged.append(line_text)
        return merged

    def _run_rapid_ocr(self, rgb_img: Any, theme: str) -> list[str]:
        engine = self._get_rapid_ocr()
        if engine is None or Image is None:
            return []

        def _extract(pil_im: Any) -> list[str]:
            try:
                res, _ = engine(np.asarray(pil_im))
                return self._group_ocr_boxes_to_lines(res or [])
            except Exception:
                return []

        # Upscale gambar kecil/sedang (mis. screenshot UI 800x350) agar teks font kecil terbaca akurat
        w, h = rgb_img.size
        work_img = rgb_img
        if max(w, h) < 1600:
            scale = min(2.2, 1600.0 / max(1, max(w, h)))
            if scale > 1.15:
                resample = getattr(Image, "Resampling", Image).LANCZOS
                work_img = rgb_img.resize((int(w * scale), int(h * scale)), resample)

        best_lines = _extract(work_img)

        # Untuk screenshot Dark Mode, coba juga versi inversi + autocontrast jika hasil pertama sedikit
        if theme == "Dark Mode" and ImageOps is not None:
            best_chars = sum(len(ln) for ln in best_lines)
            if len(best_lines) < 5 or best_chars < 60:
                gray = ImageOps.grayscale(work_img)
                inv = ImageOps.autocontrast(ImageOps.invert(gray), cutoff=1).convert("RGB")
                inv_lines = _extract(inv)
                if sum(len(ln) for ln in inv_lines) > best_chars:
                    best_lines = inv_lines

        return best_lines

    def _run_tesseract_ocr(self, image_path: Path) -> list[str]:
        self.tesseract_bin = self._find_tesseract()
        if not self.tesseract_bin:
            return []
        try:
            proc = subprocess.run(
                [self.tesseract_bin, str(image_path), "stdout", "--psm", "6"],
                capture_output=True,
                text=True,
                timeout=12,
                shell=False,
            )
            if proc.returncode == 0:
                return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        except Exception:
            pass
        return []

    @staticmethod
    def _interpret_extracted_text(ocr_lines: list[str], red_ratio: float) -> dict[str, Any]:
        """Mengubah baris teks mentah OCR menjadi ringkasan data terstruktur."""
        full_text = "\n".join(ocr_lines)
        files_found: list[str] = []
        for m in _FILE_NAME_RE.finditer(full_text):
            fn = m.group(1)
            if fn not in files_found:
                files_found.append(fn)

        ui_actions: list[str] = []
        for m in _UI_ACTION_RE.finditer(full_text):
            act = m.group(1).strip()
            if act.lower() not in [a.lower() for a in ui_actions]:
                ui_actions.append(act)

        error_lines = [ln for ln in ocr_lines if _ERROR_KW_RE.search(ln)][:6]
        diff_lines = [ln for ln in ocr_lines if _DIFF_STAT_RE.search(ln) and _FILE_NAME_RE.search(ln)][:10]

        if error_lines or (red_ratio >= 0.8 and any("error" in ln.lower() for ln in ocr_lines)):
            category = "Screenshot Error / Log Program"
            summary = f"Terdeteksi indikasi error/peringatan pada gambar ({len(error_lines)} baris relevan)."
        elif diff_lines or (files_found and any(a.lower() in ("accept all", "reject all", "files with changes") for a in ui_actions)):
            category = "Screenshot IDE / Daftar Perubahan File"
            summary = (
                f"Gambar menampilkan panel daftar perubahan file di editor/IDE dengan "
                f"**{len(files_found)} file** terdeteksi ({', '.join(f'`{f}`' for f in files_found[:6])})"
                + (f" dan tombol aksi {', '.join(f'`{a}`' for a in ui_actions[:4])}." if ui_actions else ".")
            )
        elif files_found:
            category = "Screenshot Kode / File Proyek"
            summary = f"Gambar memuat referensi file/kode: {', '.join(f'`{f}`' for f in files_found[:6])}."
        elif ocr_lines:
            category = "Screenshot Teks / Antarmuka UI"
            summary = f"Berhasil membaca **{len(ocr_lines)} baris teks** langsung dari gambar."
        else:
            category = "Gambar Visual / Grafis"
            summary = "Tidak ada teks jelas yang terbaca dari gambar (kemungkinan ikon/foto/ilustrasi atau resolusi teks terlalu kecil)."

        return {
            "category": category,
            "summary": summary,
            "detected_files": files_found[:12],
            "ui_actions": ui_actions[:8],
            "error_lines": error_lines,
        }

    def analyze(self, image_path: str | Path) -> dict[str, Any]:
        """Menganalisis gambar lokal secara menyeluruh (Visual + OCR Lintas OS + Interpretasi Data)."""
        path = Path(image_path)
        if not path.exists() or not path.is_file():
            return {"ok": False, "error": f"File gambar tidak ditemukan: {path}"}

        file_size_kb = round(path.stat().st_size / 1024, 1)
        if Image is None:
            return {
                "ok": False,
                "file_name": path.name,
                "file_size_kb": file_size_kb,
                "error": "Library Pillow belum terinstall di .venv backend.",
            }

        try:
            with Image.open(path) as img:
                fmt = img.format or path.suffix.lstrip(".").upper()
                width, height = img.size
                exif_info = self._extract_exif_summary(img)
                rgb_img = img.convert("RGB")

                # Perkecil ke maks 240px untuk analisis warna & kecerahan super cepat (<15ms)
                thumb = rgb_img.copy()
                thumb.thumbnail((240, 240))
                arr = np.asarray(thumb, dtype=np.float32)

                lum = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
                mean_lum = float(np.mean(lum))
                std_lum = float(np.std(lum))
                theme = "Dark Mode" if mean_lum < 115 else "Light Mode"

                r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
                red_mask = (r > 170) & (g < 95) & (b < 95)
                yellow_mask = (r > 180) & (g > 140) & (b < 90)
                red_ratio = round(float(np.mean(red_mask)) * 100, 2)
                yellow_ratio = round(float(np.mean(yellow_mask)) * 100, 2)

                paletted = thumb.quantize(colors=6, method=Image.Quantize.MEDIANCUT)
                palette_raw = paletted.getpalette() or []
                color_counts = sorted(
                    paletted.getcolors() or [], key=lambda pair: pair[0], reverse=True
                )
                dominant_colors: list[str] = []
                dominant_color_labels: list[str] = []
                for _count, color_idx in color_counts[:5]:
                    base = color_idx * 3
                    if base + 2 < len(palette_raw):
                        rgb_tup = (palette_raw[base], palette_raw[base + 1], palette_raw[base + 2])
                        hex_code = self._rgb_to_hex(rgb_tup)
                        if hex_code not in dominant_colors:
                            dominant_colors.append(hex_code)
                            dominant_color_labels.append(
                                f"`{hex_code}` ({self._rgb_to_color_name_id(rgb_tup)})"
                            )

                # Jalankan OCR lintas OS (RapidOCR bawaan Python -> fallback Tesseract)
                ocr_engine = self.get_ocr_engine_name()
                ocr_lines: list[str] = []
                if ocr_engine.startswith("RapidOCR"):
                    ocr_lines = self._run_rapid_ocr(rgb_img, theme)
                elif ocr_engine.startswith("Tesseract"):
                    ocr_lines = self._run_tesseract_ocr(path)

        except Exception as exc:
            return {"ok": False, "file_name": path.name, "error": f"Gagal membaca gambar: {exc}"}

        aspect = round(width / max(1, height), 2)
        if height > width * 1.15:
            orientation = "Portrait (Mobile / HP)"
        elif width > height * 1.2:
            orientation = "Landscape (Desktop / Web)"
        else:
            orientation = "Square / Komponen UI"

        ocr_text = "\n".join(ocr_lines)[:3000]
        interpretation = self._interpret_extracted_text(ocr_lines, red_ratio)

        hints: list[str] = []
        if red_ratio >= 0.4:
            hints.append(
                f"Terdeteksi aksen merah ({red_ratio}% area) — kemungkinan highlight error, diff penghapusan, atau tombol destruktif."
            )
        if yellow_ratio >= 0.4:
            hints.append(
                f"Terdeteksi aksen kuning/amber ({yellow_ratio}% area) — kemungkinan notifikasi warning."
            )
        if std_lum < 25 and not ocr_lines:
            hints.append("Kontras keseluruhan rendah — periksa keterbacaan teks terhadap latar belakang.")

        return {
            "ok": True,
            "file_name": path.name,
            "local_path": str(path),
            "format": fmt,
            "width": width,
            "height": height,
            "aspect_ratio": aspect,
            "orientation": orientation,
            "file_size_kb": file_size_kb,
            "theme": theme,
            "mean_luminance": round(mean_lum, 1),
            "contrast_spread": round(std_lum, 1),
            "dominant_colors": dominant_colors,
            "dominant_color_labels": dominant_color_labels,
            "exif": exif_info,
            "red_alert_percent": red_ratio,
            "yellow_warning_percent": yellow_ratio,
            "visual_hints": hints,
            "ocr_available": ocr_engine != "none",
            "ocr_engine": ocr_engine,
            "ocr_lines": ocr_lines[:40],
            "ocr_text": ocr_text,
            "interpretation": interpretation,
        }

    def format_rag_context(self, result: dict[str, Any]) -> str:
        """Menyusun konteks teks & temuan gambar terstruktur untuk Ollama RAG."""
        if not result.get("ok"):
            return ""
        interp = result.get("interpretation") or {}
        parts = [
            f"DATA TERBACA DARI GAMBAR `{result['file_name']}` (via {result.get('ocr_engine', 'OCR Lokal')}):",
            f"- Jenis gambar: {interp.get('category', 'Screenshot')} | {result['width']}x{result['height']} px ({result['theme']})",
        ]
        if interp.get("detected_files"):
            parts.append("- File terdeteksi di gambar: " + ", ".join(interp["detected_files"]))
        if interp.get("ui_actions"):
            parts.append("- Tombol/Label UI terdeteksi: " + ", ".join(interp["ui_actions"]))
        if result.get("ocr_lines"):
            numbered = "\n".join(f"  {i + 1}. {ln}" for i, ln in enumerate(result["ocr_lines"][:30]))
            parts.append(f"- Teks lengkap yang terbaca di gambar:\n{numbered}")
        else:
            parts.append("- Teks OCR: (tidak ada teks yang terbaca)")
        return "\n".join(parts)

    def format_analysis_markdown(self, result: dict[str, Any]) -> str:
        """Memformat hasil pembacaan gambar lokal dengan fokus utama pada isi/data gambar."""
        if not result.get("ok"):
            return f"Gagal menganalisis gambar `{result.get('file_name', '')}`: {result.get('error', 'Error tidak diketahui')}"

        interp = result.get("interpretation") or {}
        ocr_lines: list[str] = result.get("ocr_lines") or []
        color_labels = result.get("dominant_color_labels") or [
            f"`{c}`" for c in result.get("dominant_colors", [])
        ]
        colors_str = ", ".join(color_labels) or "-"
        exif = result.get("exif") or {}

        lines = [
            f"**Hasil Pembacaan Gambar Lokal (`{result['file_name']}`):**",
            f"- **Format & Ukuran**: `{result.get('format', '-')}` · `{result['width']} × {result['height']} px` (`{result.get('file_size_kb', 0)} KB`) · {result['orientation']}",
            f"- **Jenis Tampilan**: **{interp.get('category', 'Gambar')}** ({result['theme']}, rasio `{result.get('aspect_ratio', '-')}`)",
            f"- **Ringkasan Isi**: {interp.get('summary', '')}",
        ]
        if result.get("local_path"):
            lines.append(f"- **Lokasi File Lokal**: `{result['local_path']}`")
        if exif:
            exif_parts = [f"{k.replace('_', ' ')}: `{v}`" for k, v in exif.items()]
            lines.append("- **Metadata EXIF**: " + " · ".join(exif_parts))

        if interp.get("detected_files"):
            lines.append(
                "- **File Terdeteksi**: "
                + ", ".join(f"`{fn}`" for fn in interp["detected_files"][:8])
            )
        if interp.get("ui_actions"):
            lines.append(
                "- **Tombol / Aksi UI**: "
                + ", ".join(f"`{a}`" for a in interp["ui_actions"][:6])
            )
        if interp.get("error_lines"):
            lines.append(
                "- **Baris Error / Peringatan**: "
                + " ; ".join(f"`{el[:120]}`" for el in interp["error_lines"][:3])
            )

        if ocr_lines:
            extracted_block = "\n".join(ocr_lines[:25])
            lines.append(
                f"\n**Teks & Data Terbaca ({result.get('ocr_engine', 'OCR Lokal')}, {len(ocr_lines)} baris):**\n"
                f"```text\n{extracted_block}\n```"
            )
        elif not result.get("ocr_available"):
            os_name = platform.system()
            lines.append(
                f"- **OCR Belum Aktif ({os_name})**: Install modul OCR lintas OS di virtual environment backend "
                "dengan `.venv/bin/pip install rapidocr-onnxruntime` (berjalan 100% offline di Linux, Windows, dan macOS tanpa perlu install `apt`/`brew`)."
            )
        else:
            lines.append(
                "- **Catatan Pengenalan Objek (Jujur)**: Mode **`Classic Local (from_scratch)`** memeriksa metadata, EXIF, palet warna, dan membaca teks lewat OCR secara 100% lokal (tidak mencari ke internet), tetapi **belum memiliki model vision** untuk mengenali objek foto (mis. benda/orang/pemandangan). "
                "Untuk mendeskripsikan isi visual foto secara langsung, aktifkan mode **`Ollama`** dengan model vision lokal (mis. `llama3.2-vision`, `qwen2.5vl`, atau `llava`)."
            )

        lines.append(f"- **Palet Warna Dominan**: {colors_str}")
        for hint in result.get("visual_hints", []):
            lines.append(f"- **Catatan Visual**: {hint}")

        return "\n".join(lines)
