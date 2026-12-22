"""Deterministic checks. Each takes the step's extracted facts, the facts of earlier
steps (for cross-step rules) and the criterion params, and returns a CheckResult.

Rule of thumb: anything involving sorting, arithmetic, presence of a number/unit
or a date lives here, not in the LLM.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

PASS, FAIL, NA, UNSURE = "PASS", "FAIL", "NA", "UNSURE"


@dataclass
class CheckResult:
    verdict: str
    reason: str
    evidence: list[str] | None = None


CheckFn = Callable[[dict, dict, dict], CheckResult]
REGISTRY: dict[str, CheckFn] = {}


def check(fn: CheckFn) -> CheckFn:
    REGISTRY[fn.__name__] = fn
    return fn


def _norm(s: str | None) -> str:
    return (s or "").strip().lower()


_SLIDE_REF = re.compile(r"^(slide|halaman|hal\.?|page|p\.)\s*\d+", re.I)


def _real_location(s: str | None) -> str:
    """Guard against the extractor returning a slide reference as a plant location."""
    s = (s or "").strip()
    return "" if not s or _SLIDE_REF.match(s) else s


# ---------- 1.1 ----------

@check
def actual_vs_standard_present(f, prior, p):
    avs = f.get("actual_vs_standard") or {}
    if not avs.get("present"):
        return CheckResult(FAIL, "Tidak ditemukan perbandingan kondisi aktual dengan standar/target.")
    if avs.get("actual") is None or avs.get("standard") is None:
        return CheckResult(FAIL, "Perbandingan aktual vs standar ada, tetapi angka aktual atau standar tidak disebutkan.")
    return CheckResult(PASS, f"Aktual {avs['actual']} vs standar {avs['standard']} {avs.get('unit') or ''}".strip())


@check
def data_sufficient(f, prior, p):
    dp = f.get("data_period") or {}
    min_periods, min_points = p.get("min_periods"), p.get("min_data_points")
    if min_periods is None and min_points is None:
        return CheckResult(UNSURE, "Ambang jumlah data belum ditetapkan tim CI (min_periods / min_data_points).")
    n_per, n_pts = dp.get("n_periods"), dp.get("n_data_points")
    if min_periods is not None:
        if n_per is None:
            return CheckResult(UNSURE, "Jumlah periode data tidak dapat dibaca dari dokumen.")
        if n_per < min_periods:
            return CheckResult(FAIL, f"Data hanya {n_per} periode; minimal {min_periods}.")
    if min_points is not None:
        if n_pts is None:
            return CheckResult(UNSURE, "Jumlah titik data tidak dapat dibaca dari dokumen.")
        if n_pts < min_points:
            return CheckResult(FAIL, f"Data hanya {n_pts} titik; minimal {min_points}.")
    return CheckResult(PASS, f"Periode={n_per}, titik data={n_pts}.")


def _is_other(name: str, other_labels: list[str]) -> bool:
    n = _norm(name)
    return any(n == o or n.startswith(o + " ") or n.startswith(o + "-") for o in other_labels)


@check
def pareto_correct(f, prior, p):
    levels = f.get("pareto_levels") or []
    if not levels:
        return CheckResult(FAIL, "Tidak ditemukan diagram Pareto.")
    others = [_norm(o) for o in p.get("other_labels", [])]
    problems, unsure = [], []
    for lv in levels:
        tag = f"Pareto level {lv.get('level')}" + (f" ({lv['title']})" if lv.get("title") else "")
        cats = lv.get("categories") or []
        if len(cats) < 2:
            problems.append(f"{tag}: kurang dari 2 kategori.")
            continue
        if any(c.get("value") is None for c in cats):
            unsure.append(f"{tag}: nilai kategori tidak terbaca (sumber: {lv.get('source')}).")
            continue
        main = [c for c in cats if not _is_other(c["name"], others)]
        other_pos = [i for i, c in enumerate(cats) if _is_other(c["name"], others)]
        vals = [c["value"] for c in main]
        if any(a < b for a, b in zip(vals, vals[1:])):
            problems.append(f"{tag}: kategori tidak diurutkan dari terbesar ke terkecil.")
        if other_pos and other_pos[-1] != len(cats) - 1:
            problems.append(f"{tag}: kategori 'Lainnya' tidak diletakkan paling akhir.")
        if any(v < 0 for v in vals):
            problems.append(f"{tag}: ada nilai negatif.")
        if p.get("require_cumulative_line", True):
            if lv.get("has_cumulative_line") is False:
                problems.append(f"{tag}: tidak ada garis persentase kumulatif.")
            elif lv.get("has_cumulative_line") is None:
                unsure.append(f"{tag}: keberadaan garis kumulatif tidak dapat dipastikan.")
        if not lv.get("unit"):
            unsure.append(f"{tag}: satuan tidak disebutkan.")
    if problems:
        return CheckResult(FAIL, " ".join(problems))
    if unsure:
        return CheckResult(UNSURE, " ".join(unsure))
    return CheckResult(PASS, f"{len(levels)} diagram Pareto terurut dengan benar.")


@check
def selected_problem_largest_or_justified(f, prior, p):
    sel = f.get("selected_problem") or {}
    levels = f.get("pareto_levels") or []
    name = _norm(sel.get("name"))
    if not name:
        return CheckResult(FAIL, "Masalah terpilih tidak dinyatakan secara eksplisit.")
    if not levels:
        return CheckResult(UNSURE, "Tidak ada Pareto untuk membandingkan masalah terpilih.")
    lv_no = sel.get("pareto_level")
    lv = next((x for x in levels if x.get("level") == lv_no), levels[-1])
    cats = [c for c in (lv.get("categories") or []) if c.get("value") is not None]
    if not cats:
        return CheckResult(UNSURE, "Nilai Pareto tidak terbaca.")
    top = max(cats, key=lambda c: c["value"])
    if _norm(top["name"]) == name or name in _norm(top["name"]) or _norm(top["name"]) in name:
        return CheckResult(PASS, f"Masalah terpilih '{sel['name']}' adalah kategori terbesar.")
    if (sel.get("justification_if_not_largest") or "").strip():
        # Quality of the justification needs judgement -> flag for human/LLM review.
        return CheckResult(UNSURE, f"Masalah terpilih bukan yang terbesar ('{top['name']}'); ada alasan yang perlu dinilai: "
                                   f"{sel['justification_if_not_largest']}")
    return CheckResult(FAIL, f"Masalah terpilih '{sel['name']}' bukan kategori terbesar ('{top['name']}') dan tidak ada alasan pemilihan.")


@check
def no_solution_mentioned(f, prior, p):
    sols = [s for s in (f.get("solution_mentions") or []) if s.strip()]
    if sols:
        return CheckResult(FAIL, "Solusi sudah disebutkan, padahal solusi baru dibahas di langkah 4.", sols)
    return CheckResult(PASS, "Tidak ada solusi yang disebutkan.")


# ---------- 1.2 ----------

@check
def theme_verb_problem(f, prior, p):
    theme = _norm(f.get("theme_text"))
    if not theme:
        return CheckResult(FAIL, "Tema tidak ditemukan.")
    verbs = [_norm(v) for v in p.get("verbs", [])]
    first = theme.split()[0] if theme.split() else ""
    if first not in verbs:
        return CheckResult(FAIL, f"Tema tidak diawali kata kerja perbaikan (ditemukan: '{first}').")
    if not f.get("parameter"):
        return CheckResult(FAIL, "Tema tidak memuat parameter masalah yang ingin diturunkan/ditingkatkan.")
    return CheckResult(PASS, f"Kata kerja '{first}', parameter '{f['parameter']}'.")


@check
def theme_has_location(f, prior, p):
    if _real_location(f.get("location")):
        return CheckResult(PASS, f"Lokasi: {f['location']}.")
    return CheckResult(FAIL, "Tema tidak menyebutkan lokasi/proses spesifik terjadinya masalah.")


# ---------- 1.3 ----------

@check
def impacts_cover_internal_external(f, prior, p):
    impacts = f.get("impacts") or []
    if not impacts:
        return CheckResult(FAIL, "Tidak ada dampak yang dijabarkan.")
    types = {i.get("party_type") for i in impacts}
    missing = [t for t in ("internal", "external") if t not in types]
    if missing:
        return CheckResult(FAIL, f"Belum meninjau pihak {' dan '.join(missing)}.")
    return CheckResult(PASS, "Pihak internal dan eksternal ditinjau.")


@check
def every_impact_has_expectation(f, prior, p):
    impacts = f.get("impacts") or []
    if not impacts:
        return CheckResult(NA, "Tidak ada dampak.")
    missing = [i["party"] for i in impacts if not (i.get("expectation") or "").strip()]
    if missing:
        return CheckResult(FAIL, f"Harapan belum dituliskan untuk: {', '.join(missing)}.")
    return CheckResult(PASS, "Setiap dampak memiliki harapan.")


@check
def potential_impacts_labeled(f, prior, p):
    impacts = f.get("impacts") or []
    bad = [f"{i['party']}: {i['impact']}" for i in impacts if i.get("is_potential") and not i.get("labeled_as_potential")]
    if bad:
        return CheckResult(FAIL, "Dampak yang masih berupa potensi tidak ditandai sebagai potensi.", bad)
    return CheckResult(PASS if impacts else NA, "Dampak potensial ditandai dengan benar." if impacts else "Tidak ada dampak.")


# ---------- 2.1 ----------

@check
def smart_specific(f, prior, p):
    s = f.get("specific") or {}
    missing = [k for k in ("metric",) if not (s.get(k) or "").strip()]
    if not _real_location(s.get("location")):
        missing.append("location")
    if missing:
        return CheckResult(FAIL, f"Bagian Specific belum menyebutkan: {', '.join(missing)}.")
    return CheckResult(PASS, f"{s['metric']} di {s['location']}.")


@check
def smart_measurable(f, prior, p):
    m = f.get("measurable") or {}
    missing = []
    if m.get("baseline_value") is None:
        missing.append("angka kondisi awal")
    if m.get("target_value") is None:
        missing.append("angka target")
    if not (m.get("target_unit") or m.get("baseline_unit")):
        missing.append("satuan")
    if missing:
        return CheckResult(FAIL, f"Bagian Measurable belum menyebutkan: {', '.join(missing)}.")
    return CheckResult(PASS, f"{m['baseline_value']} -> {m['target_value']} {m.get('target_unit') or m.get('baseline_unit')}.")


@check
def baseline_matches_step_1_1(f, prior, p):
    s11 = prior.get("1.1")
    if not s11:
        return CheckResult(UNSURE, "Data langkah 1.1 belum tersedia untuk dibandingkan.")
    actual = (s11.get("actual_vs_standard") or {}).get("actual")
    base = (f.get("measurable") or {}).get("baseline_value")
    if actual is None or base is None:
        return CheckResult(UNSURE, "Angka aktual (1.1) atau angka awal (2.1) tidak tersedia.")
    tol = p.get("rel_tolerance", 0.02)
    if actual == 0:
        ok = base == 0
    else:
        ok = abs(base - actual) / abs(actual) <= tol
    if ok:
        return CheckResult(PASS, f"Angka awal {base} sesuai kondisi aktual 1.1 ({actual}).")
    return CheckResult(FAIL, f"Angka awal target ({base}) berbeda dengan kondisi aktual di langkah 1.1 ({actual}).")


@check
def target_direction_matches_theme(f, prior, p):
    s12 = prior.get("1.2")
    m = f.get("measurable") or {}
    if not s12 or not s12.get("direction"):
        return CheckResult(UNSURE, "Arah tema (1.2) belum tersedia.")
    b, t = m.get("baseline_value"), m.get("target_value")
    if b is None or t is None:
        return CheckResult(NA, "Angka awal/target tidak tersedia.")
    d = s12["direction"]
    ok = (d == "increase" and t > b) or (d in ("decrease", "eliminate") and t < b)
    if ok:
        return CheckResult(PASS, f"Arah target ({b} -> {t}) sesuai tema ({d}).")
    return CheckResult(FAIL, f"Arah target ({b} -> {t}) tidak sesuai dengan tema yang bertujuan {d}.")


@check
def smart_time_bound(f, prior, p):
    t = f.get("time_bound") or {}
    if t.get("month") and t.get("year"):
        if not (1 <= t["month"] <= 12):
            return CheckResult(FAIL, f"Bulan tidak valid: {t['month']}.")
        return CheckResult(PASS, f"Tenggat {t['month']:02d}/{t['year']}.")
    return CheckResult(FAIL, "Bagian Time-bound belum menyebutkan bulan dan tahun spesifik.")


# ---------- 2.2 ----------

@check
def qcdsmpe_quantitative(f, prior, p):
    factors = f.get("factors") or []
    if not factors:
        return CheckResult(FAIL, "Tinjauan QCDSMPE belum diisi.")
    need = set(p.get("quantitative_factors", []))
    bad = [f"{x['factor']}: {x['parameter']}" for x in factors
           if x["factor"] in need and (x.get("before_value") is None or x.get("target_value") is None)]
    if bad:
        return CheckResult(FAIL, "Parameter berikut belum memiliki angka sebelum dan target.", bad)
    return CheckResult(PASS, "Semua parameter kuantitatif memiliki angka sebelum dan target.")


@check
def cost_detailed(f, prior, p):
    costs = [x for x in (f.get("factors") or []) if x["factor"] == "C"]
    if not costs:
        return CheckResult(NA, "Faktor Cost tidak diisi.")
    if any(len(x.get("cost_breakdown") or []) >= 2 for x in costs):
        return CheckResult(PASS, "Faktor Cost dijabarkan per komponen biaya.")
    return CheckResult(FAIL, "Faktor Cost belum dijabarkan per komponen biaya (mis. material, tenaga kerja, downtime).")
