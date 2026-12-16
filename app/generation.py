"""Summary per step, target, and tags. All work from stored extractions."""
from __future__ import annotations

import json

from .llm import LLMClient

SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "key_points": {"type": "array", "items": {"type": "string"}},
        "key_numbers": {"type": "array", "items": {
            "type": "object",
            "properties": {"label": {"type": "string"}, "value": {"type": ["number", "null"]}, "unit": {"type": ["string", "null"]}},
            "required": ["label", "value", "unit"], "additionalProperties": False}},
    },
    "required": ["summary", "key_points", "key_numbers"],
    "additionalProperties": False,
}

SUMMARY_SYSTEM = (
    "Anda merangkum satu langkah laporan QCC dalam Bahasa Indonesia untuk ditampilkan di web. "
    "Gunakan HANYA fakta yang diberikan; jangan menambah angka atau klaim. "
    "summary: 2-4 kalimat. key_points: maksimal 5 butir. key_numbers: angka penting beserta satuannya."
)


def summarize_step(llm: LLMClient, method: str, step: str, step_name: str, facts: dict) -> dict:
    out = llm.json_call(
        system=SUMMARY_SYSTEM,
        user_text=f"Metode: {method}\nLangkah {step}: {step_name}\n\nFAKTA:\n{json.dumps(facts, ensure_ascii=False, indent=1)}",
        schema=SUMMARY_SCHEMA, schema_name="step_summary",
    )
    return {"method": method, "step": step, "step_name": step_name, **out}


def target_from_facts(facts_2_1: dict) -> dict:
    """Target is a retrieval, not a generation: read it from the 2.1 extraction."""
    s = facts_2_1.get("specific") or {}
    m = facts_2_1.get("measurable") or {}
    t = facts_2_1.get("time_bound") or {}
    a = facts_2_1.get("achievable") or {}
    deadline = f"{t['year']:04d}-{t['month']:02d}" if t.get("year") and t.get("month") else None
    return {
        "metric": s.get("metric"),
        "location": s.get("location"),
        "baseline_value": m.get("baseline_value"),
        "target_value": m.get("target_value"),
        "unit": m.get("target_unit") or m.get("baseline_unit"),
        "deadline": deadline,
        "basis_type": a.get("basis_type"),
        "statement": m.get("text"),
    }


TAG_SYSTEM = (
    "Anda memberi tag pada proyek improvement berdasarkan ringkasan langkah-langkahnya. "
    "Pilih HANYA dari daftar yang diberikan. function: tepat satu fungsi pemilik proses, atau null jika tidak jelas. "
    "topics: 1 sampai {max_topics} topik masalah/solusi yang paling relevan, urut dari paling relevan. "
    "rationale: 1 kalimat."
)


def tag_project(llm: LLMClient, functions: list[str], topics: list[str], step_facts: dict[str, dict],
                max_topics: int = 4) -> dict:
    if not functions or not topics:
        raise ValueError("Master data Function dan Problem/Solution Topic harus diisi terlebih dahulu.")
    schema = {
        "type": "object",
        "properties": {
            "function": {"type": ["string", "null"], "enum": functions + [None]},
            "topics": {"type": "array", "items": {"type": "string", "enum": topics},
                       "minItems": 1, "maxItems": max_topics, "uniqueItems": True},
            "rationale": {"type": "string"},
        },
        "required": ["function", "topics", "rationale"],
        "additionalProperties": False,
    }
    out = llm.json_call(
        system=TAG_SYSTEM.format(max_topics=max_topics),
        user_text="FAKTA PER LANGKAH:\n" + json.dumps(step_facts, ensure_ascii=False, indent=1),
        schema=schema, schema_name="project_tags",
    )
    # Defensive: enforce limits even if the server ignores parts of the schema.
    out["topics"] = [t for t in dict.fromkeys(out.get("topics", [])) if t in topics][:max_topics]
    if out.get("function") not in functions:
        out["function"] = None
    out["tags"] = ([out["function"]] if out["function"] else []) + out["topics"]  # <= 5 total
    return out
