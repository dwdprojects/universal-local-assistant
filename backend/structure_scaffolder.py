"""Generator Struktur Folder & File Lokal (Folder Baru, Preset Flutter Cubit, & Parser Tree `.md`).

Menangani perintah bahasa alami tanpa perlu memilih menu khusus:
1. Bikin folder baru:
   - "buat folder baru components dan utils disini"
   - "bikin folder lib/features/auth/presentation/cubit"
2. Bikin struktur folder + file dari file `.md` (`@STRUKTUR.md`, `@PLAN.md`) atau tree ASCII di prompt:
   - "buat struktur folder sesuai @STRUKTUR.md"
   - "bikin folder dan file sesuai perintah di @plan.md"
3. Preset struktur Flutter BLoC / Cubit Clean Architecture otomatis:
   - "buat struktur folder fitur auth flutter cubit"

Folder langsung dibuat secara non-destruktif (`mkdir(parents=True, exist_ok=True)`), sedangkan
file-file baru di-stage sebagai `proposed_changes` agar user tetap bisa meninjau dan klik
`Accept All` di VS Code.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from file_creator import _EXT_LANG_MAP, _starter_content, _to_pascal


_CREATE_VERB_RE = re.compile(
    r"\b(buat(?:kan)?|bikin(?:kan)?|create|bangun|generate|scaffold|mkdir|setup|susun|ikuti|eksekusi|terapkan)\b",
    re.IGNORECASE,
)

_STRUCTURE_HINT_RE = re.compile(
    r"\b(struktur\s+(?:folder|direktori|file|proyek|project|fitur|clean\s+architecture)|"
    r"folder\s+(?:dan\s+file|sesuai)|sesuai\s+(?:perintah|instruksi|aturan|panduan|isi)?\s*(?:file\s+)?@?[\w.-]+\.md|"
    r"berdasarkan\s+@?[\w.-]+\.md|dari\s+(?:file\s+)?@?[\w.-]+\.md|clean\s+architecture)\b",
    re.IGNORECASE,
)

_FOLDER_ONLY_RE = re.compile(
    r"\b(?:buat(?:kan)?|bikin(?:kan)?|create|tambah(?:kan)?|mkdir)\s+"
    r"(?:(?:sebuah|beberapa|\d+)\s+)?(?:folder|direktori|dir)(?:\s+baru)?\b",
    re.IGNORECASE,
)

_KNOWN_EXTS = set(_EXT_LANG_MAP.keys()) | {".gitkeep", ".gitignore", ".env", ".lock"}


def _to_snake(name: str) -> str:
    s = re.sub(r"(?<!^)(?=[A-Z])", "_", (name or "").strip()).lower()
    return re.sub(r"[^a-z0-9_]+", "_", s).strip("_") or "feature"


def _sanitize_rel_path(raw: str) -> str:
    cleaned = (raw or "").strip().strip("`'\"()[]")
    cleaned = cleaned.replace("\\", "/")
    # Buang komentar inline seperti `# UI murni` atau `// keterangan` atau `— deskripsi`
    cleaned = re.split(r"\s+(?:#|//|—|--|\(|<-|->)", cleaned, maxsplit=1)[0].strip()
    cleaned = cleaned.lstrip("./")
    parts = [p for p in cleaned.split("/") if p and p not in (".", "..")]
    safe_parts = [re.sub(r"[^A-Za-z0-9_.-]", "_", p) for p in parts]
    return "/".join(p for p in safe_parts if p)


def _is_file_path(rel_path: str, explicit_dir: bool = False) -> bool:
    if explicit_dir or rel_path.endswith("/"):
        return False
    name = Path(rel_path).name
    if "." not in name:
        return False
    ext = Path(name).suffix.lower()
    return ext in _KNOWN_EXTS or bool(re.match(r"^\.[a-z0-9]{1,6}$", ext))


def _smart_file_content(rel_path: str, sibling_files: list[str]) -> tuple[str, str]:
    """Boilerplate cerdas termasuk pola Flutter Clean Architecture (Cubit/BLoC/UseCase/Repo/Model)."""
    fname = Path(rel_path).name
    low = fname.lower()
    stem = Path(fname).stem

    if low.endswith(".dart"):
        if low.endswith("_state.dart"):
            base = _to_pascal(re.sub(r"_state$", "", stem))
            code = (
                "import 'package:equatable/equatable.dart';\n\n"
                f"enum {base}Status {{ initial, loading, success, failure }}\n\n"
                f"class {base}State extends Equatable {{\n"
                f"  final {base}Status status;\n"
                "  final String? errorMessage;\n\n"
                f"  const {base}State({{\n"
                f"    this.status = {base}Status.initial,\n"
                "    this.errorMessage,\n"
                "  });\n\n"
                f"  {base}State copyWith({{\n"
                f"    {base}Status? status,\n"
                "    String? errorMessage,\n"
                "  }) {\n"
                f"    return {base}State(\n"
                "      status: status ?? this.status,\n"
                "      errorMessage: errorMessage,\n"
                "    );\n"
                "  }\n\n"
                "  @override\n"
                "  List<Object?> get props => [status, errorMessage];\n"
                "}\n"
            )
            return "dart", code

        if low.endswith("_cubit.dart"):
            base_snake = re.sub(r"_cubit$", "", stem)
            base = _to_pascal(base_snake)
            code = (
                "import 'package:flutter_bloc/flutter_bloc.dart';\n"
                f"import '{base_snake}_state.dart';\n\n"
                f"class {base}Cubit extends Cubit<{base}State> {{\n"
                f"  {base}Cubit() : super(const {base}State());\n\n"
                "  Future<void> load() async {\n"
                f"    emit(state.copyWith(status: {base}Status.loading));\n"
                "    try {\n"
                "      // TODO: Panggil UseCase domain di sini\n"
                "      if (isClosed) return;\n"
                f"      emit(state.copyWith(status: {base}Status.success));\n"
                "    } catch (e) {\n"
                "      if (isClosed) return;\n"
                f"      emit(state.copyWith(status: {base}Status.failure, errorMessage: e.toString()));\n"
                "    }\n"
                "  }\n"
                "}\n"
            )
            return "dart", code

        if low.endswith("_page.dart"):
            base_snake = re.sub(r"_page$", "", stem)
            base = _to_pascal(base_snake)
            code = (
                "import 'package:flutter/material.dart';\n"
                "import 'package:flutter_bloc/flutter_bloc.dart';\n"
                f"import '../cubit/{base_snake}_cubit.dart';\n"
                f"import '../cubit/{base_snake}_state.dart';\n\n"
                f"class {base}Page extends StatelessWidget {{\n"
                f"  const {base}Page({{super.key}});\n\n"
                "  @override\n"
                "  Widget build(BuildContext context) {\n"
                "    return BlocProvider(\n"
                f"      create: (_) => {base}Cubit()..load(),\n"
                f"      child: BlocBuilder<{base}Cubit, {base}State>(\n"
                "        builder: (context, state) {\n"
                "          return Scaffold(\n"
                f"            appBar: AppBar(title: const Text('{base}')),\n"
                f"            body: Center(child: Text('Status: ${{state.status.name}}')),\n"
                "          );\n"
                "        },\n"
                "      ),\n"
                "    );\n"
                "  }\n"
                "}\n"
            )
            return "dart", code

        if low.endswith("_entity.dart"):
            cls = _to_pascal(stem)
            return (
                "dart",
                "import 'package:equatable/equatable.dart';\n\n"
                f"class {cls} extends Equatable {{\n"
                "  final String id;\n\n"
                f"  const {cls}({{required this.id}});\n\n"
                "  @override\n"
                "  List<Object?> get props => [id];\n"
                "}\n",
            )

        if low.endswith("_model.dart"):
            cls = _to_pascal(stem)
            return (
                "dart",
                f"class {cls} {{\n"
                "  final String id;\n\n"
                f"  const {cls}({{required this.id}});\n\n"
                f"  factory {cls}.fromJson(Map<String, dynamic> json) {{\n"
                f"    return {cls}(id: (json['id'] ?? '').toString());\n"
                "  }\n\n"
                "  Map<String, dynamic> toJson() => {'id': id};\n"
                "}\n",
            )

        if low.endswith("_repository.dart"):
            cls = _to_pascal(stem)
            return (
                "dart",
                f"abstract class {cls} {{\n"
                "  Future<void> fetchData();\n"
                "}\n",
            )

        if low.endswith("_repository_impl.dart"):
            cls = _to_pascal(stem)
            return (
                "dart",
                f"class {cls} {{\n"
                "  // TODO: Implementasikan kontrak Repository dari layer domain\n"
                "}\n",
            )

        if low.endswith("_usecase.dart"):
            cls = _to_pascal(stem)
            return (
                "dart",
                f"class {cls} {{\n"
                "  Future<void> call() async {\n"
                "    // TODO: Panggil repository domain di sini\n"
                "  }\n"
                "}\n",
            )

        if low.endswith("_datasource.dart"):
            cls = _to_pascal(stem)
            return (
                "dart",
                f"abstract class {cls} {{\n"
                "  Future<Map<String, dynamic>> fetchRemote();\n"
                "}\n",
            )

    return _starter_content(fname, [Path(f).name for f in sibling_files])


def parse_markdown_structure(md_text: str, feature_name: str = "") -> tuple[list[str], list[str]]:
    """Mengekstrak daftar folder dan file relatif dari tree ASCII atau daftar bullet di file `.md`."""
    raw = (md_text or "").replace("\r\n", "\n")
    if feature_name:
        feat_snake = _to_snake(feature_name)
        raw = re.sub(r"\{(?:feature_name|nama_fitur|feature|fitur)\}", feat_snake, raw, flags=re.IGNORECASE)

    folders: list[str] = []
    files: list[str] = []

    def _add_folder(p: str) -> None:
        p = p.strip("/")
        if p and p not in folders:
            folders.append(p)

    def _add_file(p: str) -> None:
        p = p.strip("/")
        if p and p not in files:
            files.append(p)
            parent = Path(p).parent.as_posix()
            if parent and parent != ".":
                _add_folder(parent)

    # 1. Prioritas: parse tree ASCII (`├──`, `└──`, `│`, `|--`, `` `-- ``)
    tree_lines = raw.splitlines()
    has_ascii_tree = any(re.search(r"(?:├──|└──|\|--|`--)", ln) for ln in tree_lines)
    if has_ascii_tree:
        stack: list[tuple[int, str]] = []  # (depth_level, segment_name)
        for line in tree_lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("```") or stripped.startswith("#"):
                continue

            m_branch = re.match(r"^([ │\t|]*)(?:├──|└──|\|--|`--)\s*(.+)$", line)
            if m_branch:
                prefix = m_branch.group(1).replace("\t", "    ")
                # Hitung kedalaman berdasarkan panjang prefix (umumnya 3-4 karakter per level)
                depth = (len(prefix) // 3) + 1
                raw_item = m_branch.group(2).strip()
                raw_no_comment = re.split(r"\s+(?:#|//|—|--)", raw_item, maxsplit=1)[0].strip()
                explicit_dir = raw_no_comment.endswith("/")
                # Abaikan placeholder wildcard seperti `*_cubit.dart` kecuali punya nama spesifik
                if "*" in raw_no_comment and feature_name:
                    raw_no_comment = raw_no_comment.replace("*", _to_snake(feature_name))
                elif "*" in raw_no_comment:
                    continue
                seg = _sanitize_rel_path(raw_no_comment)
                if not seg:
                    continue
                while stack and stack[-1][0] >= depth:
                    stack.pop()
                full_rel = "/".join([s[1] for s in stack] + [seg])
                if _is_file_path(full_rel, explicit_dir=explicit_dir):
                    _add_file(full_rel)
                else:
                    _add_folder(full_rel)
                    stack.append((depth, seg))
            else:
                # Cek apakah baris ini adalah root folder tree tepat di atas `├──` (mis. `lib/` atau `lib/features/auth/`)
                no_comment = re.split(r"\s+(?:#|//)", stripped, maxsplit=1)[0].strip()
                if no_comment.endswith("/") and " " not in no_comment:
                    root_seg = _sanitize_rel_path(no_comment)
                    if root_seg:
                        stack = [(0, root_seg)]
                        _add_folder(root_seg)

    # 2. Fallback / pelengkap: daftar path eksplisit dalam bullet/backtick (mis. `` - `src/services/api.ts` ``)
    if not folders and not files:
        for line in tree_lines:
            for m in re.finditer(r"`([A-Za-z0-9_./-]+/?)`", line):
                cand = m.group(1).strip()
                if "/" not in cand and not cand.endswith("/"):
                    continue
                explicit_dir = cand.endswith("/")
                safe = _sanitize_rel_path(cand)
                if not safe or safe.startswith("http"):
                    continue
                if _is_file_path(safe, explicit_dir=explicit_dir):
                    _add_file(safe)
                else:
                    _add_folder(safe)

    return folders, files


def _build_flutter_cubit_preset(feature_name: str, use_bloc: bool = False) -> tuple[list[str], list[str]]:
    """Preset standar Clean Architecture Flutter BLoC / Cubit."""
    feat = _to_snake(feature_name)
    root = f"lib/features/{feat}"
    state_dir = "bloc" if use_bloc else "cubit"
    folders = [
        f"{root}/data/datasources",
        f"{root}/data/models",
        f"{root}/data/repositories",
        f"{root}/domain/entities",
        f"{root}/domain/repositories",
        f"{root}/domain/usecases",
        f"{root}/presentation/{state_dir}",
        f"{root}/presentation/pages/views",
    ]
    files = [
        f"{root}/domain/entities/{feat}_entity.dart",
        f"{root}/domain/repositories/{feat}_repository.dart",
        f"{root}/domain/usecases/get_{feat}_usecase.dart",
        f"{root}/data/models/{feat}_model.dart",
        f"{root}/data/datasources/{feat}_remote_datasource.dart",
        f"{root}/data/repositories/{feat}_repository_impl.dart",
        f"{root}/presentation/{state_dir}/{feat}_state.dart",
        f"{root}/presentation/{state_dir}/{feat}_{state_dir}.dart",
        f"{root}/presentation/pages/{feat}_page.dart",
    ]
    return folders, files


def _extract_folder_names_from_prompt(message: str) -> list[str]:
    """Mengekstrak nama-nama folder dari prompt seperti 'buat folder baru components dan utils disini'."""
    m = re.search(
        r"(?:folder|direktori|dir|mkdir)(?:\s+baru)?(?:\s+(?:bernama|nama|dengan\s+nama))?\s*[:=]?\s*(.+)$",
        message.strip(),
        re.IGNORECASE,
    )
    if not m:
        return []
    tail = m.group(1).strip().rstrip("?.!")
    # Buang kata lokasi & keterangan di akhir/awal
    tail = re.sub(
        r"\b(disini|di\s+sini|di\s+folder\s+ini|di\s+workspace(?:\s+ini)?|dong|ya|sekarang|untuk\s+.+)$",
        "",
        tail,
        flags=re.IGNORECASE,
    ).strip()
    tail = re.sub(r"^(?:disini|di\s+sini|di\s+folder\s+ini)\s+", "", tail, flags=re.IGNORECASE).strip()

    raw_parts = re.split(r"\s*(?:,|\bdan\b|\band\b|\bsama\b|\bserta\b)\s*", tail, flags=re.IGNORECASE)
    stop_words = {
        "baru", "folder", "direktori", "dir", "disini", "sini", "ini", "untuk", "dengan",
        "bernama", "nama", "di", "ke", "dalam", "yang", "sesuai", "perintah", "file",
    }
    folders: list[str] = []
    for part in raw_parts:
        # Ambil token path valid pertama dalam potongan
        toks = [t for t in part.strip().split() if t.lower() not in stop_words]
        if not toks:
            continue
        cand = _sanitize_rel_path(toks[0])
        if cand and not _is_file_path(cand) and cand not in folders:
            folders.append(cand)
    return folders[:15]


def detect_structure_or_folder_request(
    message: str,
    target_dir: str | Path | None = None,
    attached_files: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Router lokal untuk: bikin folder, bikin struktur dari file `.md`/tree ASCII, atau preset Flutter Cubit."""
    msg = (message or "").strip()
    if not msg or not _CREATE_VERB_RE.search(msg):
        return None

    # Jangan tangkap jika user bertanya tentang fungsi/konsep ("buat fungsi baca file")
    if re.search(r"\b(fungsi|function|method|contoh)\s+(?:baca|read|parse|kirim|fetch)\b", msg, re.IGNORECASE):
        return None

    base_dir = Path(target_dir).expanduser().resolve() if target_dir else None
    attached = attached_files or []
    md_files = [
        f for f in attached
        if str(f.get("fileName") or "").lower().endswith(".md") and str(f.get("content") or "").strip()
    ]

    # Deteksi nama fitur opsional dari prompt (mis. "fitur auth", "feature product")
    feat_match = re.search(r"\b(?:fitur|feature|modul|module)\s+([a-zA-Z][a-zA-Z0-9_-]{1,30})\b", msg, re.IGNORECASE)
    feature_name = feat_match.group(1) if feat_match else ""

    folders: list[str] = []
    files: list[str] = []
    origin_label = "Local Structure Scaffolder"

    # Mode 1: Ada file `.md` terlampir (@STRUKTUR.md / @PLAN.md) + perintah buat struktur/folder/file sesuai .md
    if md_files and (
        _STRUCTURE_HINT_RE.search(msg)
        or re.search(r"\b(folder|struktur|file|scaffold|buatkan|bikinkan|ikuti|jalankan|terapkan)\b", msg, re.IGNORECASE)
    ):
        md_doc = md_files[0]
        folders, files = parse_markdown_structure(str(md_doc.get("content") or ""), feature_name=feature_name)
        origin_label = f"Markdown Scaffolder ({md_doc.get('fileName')})"

    # Mode 2: Tree ASCII langsung di-paste di prompt
    if not folders and not files and re.search(r"(?:├──|└──|\|--|`--)", msg):
        folders, files = parse_markdown_structure(msg, feature_name=feature_name)
        origin_label = "ASCII Tree Scaffolder"

    # Mode 3: Preset Struktur Folder Flutter Clean Architecture (BLoC / Cubit)
    if (
        not folders
        and not files
        and _STRUCTURE_HINT_RE.search(msg)
        and re.search(r"\b(flutter|cubit|bloc|clean\s+architecture)\b", msg, re.IGNORECASE)
    ):
        use_bloc = bool(re.search(r"\bbloc\b", msg, re.IGNORECASE) and not re.search(r"\bcubit\b", msg, re.IGNORECASE))
        folders, files = _build_flutter_cubit_preset(feature_name or "sample", use_bloc=use_bloc)
        origin_label = f"Flutter {'BLoC' if use_bloc else 'Cubit'} Clean Architecture Scaffolder"

    # Mode 4: Bikin 1 atau beberapa folder baru saja ("buat folder baru components dan utils disini")
    if not folders and not files and _FOLDER_ONLY_RE.search(msg):
        folders = _extract_folder_names_from_prompt(msg)
        origin_label = "Local Folder Creator"

    if not folders and not files:
        return None

    # Eksekusi pembuatan folder nyata di disk (aman di dalam base_dir, non-destruktif)
    created_folders: list[str] = []
    if base_dir and base_dir.exists() and base_dir.is_dir():
        for rel_dir in folders[:40]:
            target_p = (base_dir / rel_dir).resolve()
            try:
                target_p.relative_to(base_dir)
            except ValueError:
                continue
            target_p.mkdir(parents=True, exist_ok=True)
            created_folders.append(rel_dir)
    else:
        created_folders = list(folders[:40])

    # Stage file-file starter (maks 16 file per batch) sebagai proposed_changes siap Accept All di VS Code
    proposals: list[dict[str, Any]] = []
    for rel_file in files[:16]:
        safe_rel = _sanitize_rel_path(rel_file)
        if not safe_rel:
            continue
        lang, code = _smart_file_content(safe_rel, files)
        full_target = ""
        if base_dir:
            cand_p = (base_dir / safe_rel).resolve()
            try:
                cand_p.relative_to(base_dir)
                full_target = str(cand_p)
            except ValueError:
                continue
        proposals.append(
            {
                "file_name": safe_rel,
                "target_path": full_target,
                "language": lang,
                "code": code,
                "action_hint": "create",
                "replace_full": True,
            }
        )

    dir_label = f" di `{base_dir}`" if base_dir else ""
    parts: list[str] = []
    if created_folders:
        f_list = "\n".join(f"- `{d}/`" for d in created_folders[:20])
        more_f = f"\n- *...dan {len(created_folders) - 20} folder lainnya*" if len(created_folders) > 20 else ""
        parts.append(f"**{len(created_folders)} Folder Berhasil Dibuat{dir_label}:**\n{f_list}{more_f}")
    if proposals:
        p_list = "\n".join(
            f"- **`{p['file_name']}`** (`{p['language']}`, {len(p['code'].splitlines())} baris)"
            for p in proposals
        )
        parts.append(
            f"**{len(proposals)} File Siap Dibuat (Klik `Accept All` untuk Menyimpan):**\n{p_list}"
        )

    return {
        "answer": "\n\n".join(parts),
        "language": proposals[0]["language"] if proposals else "plaintext",
        "code": proposals[0]["code"] if proposals else "",
        "created_folders": created_folders,
        "proposals": proposals,
        "source_label": f"Sumber: {origin_label} ({len(created_folders)} folder, {len(proposals)} file)",
    }

