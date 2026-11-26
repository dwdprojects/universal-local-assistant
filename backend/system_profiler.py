"""Profiler Spesifikasi Hardware & Katalog Model Coding Ollama Adaptif (100% Lokal).

Membaca spesifikasi CPU, RAM, GPU/VRAM (NVIDIA CUDA, AMD ROCm, Apple Silicon Unified Memory,
maupun CPU-only) di Linux, Windows, dan macOS untuk:
1. Mengelompokkan spek komputer ke dalam Hardware Tier (Tier 0 - Tier 5).
2. Memberikan daftar pilihan Coding Agent Ollama yang sesuai (0.5B, 1.5B, 3B, 7B, 14B, 32B)
   lengkap dengan status kompatibilitas (optimal / compatible / heavy) & estimasi kecepatan.
3. Menyesuaikan parameter inferensi Ollama (num_ctx & num_predict) otomatis mengikuti kekuatan laptop.
4. Menghasilkan hardware_fingerprint agar extension tahu bila user pindah/upgrade ke laptop lebih tinggi.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.request import urlopen


# Katalog Coding Agent Ollama lintas kelas hardware (urut ringan -> flagship)
CODING_MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "id": "qwen2.5-coder:0.5b",
        "label": "Qwen2.5-Coder 0.5B",
        "size_label": "~0.4 GB",
        "min_ram_gb": 4.0,
        "min_vram_gb": 0.0,
        "tier_min": 0,
        "best_for": "Laptop RAM 4-8 GB CPU-only, autocomplete & tanya singkat super cepat",
    },
    {
        "id": "qwen2.5-coder:1.5b",
        "label": "Qwen2.5-Coder 1.5B",
        "size_label": "~1.0 GB",
        "min_ram_gb": 8.0,
        "min_vram_gb": 0.0,
        "tier_min": 1,
        "best_for": "Laptop CPU-only 12-16 GB RAM (seimbang cepat & fokus coding Flutter/Kotlin/HTML)",
    },
    {
        "id": "qwen2.5:1.5b",
        "label": "Qwen2.5 1.5B (General + Coding)",
        "size_label": "~1.0 GB",
        "min_ram_gb": 8.0,
        "min_vram_gb": 0.0,
        "tier_min": 1,
        "best_for": "Penalaran luas Bahasa Indonesia (tanya apapun + coding) ringan untuk CPU 12-16 GB RAM",
    },
    {
        "id": "qwen2.5-coder:3b",
        "label": "Qwen2.5-Coder 3B",
        "size_label": "~1.9 GB",
        "min_ram_gb": 12.0,
        "min_vram_gb": 4.0,
        "tier_min": 2,
        "best_for": "GPU 4-6 GB VRAM atau CPU RAM >= 16 GB, penalaran bug & refactor lebih rapi",
    },
    {
        "id": "qwen2.5:3b",
        "label": "Qwen2.5 3B (General + Coding)",
        "size_label": "~1.9 GB",
        "min_ram_gb": 12.0,
        "min_vram_gb": 4.0,
        "tier_min": 2,
        "best_for": "Penalaran umum & diskusi teknis lebih dalam (GPU 4-6 GB atau CPU RAM >= 16 GB)",
    },
    {
        "id": "qwen2.5-coder:7b",
        "label": "Qwen2.5-Coder 7B",
        "size_label": "~4.7 GB",
        "min_ram_gb": 16.0,
        "min_vram_gb": 8.0,
        "tier_min": 3,
        "best_for": "GPU >= 8 GB VRAM (RTX 3060/4060+) atau Apple Silicon 16 GB+ (standar coding agent kuat)",
    },
    {
        "id": "qwen2.5:7b",
        "label": "Qwen2.5 7B (General + Coding)",
        "size_label": "~4.7 GB",
        "min_ram_gb": 16.0,
        "min_vram_gb": 8.0,
        "tier_min": 3,
        "best_for": "Penalaran umum luas & coding sangat pintar di GPU >= 8 GB VRAM / Mac 16 GB+",
    },
    {
        "id": "deepseek-coder-v2:16b",
        "label": "DeepSeek-Coder-V2 16B (MoE)",
        "size_label": "~8.9 GB",
        "min_ram_gb": 24.0,
        "min_vram_gb": 12.0,
        "tier_min": 4,
        "best_for": "GPU 12-16 GB VRAM / Mac Pro 24 GB+ (arsitektur multi-file & debugging mendalam)",
    },
    {
        "id": "qwen2.5-coder:14b",
        "label": "Qwen2.5-Coder 14B",
        "size_label": "~9.0 GB",
        "min_ram_gb": 24.0,
        "min_vram_gb": 12.0,
        "tier_min": 4,
        "best_for": "GPU 12-16 GB VRAM (RTX 4070 Ti/4080) atau Mac 24-36 GB (kualitas tinggi mendekati cloud)",
    },
    {
        "id": "qwen2.5-coder:32b",
        "label": "Qwen2.5-Coder 32B",
        "size_label": "~19.8 GB",
        "min_ram_gb": 48.0,
        "min_vram_gb": 24.0,
        "tier_min": 5,
        "best_for": "Workstation GPU >= 24 GB VRAM (RTX 3090/4090) atau Mac Studio/Max 48-64 GB (kelas flagship)",
    },
]


class SystemProfiler:
    """Inspektor hardware & status Ollama lokal lintas OS (Linux/Windows/macOS)."""

    def __init__(self, ollama_url: str = "http://127.0.0.1:11434") -> None:
        self.ollama_url = ollama_url.rstrip("/")

    @staticmethod
    def _get_cpu_info() -> dict[str, Any]:
        sys_name = platform.system()
        arch = platform.machine().lower()
        model = platform.processor() or "Unknown CPU"
        cores = os.cpu_count() or 1
        if sys_name == "Linux":
            cpuinfo = Path("/proc/cpuinfo")
            if cpuinfo.exists():
                text = cpuinfo.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r"model name\s*:\s*(.+)", text)
                if m:
                    model = m.group(1).strip()
        elif sys_name == "Darwin":
            try:
                out = subprocess.check_output(
                    ["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=3
                ).strip()
                if out:
                    model = out
            except Exception:
                pass
        return {"model": model, "logical_cores": cores, "arch": arch, "os": sys_name}

    @staticmethod
    def _get_ram_info() -> dict[str, Any]:
        total_gb = 0.0
        avail_gb = 0.0
        sys_name = platform.system()
        if sys_name == "Linux":
            meminfo = Path("/proc/meminfo")
            if meminfo.exists():
                text = meminfo.read_text(encoding="utf-8", errors="ignore")
                mt = re.search(r"MemTotal:\s+(\d+)\s+kB", text)
                ma = re.search(r"MemAvailable:\s+(\d+)\s+kB", text)
                if mt:
                    total_gb = round(int(mt.group(1)) / (1024 * 1024), 2)
                if ma:
                    avail_gb = round(int(ma.group(1)) / (1024 * 1024), 2)
        elif sys_name == "Darwin":
            try:
                out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=3).strip()
                total_gb = round(int(out) / (1024 ** 3), 2)
                avail_gb = round(total_gb * 0.65, 2)
            except Exception:
                pass
        elif sys_name == "Windows":
            try:
                class _MEMORYSTATUSEX(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                    ]

                stat = _MEMORYSTATUSEX()
                stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
                    total_gb = round(stat.ullTotalPhys / (1024 ** 3), 2)
                    avail_gb = round(stat.ullAvailPhys / (1024 ** 3), 2)
            except Exception:
                pass
        return {"total_gb": total_gb, "available_gb": avail_gb}

    @staticmethod
    def _get_gpu_info(ram: dict[str, Any] | None = None) -> dict[str, Any]:
        sys_name = platform.system()
        arch = platform.machine().lower()

        # 1. Cek Apple Silicon Unified Memory (Metal GPU memakai ~70% RAM terpadu)
        if sys_name == "Darwin" and arch in ("arm64", "aarch64"):
            total_ram = float((ram or {}).get("total_gb") or 16.0)
            usable_unified = round(total_ram * 0.72, 2)
            chip_name = "Apple Silicon (Metal Unified Memory)"
            try:
                brand = subprocess.check_output(
                    ["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=3
                ).strip()
                if brand:
                    chip_name = f"{brand} GPU (Unified Memory)"
            except Exception:
                pass
            return {
                "name": chip_name,
                "has_discrete_gpu": True,
                "is_unified_memory": True,
                "vram_gb": usable_unified,
                "accelerator": "Apple Metal (Unified)",
            }

        # 2. Cek NVIDIA diskrit via nvidia-smi (Linux & Windows)
        if shutil.which("nvidia-smi"):
            try:
                out = subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader"],
                    text=True,
                    timeout=3,
                ).strip()
                if out:
                    parts = [p.strip() for p in out.splitlines()[0].split(",")]
                    nums = re.findall(r"\d+", parts[1]) if len(parts) > 1 else []
                    vram_mb = int(nums[0]) if nums else 0
                    return {
                        "name": parts[0],
                        "has_discrete_gpu": True,
                        "is_unified_memory": False,
                        "vram_gb": round(vram_mb / 1024, 2),
                        "accelerator": "NVIDIA CUDA",
                    }
            except Exception:
                pass

        # 3. Cek AMD ROCm di Linux
        if shutil.which("rocm-smi"):
            try:
                out = subprocess.check_output(["rocm-smi", "--showmeminfo", "vram"], text=True, timeout=3)
                m = re.search(r"VRAM Total Memory \(B\):\s*(\d+)", out)
                if m:
                    vram_gb = round(int(m.group(1)) / (1024 ** 3), 2)
                    if vram_gb >= 3.0:
                        return {
                            "name": "AMD Radeon GPU (ROCm)",
                            "has_discrete_gpu": True,
                            "is_unified_memory": False,
                            "vram_gb": vram_gb,
                            "accelerator": "AMD ROCm",
                        }
            except Exception:
                pass

        # 4. Fallback lspci di Linux untuk GPU Intel/AMD
        if shutil.which("lspci"):
            try:
                out = subprocess.check_output(["lspci"], text=True, timeout=3)
                for line in out.splitlines():
                    if re.search(r"(vga|3d|display)", line, re.IGNORECASE):
                        name = line.split(":", 2)[-1].strip()
                        is_discrete = bool(re.search(r"(nvidia|radeon rx|rtx|gtx|arc a\d+)", name, re.IGNORECASE))
                        return {
                            "name": name,
                            "has_discrete_gpu": is_discrete,
                            "is_unified_memory": False,
                            "vram_gb": 0.0,
                            "accelerator": "Discrete GPU" if is_discrete else "Integrated GPU (CPU Inference)",
                        }
            except Exception:
                pass

        return {
            "name": "Tidak terdeteksi / Integrated",
            "has_discrete_gpu": False,
            "is_unified_memory": False,
            "vram_gb": 0.0,
            "accelerator": "CPU Only",
        }

    def probe_ollama(self, ollama_url: str | None = None) -> dict[str, Any]:
        """Mengecek apakah binary Ollama terinstall, berjalan, dan model apa saja yang tersedia."""
        base = (ollama_url or self.ollama_url).rstrip("/")
        binary = shutil.which("ollama")
        running = False
        models: list[dict[str, Any]] = []

        try:
            with urlopen(f"{base}/api/tags", timeout=1.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                running = True
                for m in data.get("models", []):
                    size_gb = round(int(m.get("size", 0)) / (1024 ** 3), 2)
                    models.append({"name": m.get("name", ""), "size_gb": size_gb})
        except Exception:
            running = False

        return {
            "installed": bool(binary),
            "binary_path": binary or "",
            "url": base,
            "running": running,
            "models": models,
        }

    @staticmethod
    def compute_hardware_fingerprint(
        cpu: dict[str, Any], ram: dict[str, Any], gpu: dict[str, Any]
    ) -> str:
        """Sidik jari hardware stabil untuk mendeteksi bila user ganti/upgrade laptop."""
        raw = (
            f"{cpu.get('model', '')}|"
            f"{cpu.get('logical_cores', 0)}|"
            f"{int(round(float(ram.get('total_gb') or 0)))}|"
            f"{gpu.get('name', '')}|"
            f"{int(round(float(gpu.get('vram_gb') or 0)))}"
        )
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]

    def recommend_models(
        self,
        ram: dict[str, Any],
        gpu: dict[str, Any],
        installed_models: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Menghitung Hardware Tier (0-5), profil inferensi, dan katalog model adaptif."""
        has_gpu = bool(gpu.get("has_discrete_gpu"))
        is_unified = bool(gpu.get("is_unified_memory"))
        vram_gb = float(gpu.get("vram_gb") or 0.0)
        total_ram = float(ram.get("total_gb") or 8.0)
        avail_ram = float(ram.get("available_gb") or total_ram * 0.5)

        installed_names = {str(m.get("name", "")).strip().lower() for m in (installed_models or [])}

        # Tentukan Tier 0..5 + profil context/token optimal
        if (has_gpu and not is_unified and vram_gb >= 22.0) or (is_unified and total_ram >= 48.0):
            tier_id = 5
            tier = "Tier 5 · Flagship Workstation (>= 24 GB VRAM / 48 GB+ Unified)"
            primary = "qwen2.5-coder:32b"
            alternatives = ["qwen2.5-coder:14b", "deepseek-coder-v2:16b", "qwen2.5-coder:7b"]
            num_ctx, num_predict = 8192, 2048
            note = (
                "Hardware kelas flagship terdeteksi! Anda bisa menjalankan `qwen2.5-coder:32b` "
                "atau `14b` dengan konteks panjang (8K) dan kecepatan tinggi untuk refactor multi-file."
            )
        elif (has_gpu and not is_unified and vram_gb >= 11.5) or (is_unified and total_ram >= 24.0):
            tier_id = 4
            tier = "Tier 4 · High-End GPU / Mac Pro (12-16 GB VRAM / 24-36 GB Unified)"
            primary = "qwen2.5-coder:14b"
            alternatives = ["deepseek-coder-v2:16b", "qwen2.5-coder:7b", "qwen2.5-coder:3b"]
            num_ctx, num_predict = 8192, 1536
            note = (
                "GPU/Unified Memory Anda sangat mumpuni untuk `qwen2.5-coder:14b` atau `7b` "
                "dengan penalaran kode dan debugging yang jauh lebih tajam."
            )
        elif (has_gpu and not is_unified and vram_gb >= 7.5) or (is_unified and total_ram >= 16.0):
            tier_id = 3
            tier = "Tier 3 · Dedicated GPU / Apple Silicon (8 GB VRAM / 16 GB Unified)"
            primary = "qwen2.5-coder:7b"
            alternatives = ["qwen2.5-coder:3b", "qwen2.5-coder:1.5b"]
            num_ctx, num_predict = 4096, 1024
            note = (
                "GPU >= 8 GB VRAM terdeteksi! `qwen2.5-coder:7b` adalah sweet spot coding agent lokal "
                "(cepat 25-50 token/detik & akurat untuk Flutter/Kotlin/Fullstack)."
            )
        elif (has_gpu and not is_unified and vram_gb >= 3.8) or (not has_gpu and total_ram >= 24.0):
            tier_id = 2
            tier = "Tier 2 · GPU Menengah (4-6 GB VRAM) / CPU RAM >= 24 GB"
            primary = "qwen2.5-coder:3b"
            alternatives = ["qwen2.5-coder:1.5b", "qwen2.5-coder:7b"]
            num_ctx, num_predict = 4096, 768
            note = (
                "Model `qwen2.5-coder:3b` paling seimbang antara akurasi dan kecepatan. "
                "Model `7b` tetap bisa dicoba bila butuh jawaban lebih dalam (sedikit lebih lambat)."
            )
        elif total_ram >= 12.0:
            tier_id = 1
            tier = "Tier 1 · CPU-Only Laptop (RAM 12-16 GB)"
            primary = "qwen2.5-coder:1.5b"
            alternatives = ["qwen2.5-coder:3b", "qwen2.5-coder:0.5b"]
            num_ctx, num_predict = 2048, 512
            note = (
                f"Laptop berjalan di CPU ({gpu.get('accelerator')}) dengan ~{avail_ram:.1f} GB RAM bebas. "
                "Gunakan `qwen2.5-coder:1.5b` (~1 GB RAM, respons ~5 detik) atau `3b` untuk lebih detail. "
                "Bila nanti Anda pindah ke laptop ber-GPU >= 8 GB VRAM, sistem otomatis merekomendasikan `qwen2.5-coder:7b` atau lebih tinggi."
            )
        else:
            tier_id = 0
            tier = "Tier 0 · CPU Ringan (RAM < 12 GB)"
            primary = "qwen2.5-coder:0.5b"
            alternatives = ["qwen2.5-coder:1.5b"]
            num_ctx, num_predict = 1536, 384
            note = (
                "Disarankan memakai mode `Classic + Online Docs` sebagai utama dan "
                "`qwen2.5-coder:0.5b` untuk LLM lokal paling ringan."
            )

        # Bangun daftar opsi model lengkap dengan status kompatibilitas terhadap spek laptop ini
        catalog_options: list[dict[str, Any]] = []
        for item in CODING_MODEL_CATALOG:
            m_id = item["id"]
            is_installed = any(
                name == m_id or name.startswith(f"{m_id}:") or (":" in m_id and name == m_id)
                for name in installed_names
            )
            t_min = int(item["tier_min"])
            if m_id == primary:
                compat = "optimal"
                compat_label = "Rekomendasi Utama Spek Anda"
            elif t_min <= tier_id:
                compat = "optimal" if (tier_id - t_min) <= 1 else "fast"
                compat_label = "Optimal & Cepat" if compat == "optimal" else "Sangat Cepat (Ringan)"
            elif t_min == tier_id + 1:
                compat = "compatible"
                compat_label = "Bisa Dijalankan (Lebih Lambat)"
            else:
                compat = "heavy"
                compat_label = f"Berat di Spek Ini (Butuh GPU >= {int(item['min_vram_gb'])} GB VRAM)"

            if has_gpu and t_min <= tier_id:
                est_speed = "25-60+ tok/s (GPU)" if t_min <= 3 else "15-35 tok/s (GPU)"
            elif t_min <= 1:
                est_speed = "10-20 tok/s (CPU)"
            elif t_min == 2:
                est_speed = "5-10 tok/s (CPU)"
            else:
                est_speed = "1-4 tok/s (Lambat di CPU)"

            is_supported = compat != "heavy"
            entry = {
                "id": m_id,
                "label": item["label"],
                "size_label": item["size_label"],
                "tier_min": t_min,
                "min_ram_gb": item["min_ram_gb"],
                "min_vram_gb": item["min_vram_gb"],
                "is_recommended": m_id == primary,
                "installed": is_installed,
                "supported": is_supported,
                "can_download": is_supported,
                "compatibility": compat,
                "compatibility_label": compat_label,
                "estimated_speed": est_speed,
                "best_for": item["best_for"],
                "pull_command": f"ollama pull {m_id}" if is_supported else "",
            }
            catalog_options.append(entry)

        # Urutkan model yang didukung: Rekomendasi Utama -> Optimal/Fast -> Compatible
        compat_rank = {"optimal": 1, "fast": 2, "compatible": 3, "heavy": 4}
        supported_models = sorted(
            [m for m in catalog_options if m["supported"]],
            key=lambda m: (0 if m["is_recommended"] else 1, compat_rank.get(m["compatibility"], 9), -int(m["tier_min"])),
        )
        locked_models = [m for m in catalog_options if not m["supported"]]

        return {
            "tier_id": tier_id,
            "tier": tier,
            "recommended_model": primary,
            "alternatives": alternatives,
            "pull_command": f"ollama pull {primary}",
            "note": note,
            "inference_profile": {
                "num_ctx": num_ctx,
                "num_predict": num_predict,
            },
            "supported_models": supported_models,
            "locked_models": locked_models,
            "model_catalog": catalog_options,
        }

    def get_full_report(self, ollama_url: str | None = None) -> dict[str, Any]:
        cpu = self._get_cpu_info()
        ram = self._get_ram_info()
        gpu = self._get_gpu_info(ram)
        ollama = self.probe_ollama(ollama_url)
        rec = self.recommend_models(ram, gpu, installed_models=ollama.get("models"))
        fingerprint = self.compute_hardware_fingerprint(cpu, ram, gpu)
        return {
            "hardware_fingerprint": fingerprint,
            "cpu": cpu,
            "ram": ram,
            "gpu": gpu,
            "ollama": ollama,
            "recommendation": rec,
        }

