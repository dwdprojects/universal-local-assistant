"""Navigator Filesystem OS Lintas Platform (Linux / Windows / macOS) — 100% Lokal.

Memungkinkan Universal Local Coding Assistant:
1. Mengenali OS & distro aktif (mis. Ubuntu Linux, Windows, macOS), direktori home,
   drive (di Windows), dan folder standar (Documents, Downloads, Desktop, Pictures, dll.).
2. Melacak posisi direktori aktif (`current_dir`) per sesi di `brain/` sehingga user bisa
   berpindah folder secara alami ("arahkan ke folder documents", "masuk ke Programming", "naik").
3. Membaca isi folder di seluruh OS, mencari file/folder secara cepat dan aman, serta
   mendeteksi proyek pemrograman lain (Flutter/Dart, Kotlin/Android, Python, Node.js, Go, Rust)
   lengkap dengan dependensi & struktur foldernya untuk dijadikan referensi contoh program.
4. Keamanan: menolak membaca file rahasia sensitif (.env, kunci SSH privat, /etc/shadow, *.pem/*.key)
   dan membatasi kedalaman/ukuran scan agar tidak pernah hang pada folder besar.
"""

from __future__ import annotations

import json
import os
import platform
import re
import string
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz


# Folder berat / sistem yang selalu dilewati saat scan pencarian otomatis
SKIP_DIRS = frozenset(
    {
        ".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv",
        ".dart_tool", "build", "dist", "out", "target", ".gradle", ".idea",
        ".cache", ".local", ".npm", ".cargo", ".pub-cache", "proc", "sys", "dev",
        "$RECYCLE.BIN", "System Volume Information", "Windows",
    }
)

# File rahasia/kredensial yang TIDAK boleh dibaca isinya demi keamanan
SENSITIVE_FILENAMES = frozenset(
    {
        ".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", "id_ecdsa",
        "id_dsa", "shadow", "gshadow", "master.passwd", "credentials.json",
        "service-account.json", "secrets.yaml", "secrets.json", ".netrc",
    }
)
SENSITIVE_EXTENSIONS = frozenset({".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"})

# Alias folder standar lintas bahasa (Indonesia + Inggris)
STANDARD_FOLDER_ALIASES: dict[str, tuple[str, ...]] = {
    "home": ("home", "beranda", "~"),
    "documents": ("documents", "document", "dokumen", "docs_os"),
    "downloads": ("downloads", "download", "unduhan"),
    "desktop": ("desktop", "layar utama"),
    "pictures": ("pictures", "picture", "gambar", "foto"),
    "music": ("music", "musik"),
    "videos": ("videos", "video", "movies"),
}

# Penanda proyek pemrograman untuk deteksi otomatis
PROJECT_MARKERS: dict[str, dict[str, str]] = {
    "pubspec.yaml": {"type": "Flutter / Dart", "language": "dart"},
    "build.gradle.kts": {"type": "Kotlin / Android (Gradle KTS)", "language": "kotlin"},
    "settings.gradle.kts": {"type": "Kotlin / Android (Gradle KTS)", "language": "kotlin"},
    "build.gradle": {"type": "Android / Java / Kotlin (Gradle)", "language": "kotlin"},
    "package.json": {"type": "Node.js / JavaScript / TypeScript", "language": "javascript"},
    "pyproject.toml": {"type": "Python", "language": "python"},
    "requirements.txt": {"type": "Python", "language": "python"},
    "go.mod": {"type": "Go (Golang)", "language": "go"},
    "Cargo.toml": {"type": "Rust (Cargo)", "language": "rust"},
    "pom.xml": {"type": "Java (Maven)", "language": "java"},
    "composer.json": {"type": "PHP (Composer)", "language": "php"},
    "Package.swift": {"type": "Swift", "language": "swift"},
    "mix.exs": {"type": "Elixir (Mix)", "language": "elixir"},
    "CMakeLists.txt": {"type": "C / C++ (CMake)", "language": "cpp"},
}


class OSNavigator:
    """Navigator filesystem OS lintas platform (Linux, Windows, macOS) 100% offline."""

    def __init__(self) -> None:
        self.system = platform.system()  # "Linux" | "Windows" | "Darwin"
        self.home_dir = Path.home().resolve()

    def _detect_linux_distro(self) -> str:
        os_release = Path("/etc/os-release")
        if os_release.exists():
            try:
                text = os_release.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'^PRETTY_NAME="([^"]+)"', text, re.MULTILINE)
                if m:
                    return m.group(1)
            except OSError:
                pass
        return f"Linux {platform.release()}"

    def get_os_info(self) -> dict[str, Any]:
        """Mengembalikan detail OS aktif, home directory, drive, dan folder standar."""
        if self.system == "Linux":
            os_label = self._detect_linux_distro()
        elif self.system == "Darwin":
            os_label = f"macOS {platform.mac_ver()[0]}"
        elif self.system == "Windows":
            os_label = f"Windows {platform.release()} ({platform.version()})"
        else:
            os_label = platform.platform()

        known_folders = self.get_standard_folders()
        drives: list[str] = []
        if self.system == "Windows":
            for letter in string.ascii_uppercase:
                root = Path(f"{letter}:\\")
                if root.exists():
                    drives.append(str(root))
        else:
            drives = ["/"]

        return {
            "system": self.system,
            "os_label": os_label,
            "architecture": platform.machine(),
            "username": os.environ.get("USER") or os.environ.get("USERNAME") or self.home_dir.name,
            "home_dir": str(self.home_dir),
            "drives": drives,
            "standard_folders": {k: str(v) for k, v in known_folders.items()},
        }

    def get_standard_folders(self) -> dict[str, Path]:
        """Mendeteksi lokasi folder standar OS secara lintas platform (Linux/Win/macOS)."""
        folders: dict[str, Path] = {"home": self.home_dir}
        candidates = {
            "documents": ["Documents", "Dokumen"],
            "downloads": ["Downloads", "Unduhan"],
            "desktop": ["Desktop"],
            "pictures": ["Pictures", "Gambar"],
            "music": ["Music", "Musik"],
            "videos": ["Videos", "Video", "Movies"],
        }
        for key, names in candidates.items():
            for name in names:
                p = self.home_dir / name
                if p.exists() and p.is_dir():
                    folders[key] = p.resolve()
                    break

        # Deteksi juga folder coding populer milik user jika ada
        coding_candidates = [
            self.home_dir / "Documents" / "Programming",
            self.home_dir / "Projects",
            self.home_dir / "Developer",
            self.home_dir / "Workspace",
            self.home_dir / "dev",
            self.home_dir / "code",
        ]
        for cp in coding_candidates:
            if cp.exists() and cp.is_dir():
                folders["programming"] = cp.resolve()
                break

        return folders

    # ------------------------------------------------------------------
    # Ekstraksi & Resolusi path cerdas lintas OS (termasuk nama berspasi!)
    # ------------------------------------------------------------------

    def extract_explicit_os_path(self, message: str) -> str | None:
        """Mengekstrak path absolut/home lintas OS (Linux/macOS/Windows) termasuk yang mengandung spasi.

        Contoh yang didukung:
        - `bisa tau di dalam ini ada apa : /home/dwddiki/Music/Best Solawat`
        - `di /home/dwddiki/Music/Best Solawat ada lagu apa saja?`
        - `cek ~/Documents/Programming/Python/DWD AI`
        - `isi C:\\Users\\Diki\\My Documents\\Flutter App`
        """
        text = (message or "").strip()
        if not text:
            return None

        # 1. Cek path di dalam tanda kutip atau backtick lebih dulu
        quoted = re.search(
            r"""[`'"]((?:~[\\/]|[a-zA-Z]:[\\/]|/(?:home|Users|mnt|media|opt|var|etc|tmp|srv|root|usr|Volumes)[\\/])[^`'"\n]+)[`'"]""",
            text,
        )
        if quoted:
            return quoted.group(1).strip()

        # 2. Deteksi path eksplisit tanpa kutip (termasuk spasi)
        pattern = re.compile(
            r"((?:~[\\/]|[a-zA-Z]:[\\/]|/(?:home|Users|mnt|media|opt|var|etc|tmp|srv|root|usr|Volumes)(?:[\\/]|$))[^\n?\"'<>|;]*)"
        )
        m = pattern.search(text)
        if not m:
            return None

        raw = m.group(1).strip().rstrip(".,!?:;)")
        if not raw:
            return None

        # Jika path penuh langsung ada di disk -> kembalikan persis!
        expanded = Path(os.path.expanduser(raw))
        if expanded.exists():
            return raw

        # Jika di belakang path masih ada kata pertanyaan (mis. "/home/x/Music/Best Solawat ada apa aja"),
        # pangkas kata dari kanan satu per satu sampai menemukan path nyata yang ada di disk!
        words = raw.split()
        for cut in range(len(words) - 1, 0, -1):
            candidate = " ".join(words[:cut]).rstrip(".,!?:;)")
            if not candidate:
                break
            if Path(os.path.expanduser(candidate)).exists():
                return candidate
            # Coba juga pencocokan case-insensitive lewat _resolve_segments
            if self.resolve_path(candidate) is not None:
                return candidate

        # Jika tetap belum ada di disk, bersihkan ekor kata sambung umum lalu kembalikan
        # agar tetap ditangani secara lokal (TIDAK bocor ke Web Search!).
        cleaned = re.sub(
            r"\s+(?:ada\s+apa.*|ada\s+file.*|isinya\s+apa.*|itu\s+apa.*|dong|ya|sekarang)$",
            "",
            raw,
            flags=re.IGNORECASE,
        ).strip()
        return cleaned or raw

    def describe_missing_path(self, raw_path: str) -> str:
        """Penjelasan jujur bila path lokal tidak ditemukan + daftar isi folder induk terdekat."""
        p = Path(os.path.expanduser(raw_path))
        lines = [
            f"Path lokal **`{raw_path}`** tidak ditemukan di komputer ini.",
        ]
        # Cari folder induk terdekat yang ada
        parent = p.parent
        depth = 0
        while parent != parent.parent and not parent.exists() and depth < 5:
            parent = parent.parent
            depth += 1

        if parent.exists() and parent.is_dir():
            try:
                children = sorted(
                    [c.name + ("/" if c.is_dir() else "") for c in parent.iterdir() if not c.name.startswith(".")],
                    key=str.lower,
                )
                if children:
                    sample = ", ".join(f"`{c}`" for c in children[:15])
                    lines.append(f"- **Isi yang ada di `{parent}`**: {sample}")
                else:
                    lines.append(f"- Folder induk `{parent}` ada, tetapi saat ini kosong.")
            except PermissionError:
                lines.append(f"- Izin akses ditolak untuk membaca folder induk `{parent}`.")
        return "\n".join(lines)

    @staticmethod
    def _find_child_ci(parent: Path, name: str) -> Path | None:
        """Mencari subfolder/file di dalam `parent` secara case-insensitive + fuzzy."""
        if not parent.exists() or not parent.is_dir():
            return None
        direct = parent / name
        if direct.exists():
            return direct.resolve()

        target_l = name.strip().lower()
        best_path: Path | None = None
        best_score = 0.0
        try:
            for item in parent.iterdir():
                item_l = item.name.lower()
                if item_l == target_l:
                    return item.resolve()
                if target_l in item_l and len(target_l) >= 3:
                    sc = 92.0 - abs(len(item_l) - len(target_l)) * 0.5
                    if sc > best_score:
                        best_score = sc
                        best_path = item.resolve()
                elif len(target_l) >= 4:
                    ratio = fuzz.ratio(target_l, item_l)
                    if ratio >= 82 and ratio > best_score:
                        best_score = ratio
                        best_path = item.resolve()
        except PermissionError:
            return None
        return best_path

    def resolve_path(
        self,
        raw_target: str,
        current_dir: str | Path | None = None,
        workspace_path: str | Path | None = None,
    ) -> Path | None:
        """Menyelesaikan path lintas OS dari teks natural atau path eksplisit."""
        cleaned = (raw_target or "").strip().strip("'\"`")
        if not cleaned:
            return Path(current_dir).resolve() if current_dir else self.home_dir

        base_dir = Path(current_dir).resolve() if current_dir and Path(current_dir).exists() else (
            Path(workspace_path).resolve() if workspace_path and Path(workspace_path).exists() else self.home_dir
        )

        # Navigasi naik parent folder ("..", "naik", "kembali")
        if cleaned.lower() in ("..", "parent", "naik", "atas", "kembali"):
            return base_dir.parent

        # 1. Ekspansi `~` atau path absolut Linux/macOS (`/home/...`) atau Windows (`C:\...`)
        if cleaned.startswith("~"):
            expanded = Path(os.path.expanduser(cleaned))
            if expanded.exists():
                return expanded.resolve()
            # Coba resolusi bertahap case-insensitive dari home_dir
            return self._resolve_segments(self.home_dir, cleaned.lstrip("~/\\"))

        if Path(cleaned).is_absolute() or re.match(r"^[a-zA-Z]:[\\/]", cleaned):
            p = Path(cleaned)
            if p.exists():
                return p.resolve()
            # Coba resolusi case-insensitive jika beda kapitalisasi di Linux
            parts = [seg for seg in re.split(r"[\\/]+", cleaned) if seg]
            if parts:
                root = Path(f"{parts[0]}\\") if re.match(r"^[a-zA-Z]:$", parts[0]) else Path("/")
                start_segs = parts[1:] if re.match(r"^[a-zA-Z]:$", parts[0]) else parts
                resolved = self._resolve_segments(root, "/".join(start_segs))
                if resolved:
                    return resolved

        # 2. Cek alias folder standar OS ("documents", "dokumen", "downloads", "desktop", "home", "workspace")
        std_folders = self.get_standard_folders()
        first_seg, *rest_segs = [s for s in re.split(r"[\\/]+", cleaned) if s]
        first_l = first_seg.lower()

        if first_l in ("workspace", "proyek aktif") and workspace_path:
            ws = Path(workspace_path).resolve()
            return self._resolve_segments(ws, "/".join(rest_segs)) if rest_segs else ws

        for canonical, aliases in STANDARD_FOLDER_ALIASES.items():
            if first_l in aliases and canonical in std_folders:
                anchor = std_folders[canonical]
                return self._resolve_segments(anchor, "/".join(rest_segs)) if rest_segs else anchor

        # 3. Cek relatif terhadap `current_dir`, lalu `workspace_path`, lalu `home`, lalu `Documents` & `Programming`
        search_roots = [base_dir]
        if workspace_path and Path(workspace_path).exists():
            search_roots.append(Path(workspace_path).resolve())
        search_roots.append(self.home_dir)
        for key in ("documents", "programming", "downloads", "desktop"):
            if key in std_folders:
                search_roots.append(std_folders[key])

        seen_roots: set[Path] = set()
        for root in search_roots:
            if root in seen_roots:
                continue
            seen_roots.add(root)
            hit = self._resolve_segments(root, cleaned)
            if hit:
                return hit

        return None

    def _resolve_segments(self, anchor: Path, rel_path: str) -> Path | None:
        if not rel_path:
            return anchor
        cur = anchor
        for seg in [s for s in re.split(r"[\\/]+", rel_path) if s]:
            if seg == ".":
                continue
            if seg == "..":
                cur = cur.parent
                continue
            nxt = self._find_child_ci(cur, seg)
            if nxt is None:
                return None
            cur = nxt
        return cur

    # ------------------------------------------------------------------
    # Deteksi & Inspeksi Proyek Pemrograman di Folder Mana Pun
    # ------------------------------------------------------------------

    def detect_project_in_dir(self, directory: Path) -> dict[str, Any] | None:
        """Mendeteksi apakah direktori merupakan sebuah proyek coding beserta metadata utamanya."""
        if not directory.exists() or not directory.is_dir():
            return None

        matched_marker: str | None = None
        meta: dict[str, str] | None = None
        for fname, info in PROJECT_MARKERS.items():
            if (directory / fname).exists():
                matched_marker = fname
                meta = info
                break

        if not matched_marker or not meta:
            return None

        details: dict[str, Any] = {
            "name": directory.name,
            "path": str(directory),
            "project_type": meta["type"],
            "language": meta["language"],
            "marker_file": matched_marker,
            "dependencies": [],
        }

        marker_path = directory / matched_marker
        try:
            content = marker_path.read_text(encoding="utf-8", errors="ignore")[:12000]
            if matched_marker == "pubspec.yaml":
                m_name = re.search(r"^name:\s*([A-Za-z0-9_-]+)", content, re.MULTILINE)
                if m_name:
                    details["name"] = m_name.group(1)
                if "flutter:" in content:
                    details["project_type"] = "Flutter"
                deps = re.findall(r"^\s{2}([a-z][a-z0-9_]+)\s*:", content, re.MULTILINE)
                details["dependencies"] = [d for d in deps if d not in ("sdk", "flutter_test", "uses-material-design")][:12]
            elif matched_marker == "package.json":
                pkg = json.loads(content)
                details["name"] = pkg.get("name", directory.name)
                all_deps = list((pkg.get("dependencies") or {}).keys()) + list((pkg.get("devDependencies") or {}).keys())
                details["dependencies"] = all_deps[:12]
            elif matched_marker == "requirements.txt":
                deps = [
                    re.split(r"[=<>!~\[ ]", line.strip())[0]
                    for line in content.splitlines()
                    if line.strip() and not line.strip().startswith("#")
                ]
                details["dependencies"] = [d for d in deps if d][:12]
            elif matched_marker == "go.mod":
                m_mod = re.search(r"^module\s+(\S+)", content, re.MULTILINE)
                if m_mod:
                    details["name"] = m_mod.group(1)
                m_go = re.search(r"^go\s+([0-9.]+)", content, re.MULTILINE)
                if m_go:
                    details["sdk_version"] = m_go.group(1)
            elif matched_marker == "Cargo.toml":
                m_name = re.search(r'^name\s*=\s*"([^"]+)"', content, re.MULTILINE)
                if m_name:
                    details["name"] = m_name.group(1)
            elif matched_marker in ("build.gradle.kts", "build.gradle"):
                deps = re.findall(r'implementation\s*\(?\s*["\']([^"\']+)["\']', content)
                details["dependencies"] = deps[:10]
        except Exception:
            pass

        return details

    def inspect_directory(self, target_dir: str | Path, max_entries: int = 40) -> dict[str, Any]:
        """Membaca isi folder OS, mendeteksi proyek aktif dan sub-proyek di dalamnya."""
        path = Path(target_dir).expanduser().resolve()
        if not path.exists():
            return {"ok": False, "error": f"Folder tidak ditemukan: {path}"}
        if not path.is_dir():
            return {"ok": False, "error": f"Path bukan sebuah folder: {path}"}

        subdirs: list[dict[str, Any]] = []
        files: list[dict[str, Any]] = []
        detected_projects: list[dict[str, Any]] = []

        self_project = self.detect_project_in_dir(path)
        if self_project:
            detected_projects.append(self_project)

        try:
            entries = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except PermissionError:
            return {"ok": False, "error": f"Izin akses ditolak untuk membaca folder: {path}"}

        total_dirs_count = 0
        total_files_count = 0
        total_size_bytes = 0

        for item in entries:
            if item.name.startswith(".") and item.name not in (".vscode",):
                continue
            if item.is_dir():
                if item.name in SKIP_DIRS:
                    continue
                total_dirs_count += 1
                proj = self.detect_project_in_dir(item)
                if proj:
                    detected_projects.append(proj)
                else:
                    # Cek 1 level lebih dalam (mis. Documents/Programming/Flutter/<app>)
                    try:
                        for sub in sorted(item.iterdir()):
                            if sub.is_dir() and not sub.name.startswith(".") and sub.name not in SKIP_DIRS:
                                sub_proj = self.detect_project_in_dir(sub)
                                if sub_proj and len(detected_projects) < 15:
                                    detected_projects.append(sub_proj)
                    except PermissionError:
                        pass

                if len(subdirs) < max_entries:
                    subdirs.append(
                        {
                            "name": item.name,
                            "path": str(item),
                            "project_type": proj["project_type"] if proj else None,
                        }
                    )
            elif item.is_file():
                total_files_count += 1
                try:
                    size_bytes = item.stat().st_size
                except OSError:
                    size_bytes = 0
                total_size_bytes += size_bytes
                if len(files) < max_entries:
                    files.append(
                        {
                            "name": item.name,
                            "path": str(item),
                            "ext": item.suffix.lower(),
                            "size_bytes": size_bytes,
                        }
                    )

        return {
            "ok": True,
            "path": str(path),
            "name": path.name or str(path),
            "parent_path": str(path.parent),
            "is_project": self_project is not None,
            "current_project": self_project,
            "detected_projects": detected_projects[:15],
            "total_directories": total_dirs_count,
            "total_files": total_files_count,
            "total_size_bytes": total_size_bytes,
            "directories": subdirs,
            "files": files,
            "total_dirs_shown": len(subdirs),
            "total_files_shown": len(files),
        }

    def find_in_directory(
        self, base_dir: str | Path, keyword: str, max_depth: int = 4, max_results: int = 20
    ) -> list[dict[str, Any]]:
        """Mencari file/folder/proyek berdasarkan kata kunci secara aman & terukur."""
        root = Path(base_dir).expanduser().resolve()
        if not root.exists() or not root.is_dir():
            return []

        kw = (keyword or "").strip().lower()
        if not kw:
            return []

        results: list[dict[str, Any]] = []
        root_depth = len(root.parts)

        for dirpath, dirnames, filenames in os.walk(root):
            cur = Path(dirpath)
            depth = len(cur.parts) - root_depth
            if depth >= max_depth:
                dirnames[:] = []
            else:
                dirnames[:] = sorted(
                    d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
                )

            for dname in list(dirnames):
                if kw in dname.lower():
                    full = cur / dname
                    proj = self.detect_project_in_dir(full)
                    results.append(
                        {
                            "kind": "project" if proj else "directory",
                            "name": dname,
                            "path": str(full),
                            "relative_path": str(full.relative_to(root)),
                            "project_type": proj["project_type"] if proj else None,
                        }
                    )
                    if len(results) >= max_results:
                        return results

            for fname in filenames:
                if fname.startswith("."):
                    continue
                if kw in fname.lower():
                    full = cur / fname
                    results.append(
                        {
                            "kind": "file",
                            "name": fname,
                            "path": str(full),
                            "relative_path": str(full.relative_to(root)),
                            "project_type": None,
                        }
                    )
                    if len(results) >= max_results:
                        return results

        return results

    def read_file_safe(self, file_path: str | Path, max_chars: int = 8000) -> dict[str, Any]:
        """Membaca isi file teks/kode di OS secara aman (blokir file rahasia & biner)."""
        path = Path(file_path).expanduser().resolve()
        if not path.exists() or not path.is_file():
            return {"ok": False, "error": f"File tidak ditemukan: {path}"}

        if path.name.lower() in SENSITIVE_FILENAMES or path.suffix.lower() in SENSITIVE_EXTENSIONS:
            return {
                "ok": False,
                "error": f"Akses diblokir demi keamanan: `{path.name}` termasuk file kredensial/kunci privat.",
            }

        try:
            size = path.stat().st_size
            if size > 512 * 1024:
                return {
                    "ok": False,
                    "error": f"File `{path.name}` terlalu besar ({round(size / 1024)} KB) untuk dibaca langsung ke chat.",
                }
            raw_bytes = path.read_bytes()
            if b"\x00" in raw_bytes[:1024]:
                return {"ok": False, "error": f"File `{path.name}` adalah file biner (bukan teks/kode)."}
            text = raw_bytes.decode("utf-8", errors="replace")
        except PermissionError:
            return {"ok": False, "error": f"Izin akses ditolak untuk membaca `{path}`."}
        except OSError as exc:
            return {"ok": False, "error": f"Gagal membaca file: {exc}"}

        truncated = len(text) > max_chars
        return {
            "ok": True,
            "name": path.name,
            "path": str(path),
            "ext": path.suffix.lower(),
            "lines": len(text.splitlines()),
            "size_bytes": len(raw_bytes),
            "truncated": truncated,
            "content": text[:max_chars],
        }

    def compute_recursive_size(self, target_dir: str | Path, max_files: int = 80000) -> dict[str, Any]:
        """Menghitung total ukuran rekursif (GB/MB/KB), jumlah file, & 5 item terbesar di folder OS."""
        path = Path(target_dir).expanduser().resolve()
        if not path.exists() or not path.is_dir():
            return {"ok": False, "error": f"Folder tidak ditemukan: {path}"}

        total_bytes = 0
        total_files = 0
        total_dirs = 0
        truncated = False
        top_files: list[tuple[int, str]] = []

        for root, dirs, files in os.walk(path, followlinks=False):
            total_dirs += len(dirs)
            for fname in files:
                total_files += 1
                fpath = os.path.join(root, fname)
                try:
                    sz = os.path.getsize(fpath)
                except OSError:
                    sz = 0
                total_bytes += sz
                if len(top_files) < 5 or sz > top_files[-1][0]:
                    rel = os.path.relpath(fpath, path)
                    top_files.append((sz, rel))
                    top_files.sort(key=lambda x: x[0], reverse=True)
                    top_files = top_files[:5]
                if total_files >= max_files:
                    truncated = True
                    break
            if truncated:
                break

        gb = total_bytes / (1024 ** 3)
        mb = total_bytes / (1024 ** 2)
        return {
            "ok": True,
            "path": str(path),
            "total_bytes": total_bytes,
            "total_gb": round(gb, 2),
            "total_mb": round(mb, 1),
            "total_files": total_files,
            "total_dirs": total_dirs,
            "truncated": truncated,
            "largest_files": [
                {"relative_path": rel, "size_bytes": sz, "size_mb": round(sz / (1024 ** 2), 1)}
                for sz, rel in top_files
            ],
        }

    def format_directory_markdown(self, info: dict[str, Any], os_info: dict[str, Any]) -> str:
        """Memformat hasil inspeksi folder OS menjadi ringkasan Markdown yang jelas."""
        if not info.get("ok"):
            return f"Tidak dapat membuka folder: {info.get('error', 'Error tidak diketahui')}"

        lines = [
            f"**Lokasi Aktif ({os_info['os_label']}):** `{info['path']}`",
        ]

        if info.get("current_project"):
            cp = info["current_project"]
            deps = ", ".join(f"`{d}`" for d in cp.get("dependencies", [])[:8]) or "-"
            lines.append(
                f"- **Proyek Terdeteksi**: **{cp['name']}** ({cp['project_type']}, marker `{cp['marker_file']}`)"
            )
            lines.append(f"- **Dependensi Utama**: {deps}")

        sub_projects = [
            p for p in info.get("detected_projects", []) if p["path"] != info["path"]
        ]
        if sub_projects:
            lines.append(f"\n**Proyek Coding Ditemukan di Sini ({len(sub_projects)}):**")
            for p in sub_projects[:10]:
                rel = os.path.relpath(p["path"], info["path"])
                lines.append(f"- `{rel}` — **{p['project_type']}** (`{p['marker_file']}`)")

        dirs = info.get("directories", [])
        files = info.get("files", [])
        total_dirs = info.get("total_directories", len(dirs))
        total_files = info.get("total_files", len(files))
        total_bytes = int(info.get("total_size_bytes") or 0)

        def _fmt_size(sz: int) -> str:
            if sz >= 1024 * 1024:
                return f"{sz / (1024 * 1024):.1f} MB"
            if sz >= 1024:
                return f"{sz / 1024:.1f} KB"
            return f"{sz} B"

        if total_dirs == 0 and total_files == 0:
            lines.append("- Folder ini saat ini **kosong** (0 subfolder, 0 file).")
        else:
            size_note = f", total ukuran file: `{_fmt_size(total_bytes)}`" if total_bytes > 0 else ""
            lines.append(f"- **Ringkasan Isi**: `{total_dirs}` subfolder, `{total_files}` file{size_note}")

        if dirs:
            dir_names = ", ".join(f"`{d['name']}/`" for d in dirs[:20])
            more_d = f" *(+{total_dirs - len(dirs[:20])} lainnya)*" if total_dirs > 20 else ""
            lines.append(f"\n**Subfolder ({total_dirs}):** {dir_names}{more_d}")

        if files:
            lines.append(f"\n**Daftar File ({total_files}):**")
            for f in files[:25]:
                sz = _fmt_size(int(f.get("size_bytes") or 0))
                lines.append(f"- `{f['name']}` ({sz})")
            if total_files > 25:
                lines.append(f"- *...dan {total_files - 25} file lainnya.*")

        lines.append(
            "\n*Tip: Anda bisa lanjut mengetik `masuk ke folder <nama>`, `baca proyek <nama>`, `cari <kata> di sini`, atau pakai `@` + path folder.*"
        )
        return "\n".join(lines)

