"""Universal Task Executor dengan keamanan WHITELIST ketat.

Menjalankan perintah pengembangan lokal melalui `subprocess.run(..., shell=False)`.
Fitur keamanan wajib (Bagian 3.4):
1. Hanya mengizinkan perintah yang terdaftar secara eksplisit pada WHITELIST.
2. Menolak metakarakter shell / injeksi perintah (`;`, `&&`, `|`, `$()`, `` ` ``, dll.).
3. Membatasi direktori kerja (cwd) dan file target agar berada di dalam workspace user.
4. Menerapkan timeout eksekusi agar proses tidak menggantung selamanya.
5. Meminta konfirmasi eksplisit untuk perintah yang membuat proyek / menginstall paket.
6. Mencatat seluruh percobaan eksekusi (berhasil maupun ditolak) ke `data/execution.log`.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


# Daftar perintah berbahaya yang SELALU ditolak tanpa pengecualian
BLOCKED_BINARIES = frozenset(
    {
        "rm", "rmdir", "dd", "mkfs", "fdisk", "shutdown", "reboot", "poweroff",
        "sudo", "su", "chmod", "chown", "kill", "killall", "pkill",
        "sh", "bash", "zsh", "fish", "dash", "cmd", "powershell", "pwsh",
        "curl", "wget", "nc", "netcat", "ssh", "scp", "eval", "exec",
    }
)

# Karakter shell injection yang dilarang keras muncul pada string perintah
FORBIDDEN_SHELL_PATTERNS = (
    ";", "&&", "||", "|", "`", "$(", "${", ">", "<", "\n", "\r", "\x00"
)

# WHITELIST prefix perintah yang diizinkan (tuple token awal)
# Format: prefix_tuple -> {"requires_confirmation": bool, "max_extra_args": int, "description": str}
COMMAND_WHITELIST: dict[tuple[str, ...], dict[str, Any]] = {
    # Dart / Flutter
    ("flutter", "--version"): {"requires_confirmation": False, "max_extra_args": 1, "description": "Cek versi Flutter"},
    ("flutter", "create"): {"requires_confirmation": True, "max_extra_args": 6, "description": "Buat proyek Flutter baru"},
    ("flutter", "pub", "get"): {"requires_confirmation": True, "max_extra_args": 2, "description": "Unduh dependensi Flutter"},
    ("flutter", "analyze"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Analisis statis Flutter"},
    ("flutter", "test"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Jalankan test Flutter"},
    ("dart", "--version"): {"requires_confirmation": False, "max_extra_args": 0, "description": "Cek versi Dart"},
    ("dart", "run"): {"requires_confirmation": False, "max_extra_args": 6, "description": "Jalankan file Dart"},
    ("dart", "analyze"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Analisis statis Dart"},
    # Python
    ("python", "--version"): {"requires_confirmation": False, "max_extra_args": 0, "description": "Cek versi Python"},
    ("python3", "--version"): {"requires_confirmation": False, "max_extra_args": 0, "description": "Cek versi Python 3"},
    ("python", "-m", "venv"): {"requires_confirmation": True, "max_extra_args": 2, "description": "Buat virtual environment Python"},
    ("python3", "-m", "venv"): {"requires_confirmation": True, "max_extra_args": 2, "description": "Buat virtual environment Python 3"},
    ("python", "-m", "pytest"): {"requires_confirmation": False, "max_extra_args": 6, "description": "Jalankan unit test pytest"},
    ("python3", "-m", "pytest"): {"requires_confirmation": False, "max_extra_args": 6, "description": "Jalankan unit test pytest"},
    ("python", "-m", "unittest"): {"requires_confirmation": False, "max_extra_args": 6, "description": "Jalankan unit test Python unittest"},
    ("python3", "-m", "unittest"): {"requires_confirmation": False, "max_extra_args": 6, "description": "Jalankan unit test Python unittest"},
    ("pip", "install"): {"requires_confirmation": True, "max_extra_args": 6, "description": "Install package Python"},
    ("pip3", "install"): {"requires_confirmation": True, "max_extra_args": 6, "description": "Install package Python 3"},
    # Node.js / JS / TS
    ("node", "--version"): {"requires_confirmation": False, "max_extra_args": 0, "description": "Cek versi Node.js"},
    ("npm", "init"): {"requires_confirmation": True, "max_extra_args": 2, "description": "Inisialisasi package.json"},
    ("npm", "install"): {"requires_confirmation": True, "max_extra_args": 6, "description": "Install package npm"},
    ("npm", "test"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Jalankan test npm"},
    ("npm", "run", "compile"): {"requires_confirmation": False, "max_extra_args": 2, "description": "Compile TypeScript / proyek npm"},
    ("npm", "run", "build"): {"requires_confirmation": False, "max_extra_args": 2, "description": "Build proyek npm"},
    ("npx", "tsc", "--version"): {"requires_confirmation": False, "max_extra_args": 0, "description": "Cek versi TypeScript"},
    # Go
    ("go", "version"): {"requires_confirmation": False, "max_extra_args": 0, "description": "Cek versi Go"},
    ("go", "mod", "init"): {"requires_confirmation": True, "max_extra_args": 2, "description": "Inisialisasi modul Go"},
    ("go", "run"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Jalankan file Go"},
    ("go", "build"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Compile proyek Go"},
    ("go", "test"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Jalankan test Go"},
    ("go", "vet"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Analisis statis Go vet"},
    # Rust
    ("rustc", "--version"): {"requires_confirmation": False, "max_extra_args": 0, "description": "Cek versi Rust"},
    ("cargo", "--version"): {"requires_confirmation": False, "max_extra_args": 0, "description": "Cek versi Cargo"},
    ("cargo", "new"): {"requires_confirmation": True, "max_extra_args": 3, "description": "Buat proyek Rust baru"},
    ("cargo", "run"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Jalankan proyek Rust"},
    ("cargo", "build"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Build proyek Rust"},
    ("cargo", "check"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Cek kompilasi cepat Rust"},
    ("cargo", "test"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Jalankan test Rust"},
    # Git read-only diagnostics
    ("git", "status"): {"requires_confirmation": False, "max_extra_args": 3, "description": "Lihat status git workspace"},
    ("git", "diff"): {"requires_confirmation": False, "max_extra_args": 4, "description": "Lihat perubahan git diff"},
    # Kotlin / Gradle
    ("kotlinc", "-version"): {"requires_confirmation": False, "max_extra_args": 0, "description": "Cek versi Kotlin compiler"},
    ("kotlin", "-version"): {"requires_confirmation": False, "max_extra_args": 0, "description": "Cek versi Kotlin runtime"},
    ("gradle", "--version"): {"requires_confirmation": False, "max_extra_args": 0, "description": "Cek versi Gradle"},
}

# Runner tunggal file yang diizinkan: binary + 1 file script yang valid di dalam workspace
SINGLE_FILE_RUNNERS: dict[str, tuple[str, ...]] = {
    "python": (".py",),
    "python3": (".py",),
    "node": (".js", ".mjs", ".cjs"),
    "php": (".php",),
    "swift": (".swift",),
}


@dataclass
class ExecutionResult:
    """Hasil eksekusi perintah dari TaskExecutor."""

    allowed: bool
    success: bool
    exit_code: int
    stdout: str
    stderr: str
    command: str
    cwd: str
    duration_ms: int
    requires_confirmation: bool = False
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "success": self.success,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "command": self.command,
            "cwd": self.cwd,
            "duration_ms": self.duration_ms,
            "requires_confirmation": self.requires_confirmation,
            "error": self.error,
        }


class TaskExecutor:
    """Eksekutor perintah lokal aman berbasis whitelist dan validasi workspace."""

    def __init__(
        self,
        log_file: str | Path,
        default_workspace: str | Path,
        default_timeout: int = 30,
    ) -> None:
        self.log_file = Path(log_file)
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self.default_workspace = Path(default_workspace).resolve()
        self.default_timeout = default_timeout

        self.logger = logging.getLogger("universal_assistant.task_executor")
        self.logger.setLevel(logging.INFO)
        if not self.logger.handlers:
            handler = RotatingFileHandler(
                self.log_file,
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            formatter = logging.Formatter(
                "%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S"
            )
            handler.setFormatter(formatter)
            self.logger.addHandler(handler)

    def _validate_workspace(self, workspace_path: str | None) -> Path:
        """Memvalidasi direktori kerja yang dikirim user."""
        if not workspace_path:
            return self.default_workspace
        resolved = Path(workspace_path).expanduser().resolve()
        if not resolved.exists() or not resolved.is_dir():
            raise ValueError(f"Direktori workspace tidak ditemukan: {workspace_path}")
        return resolved

    @staticmethod
    def _is_within_directory(target: Path, base: Path) -> bool:
        """Memastikan `target` berada di dalam `base` (mencegah path traversal `..`)."""
        try:
            target.resolve().relative_to(base.resolve())
            return True
        except ValueError:
            return False

    @staticmethod
    def _check_shell_injection(raw_command: str) -> str | None:
        """Mendeteksi karakter berbahaya yang berpotensi shell injection."""
        for bad in FORBIDDEN_SHELL_PATTERNS:
            if bad in raw_command:
                return f"Perintah ditolak karena mengandung karakter berbahaya '{bad}'."
        return None

    def _match_whitelist(
        self, tokens: list[str], cwd: Path
    ) -> tuple[bool, bool, str]:
        """Memvalidasi token perintah terhadap WHITELIST.

        Mengembalikan: (is_allowed, requires_confirmation, reason)
        """
        if not tokens:
            return False, False, "Perintah kosong."

        binary = Path(tokens[0]).name.lower()
        if binary in BLOCKED_BINARIES:
            return False, False, f"Perintah '{binary}' diblokir demi keamanan."

        # Tolak path binary absolut agar user tidak menyisipkan executable acak
        if "/" in tokens[0] or "\\" in tokens[0]:
            return False, False, "Gunakan nama perintah standar (bukan path absolut executable)."

        # 1. Cek kecocokan terhadap COMMAND_WHITELIST (prefix terpanjang dahulu)
        sorted_prefixes = sorted(
            COMMAND_WHITELIST.keys(), key=lambda p: len(p), reverse=True
        )
        for prefix in sorted_prefixes:
            if len(tokens) >= len(prefix) and tuple(t.lower() for t in tokens[: len(prefix)]) == prefix:
                rule = COMMAND_WHITELIST[prefix]
                extra_args = tokens[len(prefix) :]
                if len(extra_args) > rule["max_extra_args"]:
                    return (
                        False,
                        False,
                        f"Terlalu banyak argumen untuk '{' '.join(prefix)}' (maks {rule['max_extra_args']}).",
                    )
                # Tolak flag -c / -e untuk python/node jika tidak di whitelist
                for arg in extra_args:
                    if arg in ("-c", "-e", "--eval") or ".." in Path(arg).parts:
                        return False, False, f"Argumen '{arg}' tidak diizinkan demi keamanan."
                return True, bool(rule["requires_confirmation"]), rule["description"]

        # 2. Cek runner file tunggal: contoh `python3 main.py` atau `node app.js`
        if binary in SINGLE_FILE_RUNNERS and len(tokens) == 2:
            target_arg = tokens[1]
            if target_arg.startswith("-"):
                return False, False, f"Flag '{target_arg}' untuk '{binary}' tidak ada dalam whitelist."
            allowed_exts = SINGLE_FILE_RUNNERS[binary]
            target_path = (cwd / target_arg).resolve() if not Path(target_arg).is_absolute() else Path(target_arg).resolve()
            if not self._is_within_directory(target_path, cwd):
                return False, False, "File target harus berada di dalam workspace aktif."
            if target_path.suffix.lower() not in allowed_exts:
                return (
                    False,
                    False,
                    f"Ekstensi file '{target_path.suffix}' tidak cocok untuk runner '{binary}'.",
                )
            if not target_path.exists():
                return False, False, f"File tidak ditemukan: {target_arg}"
            return True, False, f"Jalankan file {target_path.name}"

        return (
            False,
            False,
            f"Perintah '{' '.join(tokens[:2])}' tidak termasuk dalam daftar WHITELIST yang diizinkan.",
        )

    def build_run_file_command(self, file_path: str, language: str, workspace_path: str) -> str:
        """Menyusun perintah aman untuk menjalankan file aktif berdasarkan bahasanya."""
        ws = self._validate_workspace(workspace_path)
        target = Path(file_path).resolve()
        if not self._is_within_directory(target, ws):
            raise ValueError("File yang akan dijalankan berada di luar workspace aktif.")
        if not target.exists():
            raise FileNotFoundError(f"File tidak ditemukan: {file_path}")

        rel_file = target.relative_to(ws).as_posix()
        lang = (language or "").lower().strip()
        if lang == "python":
            return f"python3 {shlex.quote(rel_file)}"
        if lang in ("javascript", "typescript"):
            return f"node {shlex.quote(rel_file)}"
        if lang == "dart":
            return f"dart run {shlex.quote(rel_file)}"
        if lang == "go":
            return f"go run {shlex.quote(rel_file)}"
        if lang == "rust":
            return "cargo run"
        raise ValueError(
            f"Menjalankan file langsung untuk bahasa '{language}' belum didukung di whitelist."
        )

    def build_create_project_command(self, language: str, project_name: str) -> str:
        """Menyusun perintah pembuatan proyek baru dengan validasi nama proyek aman."""
        clean_name = (project_name or "").strip()
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{1,48}", clean_name):
            raise ValueError(
                "Nama proyek tidak valid. Gunakan huruf, angka, garis bawah (_), atau tanda hubung (-)."
            )

        lang = (language or "").lower().strip()
        mapping = {
            "dart": f"flutter create {clean_name}",
            "flutter": f"flutter create {clean_name}",
            "python": f"python3 -m venv {clean_name}",
            "javascript": "npm init -y",
            "typescript": "npm init -y",
            "go": f"go mod init {clean_name}",
            "rust": f"cargo new {clean_name}",
        }
        if lang not in mapping:
            raise ValueError(
                f"Template pembuatan proyek untuk bahasa '{language}' belum terdaftar."
            )
        return mapping[lang]

    def execute(
        self,
        command: str,
        workspace_path: str | None = None,
        timeout: int | None = None,
        confirmed: bool = False,
    ) -> ExecutionResult:
        """Memvalidasi dan mengeksekusi perintah whitelist secara aman."""
        start = time.monotonic()
        raw_cmd = (command or "").strip()

        try:
            cwd = self._validate_workspace(workspace_path)
        except ValueError as exc:
            self.logger.warning("REJECTED (workspace) cmd=%r err=%s", raw_cmd, exc)
            return ExecutionResult(
                allowed=False,
                success=False,
                exit_code=-1,
                stdout="",
                stderr="",
                command=raw_cmd,
                cwd=str(workspace_path or ""),
                duration_ms=0,
                error=str(exc),
            )

        # 1. Cek injeksi shell
        inj_err = self._check_shell_injection(raw_cmd)
        if inj_err:
            self.logger.warning("REJECTED (injection) cmd=%r cwd=%s", raw_cmd, cwd)
            return ExecutionResult(
                allowed=False,
                success=False,
                exit_code=-1,
                stdout="",
                stderr="",
                command=raw_cmd,
                cwd=str(cwd),
                duration_ms=0,
                error=inj_err,
            )

        # 2. Parse token aman tanpa shell
        try:
            tokens = shlex.split(raw_cmd)
        except ValueError as exc:
            return ExecutionResult(
                allowed=False,
                success=False,
                exit_code=-1,
                stdout="",
                stderr="",
                command=raw_cmd,
                cwd=str(cwd),
                duration_ms=0,
                error=f"Format perintah tidak valid: {exc}",
            )

        # 3. Validasi terhadap WHITELIST
        allowed, needs_confirm, reason = self._match_whitelist(tokens, cwd)
        if not allowed:
            self.logger.warning("REJECTED (whitelist) cmd=%r reason=%s", raw_cmd, reason)
            return ExecutionResult(
                allowed=False,
                success=False,
                exit_code=-1,
                stdout="",
                stderr="",
                command=raw_cmd,
                cwd=str(cwd),
                duration_ms=0,
                error=reason,
            )

        # 4. Konfirmasi untuk perintah yang mengubah proyek/paket
        if needs_confirm and not confirmed:
            self.logger.info("CONFIRMATION_REQUIRED cmd=%r cwd=%s", raw_cmd, cwd)
            return ExecutionResult(
                allowed=True,
                success=False,
                exit_code=0,
                stdout="",
                stderr="",
                command=raw_cmd,
                cwd=str(cwd),
                duration_ms=0,
                requires_confirmation=True,
                error=f"Perintah '{raw_cmd}' ({reason}) memerlukan konfirmasi user (kirim confirmed=true).",
            )

        # 5. Pastikan binary terinstall di sistem lokal
        if shutil.which(tokens[0]) is None:
            err_msg = (
                f"Executable '{tokens[0]}' tidak ditemukan di PATH sistem Anda. "
                f"Pastikan SDK/runtime '{tokens[0]}' sudah terinstall."
            )
            self.logger.error("MISSING_BINARY cmd=%r", raw_cmd)
            return ExecutionResult(
                allowed=True,
                success=False,
                exit_code=127,
                stdout="",
                stderr="",
                command=raw_cmd,
                cwd=str(cwd),
                duration_ms=0,
                error=err_msg,
            )

        # 6. Eksekusi aman dengan shell=False dan batas timeout
        eff_timeout = min(max(int(timeout or self.default_timeout), 1), 120)
        try:
            proc = subprocess.run(
                tokens,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                timeout=eff_timeout,
                shell=False,
            )
            elapsed = int((time.monotonic() - start) * 1000)
            self.logger.info(
                "EXECUTED cmd=%r cwd=%s exit=%d duration=%dms",
                raw_cmd,
                cwd,
                proc.returncode,
                elapsed,
            )
            return ExecutionResult(
                allowed=True,
                success=proc.returncode == 0,
                exit_code=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                command=raw_cmd,
                cwd=str(cwd),
                duration_ms=elapsed,
                error="" if proc.returncode == 0 else f"Perintah keluar dengan kode {proc.returncode}.",
            )
        except subprocess.TimeoutExpired:
            elapsed = int((time.monotonic() - start) * 1000)
            self.logger.error("TIMEOUT cmd=%r timeout=%ds", raw_cmd, eff_timeout)
            return ExecutionResult(
                allowed=True,
                success=False,
                exit_code=124,
                stdout="",
                stderr="",
                command=raw_cmd,
                cwd=str(cwd),
                duration_ms=elapsed,
                error=f"Eksekusi melebihi batas waktu ({eff_timeout} detik).",
            )

    def get_whitelist_summary(self) -> list[dict[str, Any]]:
        """Mengembalikan daftar perintah yang diizinkan untuk ditampilkan di bantuan/UI."""
        return [
            {
                "command_prefix": " ".join(prefix),
                "requires_confirmation": meta["requires_confirmation"],
                "description": meta["description"],
            }
            for prefix, meta in sorted(COMMAND_WHITELIST.items())
        ]

