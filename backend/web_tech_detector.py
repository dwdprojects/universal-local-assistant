"""Detektor Tech Stack Web (Wappalyzer-Style 100% Lokal & Berbasis Bukti Nyata).

Menganalisis HTTP Response Headers, Cookies, DOM/HTML attributes, aset `<script>`/`<link>`,
variabel global `window.*`, serta request XHR/Fetch yang benar-benar teramati oleh Browser Agent
untuk mengidentifikasi:
- Web Server & CDN (Nginx, Apache, Cloudflare, LiteSpeed, Caddy, Vercel, dll.)
- Backend / Fullstack Framework (Laravel, Livewire, Inertia.js, Filament, Next.js, Nuxt, PHP, Django, Express, dll.)
- Frontend JS & CSS Framework (React, Vue, Alpine.js, Tailwind CSS, Bootstrap, jQuery, Axios, dll.)
- Library Chart / Peta / Ikon (ApexCharts, Chart.js, ECharts, Highcharts, Leaflet, Font Awesome, Lucide, dll.)
- Build Tool / Bundler (Vite, Webpack) & Security Headers (HSTS, CSP, X-Frame-Options, dll.)
- Daftar Menu / Fitur Aplikasi (read-only) untuk eksplorasi multi-halaman otomatis.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse


_UNSAFE_NAV_RE = re.compile(
    r"\b(logout|log[\s_-]?out|sign[\s_-]?out|keluar|delete|hapus|destroy|remove|"
    r"download|export|print|cetak|reset|truncate|revoke|cancel|batalkan)\b",
    re.IGNORECASE,
)


def collect_browser_tech_signals(page: Any) -> dict[str, Any]:
    """Menjalankan 1x inspeksi DOM/JS cepat pada halaman aktif untuk mengumpulkan sidik jari teknologi."""
    try:
        return page.evaluate(
            """() => {
                const scripts = Array.from(document.querySelectorAll('script[src]'))
                    .map(s => s.getAttribute('src') || '')
                    .filter(Boolean)
                    .slice(0, 60);
                const inlineScripts = Array.from(document.querySelectorAll('script:not([src])'))
                    .map(s => (s.textContent || '').slice(0, 500))
                    .join('\\n')
                    .slice(0, 4000);
                const styles = Array.from(document.querySelectorAll('link[rel="stylesheet"], link[href]'))
                    .map(l => l.getAttribute('href') || '')
                    .filter(Boolean)
                    .slice(0, 60);
                const metas = {};
                for (const m of document.querySelectorAll('meta[name], meta[property]')) {
                    const k = (m.getAttribute('name') || m.getAttribute('property') || '').toLowerCase();
                    if (k) metas[k] = (m.getAttribute('content') || '').slice(0, 140);
                }

                // Deteksi atribut & kelas DOM khas framework
                const htmlSample = (document.documentElement ? document.documentElement.outerHTML : '').slice(0, 25000);
                const allClasses = Array.from(document.querySelectorAll('[class]'))
                    .slice(0, 160)
                    .map(el => typeof el.className === 'string' ? el.className : '')
                    .join(' ');

                // Cek variabel CSS Tailwind (--tw-*)
                let hasTailwindVar = false;
                try {
                    for (const sheet of Array.from(document.styleSheets).slice(0, 12)) {
                        try {
                            const rules = sheet.cssRules || [];
                            for (let i = 0; i < Math.min(rules.length, 60); i++) {
                                if ((rules[i].cssText || '').includes('--tw-')) {
                                    hasTailwindVar = true;
                                    break;
                                }
                            }
                        } catch (_) {}
                        if (hasTailwindVar) break;
                    }
                } catch (_) {}

                const domFlags = {
                    has_inertia_data_page: Boolean(document.querySelector('[data-page]')),
                    has_livewire_attr: Boolean(document.querySelector('[wire\\\\:id], [wire\\\\:snapshot]')),
                    has_alpine_attr: Boolean(document.querySelector('[x-data], [x-show], [x-init]')),
                    has_filament_cls: /\\bfi-(?:sidebar|topbar|body|main|btn|page)\\b/.test(allClasses),
                    has_vue_scoped: /data-v-[a-f0-9]{6,}/i.test(htmlSample),
                    has_react_root: Boolean(document.querySelector('[data-reactroot], #__next')) || Object.keys(document.getElementById('root') || document.getElementById('app') || {}).some(k => k.startsWith('__react')),
                    has_next_data: Boolean(document.getElementById('__NEXT_DATA__')),
                    has_nuxt_root: Boolean(document.getElementById('__nuxt') || document.getElementById('__NUXT__')),
                    has_angular_ver: Boolean(document.querySelector('[ng-version]')),
                    has_svelte_cls: /\\bsvelte-[a-z0-9]+\\b/i.test(allClasses),
                    has_htmx_attr: Boolean(document.querySelector('[hx-get], [hx-post], [hx-swap]')),
                    has_apexcharts_dom: Boolean(document.querySelector('.apexcharts-canvas, .apexcharts-svg')),
                    has_chart_canvas: document.querySelectorAll('canvas').length,
                    has_leaflet_dom: Boolean(document.querySelector('.leaflet-container')),
                    has_datatables_dom: Boolean(document.querySelector('.dataTables_wrapper, table.dataTable')),
                    has_bootstrap_cls: /\\b(?:container-fluid|btn-primary|navbar-expand|col-md-|form-control)\\b/.test(allClasses),
                    has_tailwind_var: hasTailwindVar,
                    has_tailwind_utility_cls: /\\b(?:bg-(?:slate|gray|zinc|white|blue|green|emerald|indigo)-[0-9]{2,3}|grid-cols-\\d|rounded-(?:lg|xl|2xl)|space-y-\\d|px-\\d|py-\\d)\\b/.test(allClasses),
                    has_radix_shadcn: Boolean(document.querySelector('[data-radix-popper-content-wrapper], [data-slot]')),
                    has_fontawesome: Boolean(document.querySelector('i.fa, i.fas, i.far, i.fab, .fa-solid, .fa-regular')),
                    has_lucide_svg: Boolean(document.querySelector('svg.lucide')),
                    has_heroicons_hint: /heroicon/i.test(htmlSample),
                    has_module_script: Boolean(document.querySelector('script[type="module"]')),
                };

                const globals = {
                    React: Boolean(window.React || window.__REACT_DEVTOOLS_GLOBAL_HOOK__),
                    Vue: Boolean(window.Vue || window.__VUE__ || window.__VUE_DEVTOOLS_GLOBAL_HOOK__),
                    Next: Boolean(window.__NEXT_DATA__ || window.next),
                    Nuxt: Boolean(window.__NUXT__ || window.$nuxt),
                    Alpine: Boolean(window.Alpine),
                    Livewire: Boolean(window.Livewire || window.livewire),
                    Filament: Boolean(window.filamentData || window.Filament),
                    Inertia: Boolean(window.Inertia),
                    jQuery: Boolean(window.jQuery || (window.$ && window.$.fn && window.$.fn.jquery)),
                    jQueryVersion: (window.jQuery && window.jQuery.fn && window.jQuery.fn.jquery) || '',
                    Bootstrap: Boolean(window.bootstrap),
                    ApexCharts: Boolean(window.ApexCharts),
                    ChartJS: Boolean(window.Chart),
                    ECharts: Boolean(window.echarts),
                    Highcharts: Boolean(window.Highcharts),
                    Leaflet: Boolean(window.L && window.L.map),
                    Axios: Boolean(window.axios),
                    SweetAlert: Boolean(window.Swal),
                    DataTables: Boolean(window.jQuery && window.jQuery.fn && window.jQuery.fn.dataTable),
                    Sentry: Boolean(window.Sentry || window.__SENTRY__),
                    GoogleAnalytics: Boolean(window.gtag || window.ga || window.dataLayer),
                };

                // Kumpulkan daftar menu/navigasi (sidebar/header) untuk analisis fitur & eksplorasi aman
                const navLinks = [];
                const seenHref = new Set();
                const navNodes = document.querySelectorAll('aside a[href], nav a[href], [role="navigation"] a[href], .sidebar a[href], a[href]');
                for (const a of navNodes) {
                    const text = (a.innerText || a.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
                    const href = a.href || '';
                    if (!text || text.length > 55 || !href || href.startsWith('javascript:') || href.startsWith('mailto:')) continue;
                    if (seenHref.has(href)) continue;
                    seenHref.add(href);
                    navLinks.push({ text, href });
                    if (navLinks.length >= 25) break;
                }

                return {
                    scripts,
                    styles,
                    inline_scripts_sample: inlineScripts,
                    metas,
                    dom_flags: domFlags,
                    globals,
                    nav_links: navLinks,
                };
            }"""
        )
    except Exception:
        return {}


def detect_tech_stack(
    response_headers: dict[str, str],
    cookies: list[dict[str, Any]],
    signals: dict[str, Any],
    network_entries: list[dict[str, Any]],
    final_url: str = "",
) -> dict[str, Any]:
    """Menganalisis seluruh bukti nyata menjadi daftar Tech Stack terstruktur + Security Headers."""
    hdrs = {str(k).lower(): str(v) for k, v in (response_headers or {}).items()}
    cookie_names = {str(c.get("name") or "").lower(): str(c.get("name") or "") for c in (cookies or [])}
    scripts = [str(s) for s in (signals.get("scripts") or [])]
    styles = [str(s) for s in (signals.get("styles") or [])]
    all_assets = "\n".join(scripts + styles + [str(n.get("url") or "") for n in (network_entries or [])])
    all_assets_low = all_assets.lower()
    inline_js = str(signals.get("inline_scripts_sample") or "").lower()
    metas = {str(k).lower(): str(v) for k, v in (signals.get("metas") or {}).items()}
    dom = signals.get("dom_flags") or {}
    gl = signals.get("globals") or {}

    categories: dict[str, list[dict[str, str]]] = {
        "Web Server & Infrastruktur": [],
        "Backend / Fullstack": [],
        "Frontend Framework & JS": [],
        "CSS & UI Kit": [],
        "Chart, Peta, & Visualisasi": [],
        "Bundler, Font, & Lainnya": [],
    }

    def _add(cat: str, name: str, evidence: str) -> None:
        bucket = categories[cat]
        if not any(item["name"] == name for item in bucket):
            bucket.append({"name": name, "evidence": evidence})

    # --- 1. Web Server & CDN ---
    srv_hdr = hdrs.get("server", "")
    if srv_hdr:
        if "cloudflare" in srv_hdr.lower() or "cf-ray" in hdrs:
            _add("Web Server & Infrastruktur", "Cloudflare (CDN / Proxy)", f"header Server/cf-ray")
        if "nginx" in srv_hdr.lower():
            _add("Web Server & Infrastruktur", f"Nginx ({srv_hdr})", f"header Server: {srv_hdr}")
        elif "apache" in srv_hdr.lower():
            _add("Web Server & Infrastruktur", f"Apache ({srv_hdr})", f"header Server: {srv_hdr}")
        elif "litespeed" in srv_hdr.lower():
            _add("Web Server & Infrastruktur", f"LiteSpeed ({srv_hdr})", f"header Server: {srv_hdr}")
        elif "caddy" in srv_hdr.lower():
            _add("Web Server & Infrastruktur", "Caddy", f"header Server: {srv_hdr}")
        elif "cloudflare" not in srv_hdr.lower():
            _add("Web Server & Infrastruktur", srv_hdr, f"header Server: {srv_hdr}")
    elif "cf-ray" in hdrs:
        _add("Web Server & Infrastruktur", "Cloudflare", "header cf-ray")
    if "x-vercel-id" in hdrs:
        _add("Web Server & Infrastruktur", "Vercel", "header x-vercel-id")
    if "x-nf-request-id" in hdrs:
        _add("Web Server & Infrastruktur", "Netlify", "header x-nf-request-id")

    # --- 2. Backend / Fullstack ---
    xpb = hdrs.get("x-powered-by", "")
    if "php" in xpb.lower() or "phpsessid" in cookie_names:
        _add("Backend / Fullstack", f"PHP ({xpb})" if xpb else "PHP", f"header/cookie ({xpb or 'PHPSESSID'})")
    if "express" in xpb.lower() or "connect.sid" in cookie_names:
        _add("Backend / Fullstack", "Node.js / Express", f"header/cookie ({xpb or 'connect.sid'})")
    if "asp.net" in xpb.lower() or any("asp.net" in c for c in cookie_names):
        _add("Backend / Fullstack", "ASP.NET", "header/cookie ASP.NET")
    if "next.js" in xpb.lower() or dom.get("has_next_data") or gl.get("Next") or "/_next/" in all_assets_low:
        _add("Backend / Fullstack", "Next.js", "aset /_next/ atau __NEXT_DATA__")
    if dom.get("has_nuxt_root") or gl.get("Nuxt") or "/_nuxt/" in all_assets_low:
        _add("Backend / Fullstack", "Nuxt.js", "aset /_nuxt/ atau __NUXT__")

    # Laravel ecosystem (sangat populer di portal pemerintahan/aplikasi web Indonesia!)
    laravel_ev: list[str] = []
    for cname in cookie_names:
        if "laravel" in cname or cname == "xsrf-token" or cname.endswith("_session"):
            laravel_ev.append(f"cookie `{cookie_names[cname]}`")
    if "csrf-token" in metas and (laravel_ev or dom.get("has_livewire_attr") or dom.get("has_inertia_data_page") or "/build/assets/" in all_assets_low):
        laravel_ev.append("meta `csrf-token`")
    if "x-inertia" in hdrs or dom.get("has_inertia_data_page") or gl.get("Inertia"):
        _add("Backend / Fullstack", "Inertia.js", "atribut `data-page` / header `x-inertia`")
        laravel_ev.append("Inertia.js")
    if dom.get("has_livewire_attr") or gl.get("Livewire") or "/livewire/" in all_assets_low:
        _add("Backend / Fullstack", "Laravel Livewire", "atribut `wire:*` / script Livewire")
        laravel_ev.append("Livewire")
    if dom.get("has_filament_cls") or gl.get("Filament") or "/filament/" in all_assets_low:
        _add("Backend / Fullstack", "Filament Admin (Laravel)", "kelas `fi-*` / aset Filament")
        laravel_ev.append("Filament")
    if laravel_ev:
        _add("Backend / Fullstack", "Laravel (PHP)", ", ".join(dict.fromkeys(laravel_ev))[:90])

    if "wp-content" in all_assets_low or "wordpress" in metas.get("generator", "").lower():
        _add("Backend / Fullstack", "WordPress", "aset wp-content / meta generator")
    if "csrftoken" in cookie_names and "laravel" not in " ".join(cookie_names):
        _add("Backend / Fullstack", "Django (Python)", "cookie `csrftoken`")
    if "ci_session" in cookie_names:
        _add("Backend / Fullstack", "CodeIgniter (PHP)", "cookie `ci_session`")
    if "jsessionid" in cookie_names:
        _add("Backend / Fullstack", "Java / Spring / Servlet", "cookie `JSESSIONID`")

    # --- 3. Frontend Framework & JS ---
    if gl.get("React") or dom.get("has_react_root") or "react-dom" in all_assets_low:
        _add("Frontend Framework & JS", "React", "React runtime / DOM root")
    if gl.get("Vue") or dom.get("has_vue_scoped") or "vue" in all_assets_low:
        _add("Frontend Framework & JS", "Vue.js", "Vue runtime / atribut `data-v-*`")
    if gl.get("Alpine") or dom.get("has_alpine_attr") or "alpinejs" in all_assets_low:
        _add("Frontend Framework & JS", "Alpine.js", "atribut `x-data`/`x-show` atau `window.Alpine`")
    if dom.get("has_angular_ver"):
        _add("Frontend Framework & JS", "Angular", "atribut `ng-version`")
    if dom.get("has_svelte_cls"):
        _add("Frontend Framework & JS", "Svelte", "kelas `svelte-*`")
    if dom.get("has_htmx_attr") or "htmx" in all_assets_low:
        _add("Frontend Framework & JS", "HTMX", "atribut `hx-*`")
    if gl.get("jQuery") or "jquery" in all_assets_low:
        ver = f" {gl['jQueryVersion']}" if gl.get("jQueryVersion") else ""
        _add("Frontend Framework & JS", f"jQuery{ver}", "`window.jQuery` / script jquery")
    if gl.get("Axios") or "axios" in all_assets_low:
        _add("Frontend Framework & JS", "Axios", "`window.axios` / bundle axios")
    if gl.get("SweetAlert") or "sweetalert" in all_assets_low:
        _add("Frontend Framework & JS", "SweetAlert2", "`window.Swal`")
    if gl.get("DataTables") or dom.get("has_datatables_dom") or "datatables" in all_assets_low:
        _add("Frontend Framework & JS", "DataTables", "`.dataTable` / plugin DataTables")

    # --- 4. CSS & UI Kit ---
    if dom.get("has_tailwind_var") or dom.get("has_tailwind_utility_cls") or "tailwind" in all_assets_low:
        ev = "CSS custom properties `--tw-*`" if dom.get("has_tailwind_var") else "kelas utilitas Tailwind (`bg-*`, `rounded-*`, `grid-cols-*`)"
        _add("CSS & UI Kit", "Tailwind CSS", ev)
    if gl.get("Bootstrap") or dom.get("has_bootstrap_cls") or "bootstrap" in all_assets_low:
        _add("CSS & UI Kit", "Bootstrap", "aset/kelas Bootstrap")
    if dom.get("has_radix_shadcn"):
        _add("CSS & UI Kit", "Radix UI / shadcn/ui", "atribut `data-radix-*` / `data-slot`")
    if "daisyui" in all_assets_low:
        _add("CSS & UI Kit", "DaisyUI", "aset/tema DaisyUI")
    if "flowbite" in all_assets_low:
        _add("CSS & UI Kit", "Flowbite", "aset Flowbite")
    if dom.get("has_fontawesome") or "font-awesome" in all_assets_low or "fontawesome" in all_assets_low:
        _add("CSS & UI Kit", "Font Awesome", "ikon `.fa*` / stylesheet Font Awesome")
    if dom.get("has_lucide_svg") or "lucide" in all_assets_low:
        _add("CSS & UI Kit", "Lucide Icons", "SVG `.lucide`")
    if dom.get("has_heroicons_hint") or "heroicons" in all_assets_low:
        _add("CSS & UI Kit", "Heroicons", "SVG Heroicons")

    # --- 5. Chart & Visualisasi ---
    if gl.get("ApexCharts") or dom.get("has_apexcharts_dom") or "apexcharts" in all_assets_low or "apexcharts" in inline_js:
        _add("Chart, Peta, & Visualisasi", "ApexCharts", "`.apexcharts-canvas` / `window.ApexCharts`")
    if gl.get("ChartJS") or "chart.js" in all_assets_low or "chart.umd" in all_assets_low or "new chart(" in inline_js:
        _add("Chart, Peta, & Visualisasi", "Chart.js", "`window.Chart` / script Chart.js")
    if gl.get("ECharts") or "echarts" in all_assets_low:
        _add("Chart, Peta, & Visualisasi", "Apache ECharts", "`window.echarts`")
    if gl.get("Highcharts") or "highcharts" in all_assets_low:
        _add("Chart, Peta, & Visualisasi", "Highcharts", "`window.Highcharts`")
    if gl.get("Leaflet") or dom.get("has_leaflet_dom") or "leaflet" in all_assets_low:
        _add("Chart, Peta, & Visualisasi", "Leaflet.js (Peta)", "`.leaflet-container` / `window.L`")
    if (dom.get("has_chart_canvas") or 0) > 0 and not categories["Chart, Peta, & Visualisasi"]:
        _add("Chart, Peta, & Visualisasi", f"HTML5 Canvas Chart ({dom['has_chart_canvas']} canvas)", "elemen `<canvas>` di halaman")

    # --- 6. Bundler, Font, & Observability ---
    if "/build/assets/" in all_assets_low or "/@vite/" in all_assets_low or (dom.get("has_module_script") and "/assets/" in all_assets_low):
        _add("Bundler, Font, & Lainnya", "Vite (ES Module Bundler)", "bundle `/build/assets/` atau `<script type=\"module\">`")
    elif "webpack" in all_assets_low or "chunk." in all_assets_low:
        _add("Bundler, Font, & Lainnya", "Webpack", "chunk aset Webpack")
    if "fonts.googleapis.com" in all_assets_low or "fonts.bunny.net" in all_assets_low:
        font_src = "Bunny Fonts" if "fonts.bunny.net" in all_assets_low else "Google Fonts"
        _add("Bundler, Font, & Lainnya", font_src, "stylesheet font eksternal")
    if gl.get("Sentry") or "sentry" in all_assets_low:
        _add("Bundler, Font, & Lainnya", "Sentry (Error Tracking)", "`window.Sentry`")
    if gl.get("GoogleAnalytics") or "googletagmanager" in all_assets_low:
        _add("Bundler, Font, & Lainnya", "Google Analytics / GTM", "`gtag`/`dataLayer`")

    # --- Security Headers Summary ---
    sec_headers = {
        "HSTS (Strict-Transport-Security)": "strict-transport-security" in hdrs,
        "CSP (Content-Security-Policy)": "content-security-policy" in hdrs,
        "X-Frame-Options": "x-frame-options" in hdrs,
        "X-Content-Type-Options": "x-content-type-options" in hdrs,
        "Referrer-Policy": "referrer-policy" in hdrs,
    }

    # --- API / XHR Endpoints teramati ---
    api_endpoints: list[str] = []
    for n in network_entries or []:
        rtype = str(n.get("resource_type") or "").lower()
        u = str(n.get("url") or "")
        if rtype in ("xhr", "fetch") or "/api/" in u.lower() or "/livewire/" in u.lower():
            parsed = urlparse(u)
            short = f"{n.get('method', 'GET')} {parsed.path}" + (f" [{n.get('status')}]" if n.get("status") else "")
            if short not in api_endpoints:
                api_endpoints.append(short)
        if len(api_endpoints) >= 12:
            break

    # --- Menu Navigasi Aman (read-only) untuk eksplorasi halaman internal ---
    base_host = urlparse(final_url).netloc.lower() if final_url else ""
    detected_menus: list[dict[str, str]] = []
    safe_explore_links: list[dict[str, str]] = []
    for nav in signals.get("nav_links") or []:
        label = str(nav.get("text") or "").strip()
        href = str(nav.get("href") or "").strip()
        if not label or not href:
            continue
        detected_menus.append({"label": label, "href": href})
        p_href = urlparse(href)
        is_same_origin = (not base_host) or (p_href.netloc.lower() == base_host)
        is_diff_page = href.rstrip("/") != final_url.rstrip("/")
        if is_same_origin and is_diff_page and not _UNSAFE_NAV_RE.search(f"{label} {p_href.path}"):
            safe_explore_links.append({"label": label, "href": href})

    non_empty_cats = {k: v for k, v in categories.items() if v}
    total_detected = sum(len(v) for v in non_empty_cats.values())

    return {
        "total_detected": total_detected,
        "categories": non_empty_cats,
        "security_headers": sec_headers,
        "api_endpoints": api_endpoints,
        "detected_menus": detected_menus[:20],
        "safe_explore_links": safe_explore_links[:6],
        "script_count": len(scripts),
        "style_count": len(styles),
        "cookies_names": list(cookie_names.values())[:10],
    }

