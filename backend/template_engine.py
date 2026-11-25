"""Universal Code Template Engine berbasis Jinja2 dengan auto-discovery folder.

Menyimpan template kode di `templates/<language>/<nama_template>.j2`.
EXTENSIBLE: user cukup menambahkan folder bahasa baru atau file `.j2` baru di
dalam `templates/` tanpa perlu mengubah kode Python inti.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, TemplateNotFound, meta


@dataclass
class TemplateInfo:
    """Metadata satu file template hasil auto-discovery."""

    name: str          # Nama template tanpa ekstensi (mis. "go_read_json")
    language: str      # Nama folder bahasa (mis. "go")
    relative_path: str # Path relatif dari templates/ (mis. "go/go_read_json.j2")
    description: str = ""
    variables: list[str] = field(default_factory=list)


class TemplateEngine:
    """Mesin auto-discovery dan rendering template kode lintas bahasa dengan Jinja2."""

    SUPPORTED_EXTENSIONS = (".j2", ".jinja", ".jinja2", ".tmpl")

    def __init__(self, templates_dir: str | Path) -> None:
        self.templates_dir = Path(templates_dir)
        self.templates_dir.mkdir(parents=True, exist_ok=True)
        self.env = Environment(
            loader=FileSystemLoader(str(self.templates_dir)),
            autoescape=False,
            trim_blocks=True,
            lstrip_blocks=True,
            keep_trailing_newline=True,
        )
        self._registry: dict[str, TemplateInfo] = {}
        self._by_language: dict[str, list[TemplateInfo]] = {}
        self.discover()

    def discover(self) -> dict[str, TemplateInfo]:
        """Memindai ulang seluruh subfolder di `templates/` secara otomatis."""
        self._registry.clear()
        self._by_language.clear()

        if not self.templates_dir.exists():
            return {}

        for lang_dir in sorted(self.templates_dir.iterdir()):
            if not lang_dir.is_dir() or lang_dir.name.startswith("."):
                continue

            lang_name = lang_dir.name.lower()
            lang_templates: list[TemplateInfo] = []

            for file_path in sorted(lang_dir.iterdir()):
                if not file_path.is_file():
                    continue
                if file_path.suffix.lower() not in self.SUPPORTED_EXTENSIONS:
                    continue

                rel_path = file_path.relative_to(self.templates_dir).as_posix()
                tmpl_name = file_path.stem
                raw_source = file_path.read_text(encoding="utf-8")

                # Ekstrak deskripsi opsional dari komentar header Jinja2: {# description: ... #}
                desc_match = re.search(
                    r"\{#\s*description:\s*(.+?)\s*#\}", raw_source, re.IGNORECASE
                )
                description = (
                    desc_match.group(1).strip()
                    if desc_match
                    else f"Template {tmpl_name} ({lang_name})"
                )

                # Deteksi seluruh variabel dinamis yang dipakai template lewat AST Jinja2
                try:
                    parsed = self.env.parse(raw_source)
                    variables = sorted(meta.find_undeclared_variables(parsed))
                except Exception:
                    variables = []

                info = TemplateInfo(
                    name=tmpl_name,
                    language=lang_name,
                    relative_path=rel_path,
                    description=description,
                    variables=variables,
                )
                # Daftarkan dengan nama pendek dan nama ber-prefix bahasa
                self._registry[tmpl_name] = info
                self._registry[f"{lang_name}/{tmpl_name}"] = info
                lang_templates.append(info)

            if lang_templates:
                self._by_language[lang_name] = lang_templates

        return dict(self._registry)

    def list_templates(self, language: str | None = None) -> list[dict[str, Any]]:
        """Mengembalikan daftar seluruh template yang tersedia (auto-refresh ringan)."""
        self.discover()
        items: list[TemplateInfo] = []
        if language:
            items = self._by_language.get(language.lower().strip(), [])
        else:
            for lang_list in self._by_language.values():
                items.extend(lang_list)

        return [
            {
                "name": t.name,
                "language": t.language,
                "relative_path": t.relative_path,
                "description": t.description,
                "variables": t.variables,
            }
            for t in items
        ]

    def get_template_info(
        self, template_name: str, language: str | None = None
    ) -> TemplateInfo | None:
        """Mencari metadata template berdasarkan nama (dan bahasa jika diberikan)."""
        if not template_name:
            return None

        key = template_name.strip()
        if language:
            lang_key = f"{language.lower().strip()}/{key}"
            if lang_key in self._registry:
                return self._registry[lang_key]

        if key in self._registry:
            return self._registry[key]

        # Re-discover sekali agar file template baru yang baru ditambahkan user langsung terdeteksi
        self.discover()
        if language:
            lang_key = f"{language.lower().strip()}/{key}"
            if lang_key in self._registry:
                return self._registry[lang_key]
        return self._registry.get(key)

    def render(
        self,
        template_name: str,
        variables: dict[str, Any] | None = None,
        language: str | None = None,
    ) -> dict[str, Any]:
        """Merender template Jinja2 dengan variabel dinamis dan nilai default aman."""
        info = self.get_template_info(template_name, language=language)
        if not info:
            raise TemplateNotFound(
                f"Template '{template_name}' tidak ditemukan di {self.templates_dir}"
            )

        # Kirim hanya variabel yang benar-benar terisi agar `| default(...)` idiomatik
        # di dalam masing-masing file template `.j2` tetap bekerja secara alami.
        context: dict[str, Any] = {
            k: v for k, v in (variables or {}).items() if v is not None and str(v).strip() != ""
        }
        # Sinkronkan widget_name jika class_name diekstrak dari prompt
        if "class_name" in context and "widget_name" not in context:
            context["widget_name"] = context["class_name"]

        template = self.env.get_template(info.relative_path)
        rendered_code = template.render(**context).strip()

        return {
            "code": rendered_code,
            "template_name": info.name,
            "template_path": f"templates/{info.relative_path}",
            "language": info.language,
            "variables_used": {k: context[k] for k in info.variables if k in context},
        }
