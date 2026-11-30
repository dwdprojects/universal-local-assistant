"""CLI Continuous Knowledge Learning untuk GitHub Actions (Gratis, 24/7 saat laptop mati).

Alur aman anti-poisoning:
1. Harvest kandidat dari `OpenSourceKnowledgeHarvester` (GitHub OSS berlisensi permisif
   + Official Releases + pub.dev/PyPI/npm/crates.io).
2. Dedupe terhadap `knowledge_base.json` (by ID & kemiripan `rapidfuzz` >= 86%).
3. Verifikasi tiap snippet kode memakai `CodeVerifier` (sandbox, `shell=False`); kode gagal
   sintaks/kompilasi langsung ditolak.
4. Uji batch lewat `RegressionGate` pada 100 kasus `eval/golden_set.json`; jika gagal, lakukan
   seleksi individual agar hanya kandidat yang TIDAK menurunkan akurasi / TIDAK menaikkan
   halusinasi yang boleh dipromosikan.
5. Tulis perubahan secara atomic ke `knowledge_base.json` & catat audit riwayat ke
   `eval/learning_history.json`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from accuracy.calibration import ConfidenceCalibrator
from db_manager import IndexDatabase
from eval.regression_gate import RegressionGate
from knowledge_base import KnowledgeBase
from learning.teacher_synthesizer import VerifiedTeacherSynthesizer
from learning.web_harvester import OpenSourceKnowledgeHarvester, normalize_language_name
from template_engine import TemplateEngine
from verification.code_verifier import CodeVerifier


_AUTO_LANG_REGISTRY: dict[str, dict[str, Any]] = {
    "php": {"display_name": "PHP", "file_ext": ".php", "run_cmd": "php {file}", "project_cmd": "composer init", "keywords": ["php", "laravel", "composer", "symfony", "artisan"], "comment_prefix": "//"},
    "java": {"display_name": "Java", "file_ext": ".java", "run_cmd": "java {file}", "project_cmd": "mvn archetype:generate", "keywords": ["java", "spring", "spring boot", "maven", "gradle", "jvm"], "comment_prefix": "//"},
    "csharp": {"display_name": "C# (.NET)", "file_ext": ".cs", "run_cmd": "dotnet run", "project_cmd": "dotnet new console -n {name}", "keywords": ["csharp", "c#", "dotnet", "aspnet", "linq"], "comment_prefix": "//"},
    "cpp": {"display_name": "C++", "file_ext": ".cpp", "run_cmd": "g++ {file} -o app && ./app", "project_cmd": "cmake", "keywords": ["cpp", "c++", "cmake", "stl", "std::"], "comment_prefix": "//"},
    "c": {"display_name": "C", "file_ext": ".c", "run_cmd": "gcc {file} -o app && ./app", "project_cmd": "make", "keywords": ["clang", "gcc", "malloc", "struct", "pointer"], "comment_prefix": "//"},
    "swift": {"display_name": "Swift", "file_ext": ".swift", "run_cmd": "swift {file}", "project_cmd": "swift package init", "keywords": ["swift", "swiftui", "ios", "xcode", "uikit"], "comment_prefix": "//"},
    "ruby": {"display_name": "Ruby", "file_ext": ".rb", "run_cmd": "ruby {file}", "project_cmd": "rails new {name}", "keywords": ["ruby", "rails", "gem", "bundler", "sinatra"], "comment_prefix": "#"},
    "sql": {"display_name": "SQL", "file_ext": ".sql", "run_cmd": "", "project_cmd": "", "keywords": ["sql", "postgresql", "mysql", "sqlite", "select", "join"], "comment_prefix": "--"},
    "bash": {"display_name": "Bash / Shell", "file_ext": ".sh", "run_cmd": "bash {file}", "project_cmd": "", "keywords": ["bash", "shell", "linux", "sh", "grep", "awk"], "comment_prefix": "#"},
    "elixir": {"display_name": "Elixir", "file_ext": ".ex", "run_cmd": "elixir {file}", "project_cmd": "mix new {name}", "keywords": ["elixir", "phoenix", "genserver", "otp", "mix"], "comment_prefix": "#"},
    "zig": {"display_name": "Zig", "file_ext": ".zig", "run_cmd": "zig run {file}", "project_cmd": "zig init", "keywords": ["zig", "comptime", "allocator"], "comment_prefix": "//"},
    "lua": {"display_name": "Lua", "file_ext": ".lua", "run_cmd": "lua {file}", "project_cmd": "", "keywords": ["lua", "luajit", "neovim"], "comment_prefix": "--"},
    "scala": {"display_name": "Scala", "file_ext": ".scala", "run_cmd": "scala {file}", "project_cmd": "sbt new", "keywords": ["scala", "sbt", "akka", "zio"], "comment_prefix": "//"},
    "vue": {"display_name": "Vue.js", "file_ext": ".vue", "run_cmd": "npm run dev", "project_cmd": "npm create vue@latest", "keywords": ["vue", "vuejs", "nuxt", "pinia"], "comment_prefix": "//"},
    "svelte": {"display_name": "Svelte", "file_ext": ".svelte", "run_cmd": "npm run dev", "project_cmd": "npx sv create", "keywords": ["svelte", "sveltekit"], "comment_prefix": "//"},
    "docker": {"display_name": "Docker", "file_ext": ".dockerfile", "run_cmd": "docker build .", "project_cmd": "", "keywords": ["docker", "dockerfile", "compose", "container"], "comment_prefix": "#"},
}


def _auto_register_languages(kb: KnowledgeBase, promoted_entries: list[dict[str, Any]]) -> list[str]:
    """Otomatis mendaftarkan bahasa pemrograman baru ke `knowledge_base.json['languages']` tanpa edit kode."""
    langs_map = dict(kb.data.get("languages") or {})
    added_langs: list[str] = []
    for entry in promoted_entries:
        lang = normalize_language_name(entry.get("language"))
        if not lang or lang in ("general", "unknown") or lang in langs_map:
            continue
        preset = _AUTO_LANG_REGISTRY.get(lang)
        if preset:
            langs_map[lang] = dict(preset)
        else:
            langs_map[lang] = {
                "display_name": lang.upper() if len(lang) <= 3 else lang.replace("_", " ").title(),
                "file_ext": f".{lang}",
                "run_cmd": "",
                "project_cmd": "",
                "keywords": [lang],
                "comment_prefix": "//",
            }
        added_langs.append(lang)
    if added_langs:
        kb.data["languages"] = langs_map
    return added_langs


def _is_duplicate_of_existing(cand: dict[str, Any], existing_entries: list[dict[str, Any]]) -> bool:
    cand_id = str(cand.get("id") or "")
    cand_qs = [str(q).lower().strip() for q in (cand.get("question_examples") or []) if q]
    cand_lang = str(cand.get("language") or "general").lower()
    cand_kws = {str(k).lower().strip() for k in (cand.get("keywords") or []) if k}
    cand_tags = set(cand.get("tags") or [])
    is_versioned_official = bool(cand_tags & {"official_release", "official_registry"})

    for ex in existing_entries:
        if cand_id and str(ex.get("id") or "") == cand_id:
            return True
        # Rilis / registry resmi yang memiliki ID berbeda (artinya versi baru!) bukan duplikat dari versi lama
        if is_versioned_official:
            continue
        if str(ex.get("language") or "").lower() != cand_lang:
            continue
        ex_kws = {str(k).lower().strip() for k in (ex.get("keywords") or []) if k}
        kw_union = cand_kws | ex_kws
        kw_jaccard = (len(cand_kws & ex_kws) / len(kw_union)) if kw_union else 0.0
        for eq in ex.get("question_examples") or []:
            eq_low = str(eq).lower().strip()
            for cq in cand_qs:
                # Gunakan strict ratio >= 90% atau kemiripan tinggi + overlap keyword kuat agar 2 repo berbeda tidak salah dianggap duplikat
                if fuzz.ratio(cq, eq_low) >= 90 or (fuzz.token_set_ratio(cq, eq_low) >= 88 and kw_jaccard >= 0.65):
                    return True
    return False


def run_continuous_learning_cycle(
    kb_path: str | Path | None = None,
    templates_dir: str | Path | None = None,
    golden_set_path: str | Path | None = None,
    history_path: str | Path | None = None,
    harvester: OpenSourceKnowledgeHarvester | None = None,
    teacher_synthesizer: VerifiedTeacherSynthesizer | None = None,
    enable_teacher: bool = False,
    languages: list[str] | None = None,
    max_new_entries: int = 12,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Menjalankan satu siklus penuh harvest -> (optional teacher distill) -> verify -> regression gate -> atomic commit."""
    resolved_kb = Path(kb_path) if kb_path else (BACKEND_DIR / "knowledge_base.json")
    resolved_tpl = Path(templates_dir) if templates_dir else (BACKEND_DIR / "templates")
    resolved_gs = Path(golden_set_path) if golden_set_path else (BACKEND_DIR / "eval" / "golden_set.json")
    resolved_hist = Path(history_path) if history_path else (BACKEND_DIR / "eval" / "learning_history.json")

    kb = KnowledgeBase(resolved_kb)
    templates = TemplateEngine(resolved_tpl)
    code_verifier = CodeVerifier(timeout_seconds=10)
    calibrator = ConfidenceCalibrator()
    hv = harvester or OpenSourceKnowledgeHarvester()

    raw_candidates = hv.harvest_all(languages=languages, max_candidates=max_new_entries)
    existing = kb.get_all_entries()

    # Tahap 0.5 (Opsional Paket 2): Verified AI Teacher Synthesizer (GitHub Models / Gemini API)
    # Tetap bersifat kandidat mentah yang WAJIB lulus Dedupe + CodeVerifier + RegressionGate di bawah!
    teacher_enriched_count = 0
    teacher_synthesized_count = 0
    teacher_provider = ""
    if enable_teacher or teacher_synthesizer is not None:
        ts = teacher_synthesizer or VerifiedTeacherSynthesizer()
        if ts.is_configured():
            lang_filter_set = {normalize_language_name(l) for l in (languages or []) if l.strip()} or None
            existing_ids = {str(e.get("id") or "") for e in existing} | {str(c.get("id") or "") for c in raw_candidates}
            curriculum = list(((hv.config or {}).get("multi_source") or {}).get("teacher_curriculum_topics") or [])
            synth_items = ts.synthesize_curriculum_and_active_topics(
                curriculum_topics=curriculum,
                active_topics_path=hv.active_topics_path,
                existing_ids=existing_ids,
                rotation_seed=hv.rotation_seed,
                max_topics=4,
                languages=lang_filter_set,
            )
            teacher_synthesized_count = len(synth_items)
            # Hanya perkaya kandidat yang belum duplikat agar hemat token & kuota API
            fresh_cands = [c for c in raw_candidates if not _is_duplicate_of_existing(c, existing)]
            enriched_fresh, teacher_enriched_count = ts.enrich_harvested_candidates(fresh_cands, max_enrich=6)
            # Gabungkan: hasil sintesis kurikulum/active-learning + kandidat segar terperkaya
            raw_candidates = synth_items + enriched_fresh
            if ts.last_provider_used:
                teacher_provider = f"{ts.last_provider_used}:{ts.last_model_used}"

    # Tahap 1: Dedupe & CodeVerifier pada tiap kandidat
    pre_verified: list[dict[str, Any]] = []
    skipped_duplicates: list[str] = []
    rejected_code: list[dict[str, str]] = []

    for cand in raw_candidates:
        if len(pre_verified) >= max_new_entries:
            break
        if _is_duplicate_of_existing(cand, existing) or _is_duplicate_of_existing(cand, pre_verified):
            skipped_duplicates.append(str(cand.get("id") or "?"))
            continue

        snippet = str(cand.get("code_snippet") or "").strip()
        lang = str(cand.get("language") or "general").strip().lower()
        if snippet:
            cv = code_verifier.verify(snippet, lang)
            if cv.status == "failed":
                rejected_code.append({"id": str(cand.get("id") or "?"), "reason": f"[{cv.tool}] {cv.log[:160]}"})
                continue
        pre_verified.append(cand)

    if not pre_verified:
        return {
            "ok": True,
            "promoted_count": 0,
            "promoted_ids": [],
            "skipped_duplicates": len(skipped_duplicates),
            "rejected_code": rejected_code,
            "quarantined_regression": [],
            "message": "Tidak ada kandidat baru terverifikasi pada siklus ini (semua sudah terindeks atau ditolak verifikator).",
        }

    # Tahap 2: RegressionGate pada shadow KB + 100 kasus golden_set.json
    approved: list[dict[str, Any]] = []
    quarantined_regression: list[dict[str, Any]] = []
    final_gate_report: dict[str, Any] = {}

    with tempfile.TemporaryDirectory(prefix="ula_ci_db_") as tmp_dir:
        tmp_db = IndexDatabase(Path(tmp_dir) / "index.db")
        reg_gate = RegressionGate(
            kb=kb,
            db=tmp_db,
            templates=templates,
            calibrator=calibrator,
            code_verifier=code_verifier,
            golden_set_path=resolved_gs,
        )

        batch_rep = reg_gate.evaluate_candidate_batch(pre_verified)
        if batch_rep.get("passed"):
            approved = pre_verified
            final_gate_report = batch_rep
        else:
            # Uji satu per satu agar kandidat bermasalah dikarantina tanpa membuang kandidat bagus
            for cand in pre_verified:
                single_rep = reg_gate.evaluate_candidate_batch(approved + [cand])
                if single_rep.get("passed"):
                    approved.append(cand)
                    final_gate_report = single_rep
                else:
                    quarantined_regression.append(
                        {
                            "id": str(cand.get("id") or "?"),
                            "reasons": single_rep.get("reasons", []),
                        }
                    )

    # Tahap 3: Atomic commit ke shard per bahasa (`knowledge/<lang>.jsonl`) + manifest `knowledge_base.json`
    promoted_ids: list[str] = []
    replaced_ids: list[str] = []
    newly_registered_languages: list[str] = []
    shard_stats: dict[str, Any] = kb.get_shard_stats()
    if approved and not dry_run:
        newly_registered_languages = _auto_register_languages(kb, approved)
        upsert_res = kb.upsert_entries(approved)
        promoted_ids = [str(item["id"]) for item in approved]
        replaced_ids = list(upsert_res.get("replaced_ids") or [])
        shard_stats = upsert_res.get("shard_stats") or kb.get_shard_stats()

        # Simpan ringkasan audit di eval/learning_history.json (terlacak di git agar tren terlihat nyata)
        history_records: list[dict[str, Any]] = []
        if resolved_hist.exists():
            try:
                loaded = json.loads(resolved_hist.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    history_records = loaded
            except Exception:
                history_records = []
        history_records.append(
            {
                "run_at": datetime.now(timezone.utc).isoformat(),
                "promoted_count": len(promoted_ids),
                "promoted_ids": promoted_ids,
                "replaced_ids": replaced_ids,
                "newly_registered_languages": newly_registered_languages,
                "languages_covered": sorted({str(it.get("language") or "general") for it in approved}),
                "sources": [str(it.get("source") or "") for it in approved],
                "metrics_after": final_gate_report.get("candidate_metrics", {}),
                "total_kb_entries": int(upsert_res.get("total_entries", len(kb.get_all_entries()))),
                "total_languages": len(kb.data.get("languages") or {}),
                "shards_by_language": shard_stats.get("shards_by_language", {}),
                "teacher_provider": teacher_provider,
                "teacher_enriched_count": teacher_enriched_count,
                "teacher_synthesized_count": teacher_synthesized_count,
            }
        )
        resolved_hist.parent.mkdir(parents=True, exist_ok=True)
        resolved_hist.write_text(
            json.dumps(history_records[-150:], indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    elif approved and dry_run:
        promoted_ids = [str(it["id"]) for it in approved]

    return {
        "ok": True,
        "dry_run": dry_run,
        "harvested_total": len(raw_candidates),
        "promoted_count": len(promoted_ids),
        "promoted_ids": promoted_ids,
        "replaced_ids": replaced_ids,
        "newly_registered_languages": newly_registered_languages,
        "skipped_duplicates": len(skipped_duplicates),
        "rejected_code": rejected_code,
        "quarantined_regression": quarantined_regression,
        "regression_metrics": final_gate_report.get("candidate_metrics", {}),
        "shard_stats": shard_stats,
        "teacher_provider": teacher_provider,
        "teacher_enriched_count": teacher_enriched_count,
        "teacher_synthesized_count": teacher_synthesized_count,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Continuous Knowledge Learning Runner (GitHub Actions / CLI)")
    parser.add_argument("--max-entries", type=int, default=25, help="Maksimal entri baru per siklus (1-40)")
    parser.add_argument("--languages", type=str, default="", help="Filter bahasa dipisah koma (mis. dart,python,javascript)")
    parser.add_argument("--enable-teacher", action="store_true", help="Aktifkan Verified AI Teacher Synthesizer (GitHub Models / Gemini API)")
    parser.add_argument("--dry-run", action="store_true", help="Uji tanpa menulis ke knowledge_base.json")
    args = parser.parse_args()

    langs = [x.strip().lower() for x in args.languages.split(",") if x.strip()] or None
    result = run_continuous_learning_cycle(
        languages=langs,
        max_new_entries=max(1, min(args.max_entries, 40)),
        enable_teacher=bool(args.enable_teacher),
        dry_run=args.dry_run,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))

    # Tulis ringkasan rapi ke GitHub Actions Job Summary bila dijalankan di CI
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        try:
            m = result.get("regression_metrics") or {}
            lines = [
                "## Universal Local Assistant — Continuous Knowledge Learning Report",
                f"- **Harvested candidates**: `{result.get('harvested_total', 0)}`",
                f"- **Promoted (verified + passed RegressionGate)**: `{result.get('promoted_count', 0)}`",
                f"- **Skipped duplicates**: `{result.get('skipped_duplicates', 0)}`",
                f"- **Rejected by CodeVerifier**: `{len(result.get('rejected_code') or [])}`",
                f"- **Quarantined by RegressionGate**: `{len(result.get('quarantined_regression') or [])}`",
            ]
            if result.get("teacher_provider"):
                lines.append(
                    f"- **Verified AI Teacher**: `{result['teacher_provider']}` "
                    f"(enriched=`{result.get('teacher_enriched_count', 0)}`, "
                    f"synthesized=`{result.get('teacher_synthesized_count', 0)}`)"
                )
            if m:
                lines.append(
                    f"- **Golden Set Metrics**: `precision@1={m.get('precision_at_1')}`, "
                    f"`abstain_accuracy={m.get('abstain_accuracy')}`, "
                    f"`hallucination_rate={m.get('hallucination_rate')}`, "
                    f"`code_pass_rate={m.get('code_pass_rate')}`"
                )
            if result.get("newly_registered_languages"):
                lines.append(
                    f"- **Bahasa baru terdaftar otomatis**: `{', '.join(result['newly_registered_languages'])}`"
                )
            if result.get("promoted_ids"):
                lines.append("\n### Entri Baru Dipromosikan:")
                lines.extend(f"- `{eid}`" for eid in result["promoted_ids"])
            with open(summary_file, "a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
