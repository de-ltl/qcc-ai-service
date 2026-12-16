"""Compliance evaluation: run every criterion of a step, then aggregate.

Status rule (proposal, CI team to confirm):
  any major FAIL            -> NEED REVISION
  else                      -> COMPLIED
  any major UNSURE          -> needs_human_review = True (status kept, flagged)
"""
from __future__ import annotations

import json
import os
from functools import lru_cache

import yaml

from .checks import FAIL, NA, PASS, REGISTRY, UNSURE, CheckResult
from .config import settings
from .llm import LLMClient

COMPLIED, NEED_REVISION = "COMPLIED", "NEED REVISION"

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": [PASS, FAIL, UNSURE, NA]},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": "string"},
        "gap_description": {"type": ["string", "null"]},
    },
    "required": ["verdict", "evidence", "reason", "gap_description"],
    "additionalProperties": False,
}

JUDGE_SYSTEM = (
    "Anda adalah reviewer Continuous Improvement yang menilai SATU kriteria pada satu langkah laporan QCC. "
    "Nilai hanya kriteria yang diberikan, berdasarkan fakta dan isi dokumen yang diberikan. "
    "verdict: PASS jika memenuhi 'pass_when'; FAIL jika memenuhi 'fail_when'; "
    "UNSURE jika informasi tidak cukup untuk memutuskan; NA jika kriteria tidak berlaku. "
    "evidence: kutipan singkat atau nomor slide. reason: 1-2 kalimat dalam Bahasa Indonesia. "
    "gap_description: jika FAIL, jelaskan APA yang kurang atau tidak sesuai. "
    "JANGAN memberikan solusi perbaikan proses atau contoh isi jawaban; cukup jelaskan kekurangannya."
)

BASELINE_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": [COMPLIED, NEED_REVISION]},
        "comments": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["status", "comments"],
    "additionalProperties": False,
}


@lru_cache
def load_rubric(method: str) -> dict:
    path = os.path.join(settings.rubric_dir, f"{method.lower()}.yaml")
    if not os.path.exists(path):
        raise FileNotFoundError(f"No rubric for method {method}")
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def step_rubric(method: str, step: str) -> dict:
    rub = load_rubric(method)
    if step not in rub["steps"]:
        raise KeyError(f"Rubric for {method} has no step {step}")
    return rub["steps"][step]


def _format_examples(examples: list[dict] | None) -> str:
    if not examples:
        return ""
    lines = ["CONTOH TERKALIBRASI:"]
    for ex in examples:
        lines.append(f"- [{ex['verdict']}] {ex['content']}" + (f" -- {ex['why']}" if ex.get("why") else ""))
    return "\n".join(lines)


def _judge(llm: LLMClient, crit: dict, facts: dict, prior: dict, doc_text: str, images: list[str]) -> CheckResult:
    prior_used = {s: prior.get(s) for s in crit.get("uses", [])}
    user = "\n\n".join(filter(None, [
        f"KRITERIA {crit['id']}: {crit['title']}",
        f"PERTANYAAN: {crit['question']}",
        f"PASS_WHEN: {crit.get('pass_when', '-')}",
        f"FAIL_WHEN: {crit.get('fail_when', '-')}",
        _format_examples(crit.get("examples")),
        "FAKTA LANGKAH INI (hasil ekstraksi):\n" + json.dumps(facts, ensure_ascii=False, indent=1),
        ("FAKTA LANGKAH SEBELUMNYA:\n" + json.dumps(prior_used, ensure_ascii=False, indent=1)) if prior_used else "",
        "ISI DOKUMEN:\n" + doc_text[:20000],
    ]))
    out = llm.json_call(
        system=JUDGE_SYSTEM, user_text=user, schema=JUDGE_SCHEMA,
        schema_name="criterion_verdict",
        images=images if crit.get("use_images") else None,
        extra_body=settings.judge_extra_body,
    )
    reason = out["reason"] + (f" Kekurangan: {out['gap_description']}" if out["verdict"] == FAIL and out.get("gap_description") else "")
    return CheckResult(out["verdict"], reason, out.get("evidence"))


def evaluate_step(llm: LLMClient, method: str, step: str, facts: dict, prior: dict,
                  doc_text: str = "", images: list[str] | None = None) -> dict:
    rub = step_rubric(method, step)
    results = []
    for crit in rub["criteria"]:
        missing_prior = [s for s in crit.get("uses", []) if s not in prior]
        try:
            if crit["type"] == "code":
                r = REGISTRY[crit["check"]](facts, prior, crit.get("params") or {})
            elif missing_prior:
                r = CheckResult(UNSURE, f"Data langkah {', '.join(missing_prior)} belum tersedia untuk pengecekan silang.")
            else:
                r = _judge(llm, crit, facts, prior, doc_text, images or [])
        except Exception as exc:  # one broken criterion must not kill the whole evaluation
            r = CheckResult(UNSURE, f"Error saat mengevaluasi kriteria: {exc!r}")
        results.append({
            "criterion_id": crit["id"],
            "title": crit["title"],
            "type": crit["type"],
            "severity": crit["severity"],
            "verdict": r.verdict,
            "reason": r.reason,
            "evidence": r.evidence or [],
            "needs_ci_definition": bool(crit.get("needs_ci_definition")),
        })

    major_fail = [r for r in results if r["severity"] == "major" and r["verdict"] == FAIL]
    major_unsure = [r for r in results if r["severity"] == "major" and r["verdict"] == UNSURE]
    return {
        "method": method,
        "step": step,
        "step_name": rub["name"],
        "rubric_version": load_rubric(method)["version"],
        "status": NEED_REVISION if major_fail else COMPLIED,
        "needs_human_review": bool(major_unsure),
        "revision_points": [f"[{r['criterion_id']}] {r['reason']}" for r in major_fail],
        "notes": [f"[{r['criterion_id']}] {r['reason']}" for r in results
                  if r["severity"] == "minor" and r["verdict"] == FAIL],
        "criteria": results,
    }


def evaluate_step_baseline(llm: LLMClient, method: str, step: str, guideline_text: str, doc_text: str,
                           images: list[str] | None = None) -> dict:
    """Single-prompt baseline: full guideline + document -> status. Benchmark to beat."""
    out = llm.json_call(
        system="Anda adalah reviewer Continuous Improvement untuk laporan QCC.",
        user_text=f"PEDOMAN LANGKAH {step}:\n{guideline_text}\n\nISI DOKUMEN:\n{doc_text[:20000]}\n\n"
                  "Nilai apakah langkah ini COMPLIED atau NEED REVISION, beri komentar kekurangan tanpa solusi.",
        schema=BASELINE_SCHEMA, schema_name="baseline_verdict", images=images,
    )
    return {"method": method, "step": step, "mode": "baseline", **out}
