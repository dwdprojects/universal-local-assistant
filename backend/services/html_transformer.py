"""Transformasi HTML5 lokal (100% Python murni) untuk file `.html` yang dilampirkan."""

from __future__ import annotations

import re
from pathlib import Path


def transform_attached_html(
    message: str, file_name: str, original_content: str
) -> tuple[str, str] | None:
    """Merapikan struktur HTML5 & tema gelap non-destruktif sambil menjaga `<style>` & `<script>` user."""
    msg_l = (message or "").lower()
    wants_dark = any(k in msg_l for k in ("dark", "gelap", "hitam"))
    wants_edit = any(
        k in msg_l
        for k in (
            "ubah", "edit", "rapikan", "perbaiki", "lengkapi", "tambah", "buat",
            "ganti", "dark", "gelap", "style", "warna", "tampilan", "modern",
            "tombol", "button", "bantu", "update", "judul", "heading",
        )
    )
    if not wants_edit:
        return None

    style_match = re.search(r"<style[^>]*>([\s\S]*?)</style>", original_content, re.IGNORECASE)
    script_match = re.search(r"<script[^>]*>([\s\S]*?)</script>", original_content, re.IGNORECASE)
    body_match = re.search(r"<body[^>]*>([\s\S]*?)</body>", original_content, re.IGNORECASE)

    existing_style = style_match.group(1).strip() if style_match else ""
    existing_script = script_match.group(1).strip() if script_match else ""
    existing_body = body_match.group(1).strip() if body_match else ""

    if wants_dark:
        bg_val = "#0f172a"
        card_bg = "#1e293b"
        fg_val = "#f1f5f9"
        h2_val = "#93c5fd"
        mode_note = "tema gelap (dark mode)"
    else:
        bg_val = "#f8fafc"
        card_bg = "#ffffff"
        fg_val = "#1e293b"
        h2_val = "#34495e"
        mode_note = "struktur HTML5 lengkap dan rapi"

    title_text = Path(file_name).stem.replace("_", " ").title()
    if existing_style:
        updated_style = existing_style
        if wants_dark:
            updated_style = re.sub(
                r"background-color\s*:\s*[^;]+;",
                f"background-color: {bg_val};",
                updated_style,
                flags=re.IGNORECASE,
            )
            if "color:" not in updated_style.lower():
                updated_style = f"    body {{ color: {fg_val}; }}\n{updated_style}"
            updated_style = re.sub(
                r"(h2\s*\{[^}]*color\s*:\s*)([^;]+)(;)",
                rf"\g<1>{h2_val}\g<3>",
                updated_style,
                flags=re.IGNORECASE,
            )
        extra_css = (
            f"\n    .card {{\n"
            f"      max-width: 680px;\n"
            f"      margin: 24px auto;\n"
            f"      padding: 24px;\n"
            f"      background: {card_bg};\n"
            f"      color: {fg_val};\n"
            f"      border-radius: 10px;\n"
            f"      border: 1px solid rgba(148, 163, 184, 0.25);\n"
            f"    }}\n"
            f"    .btn {{\n"
            f"      padding: 10px 16px;\n"
            f"      border: none;\n"
            f"      border-radius: 6px;\n"
            f"      background: #2563eb;\n"
            f"      color: #ffffff;\n"
            f"      font-weight: 600;\n"
            f"      cursor: pointer;\n"
            f"    }}"
            if ".card" not in updated_style
            else ""
        )
        final_style = f"    {updated_style}{extra_css}"
    else:
        final_style = (
            f"    body {{\n"
            f"      font-family: system-ui, -apple-system, sans-serif;\n"
            f"      background-color: {bg_val};\n"
            f"      color: {fg_val};\n"
            f"      margin: 24px;\n"
            f"      text-align: center;\n"
            f"    }}\n"
            f"    h1 {{ font-size: 2.2rem; margin-bottom: 8px; }}\n"
            f"    h2 {{ color: {h2_val}; font-size: 1.35rem; margin-top: 0; }}"
        )

    if existing_body:
        clean_body = re.sub(r"<style[^>]*>[\s\S]*?</style>", "", existing_body, flags=re.IGNORECASE)
        clean_body = re.sub(r"<script[^>]*>[\s\S]*?</script>", "", clean_body, flags=re.IGNORECASE).strip()
        final_body = clean_body or (
            f'  <main class="card">\n'
            f"    <h1>{title_text}</h1>\n"
            f"    <h2>Halaman HTML5 siap digunakan</h2>\n"
            f'    <button class="btn" id="btnTest" type="button">Klik untuk Uji</button>\n'
            f"  </main>"
        )
    else:
        final_body = (
            f'  <main class="card">\n'
            f"    <h1>{title_text}</h1>\n"
            f"    <h2>Halaman HTML5 terstruktur rapi</h2>\n"
            f'    <p id="infoText">File <code>{file_name}</code> sudah dilengkapi tag HTML5 semantik.</p>\n'
            f'    <button class="btn" id="btnTest" type="button">Uji Interaksi</button>\n'
            f"  </main>"
        )

    if existing_script:
        final_script = existing_script
    else:
        final_script = (
            "    document.getElementById('btnTest')?.addEventListener('click', () => {\n"
            "      const info = document.getElementById('infoText');\n"
            "      if (info) info.textContent = 'Interaksi tombol berhasil berjalan!';\n"
            "    });"
        )

    result_html = (
        f"<!DOCTYPE html>\n"
        f'<html lang="id">\n'
        f"<head>\n"
        f'  <meta charset="UTF-8" />\n'
        f'  <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
        f"  <title>{title_text}</title>\n"
        f"  <style>\n"
        f"{final_style}\n"
        f"  </style>\n"
        f"</head>\n"
        f"<body>\n"
        f"{final_body}\n\n"
        f"  <script>\n"
        f"{final_script}\n"
        f"  </script>\n"
        f"</body>\n"
        f"</html>"
    )
    explanation = (
        f"Saya menyiapkan pembaruan untuk **`{file_name}`** dengan {mode_note} "
        f"(melengkapi `<!DOCTYPE html>`, `<head>`, `<body>` sambil mempertahankan "
        f"`<style>` dan `<script>` yang sudah Anda tulis). Silakan tinjau **Diff** lalu klik **Accept** jika sudah sesuai."
    )
    return explanation, result_html

