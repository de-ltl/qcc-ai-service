"""Step-specific extraction: read the document once, fill a fixed JSON schema.

Every downstream endpoint (compliance, summary, target, tags) reads this JSON,
so the facts are read once and stay consistent across endpoints. The extractor
is told to describe what is on the slides, not to judge it.
"""
from __future__ import annotations

from .llm import LLMClient
from .parsing import ParsedDoc

S = {"type": "string"}
NS = {"type": ["string", "null"]}
NN = {"type": ["number", "null"]}
NI = {"type": ["integer", "null"]}
B = {"type": "boolean"}
NB = {"type": ["boolean", "null"]}


def obj(**props) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def arr(item: dict) -> dict:
    return {"type": "array", "items": item}


EVIDENCE = arr(S)  # slide refs / short quotes backing the fields

PARETO_LEVEL = obj(
    level=NI,
    title=NS,
    dimension=NS,          # e.g. "area", "line", "mesin", "jenis defect"
    unit=NS,               # e.g. "kali", "menit", "Rp", "%"
    categories=arr(obj(name=S, value=NN)),
    has_cumulative_line=NB,
    source={"type": "string", "enum": ["native_chart", "table", "image", "text", "unknown"]},
    slide=NI,
)

STEP_SCHEMAS: dict[str, dict] = {
    "1.1": obj(
        process_flow_present=B,
        process_name=NS,
        process_flow_description=NS,
        actual_vs_standard=obj(present=B, metric=NS, unit=NS, actual=NN, standard=NN, period=NS),
        data_period=obj(start=NS, end=NS, n_periods=NI, n_data_points=NI),
        problem_metric=NS,
        pareto_levels=arr(PARETO_LEVEL),
        selected_problem=obj(name=NS, pareto_level=NI, justification_if_not_largest=NS),
        importance_statement=NS,
        solution_mentions=arr(S),
        evidence=EVIDENCE,
    ),
    "1.2": obj(
        theme_text=NS,
        verb=NS,
        parameter=NS,
        direction={"type": ["string", "null"], "enum": ["increase", "decrease", "eliminate", None]},
        location=NS,
        solution_mentions=arr(S),
        evidence=EVIDENCE,
    ),
    "1.3": obj(
        impacts=arr(obj(
            party=S,
            party_type={"type": "string", "enum": ["internal", "external", "unknown"]},
            impact=S,
            quantitative=B,
            value=NN,
            unit=NS,
            supporting_data=NS,
            is_potential=B,
            labeled_as_potential=B,
            expectation=NS,
        )),
        evidence=EVIDENCE,
    ),
    "2.1": obj(
        specific=obj(text=NS, location=NS, metric=NS),
        measurable=obj(text=NS, baseline_value=NN, baseline_unit=NS, target_value=NN, target_unit=NS),
        achievable=obj(
            text=NS,
            basis_type={"type": "string", "enum": [
                "benchmark", "literature_or_manual", "standard", "historical_data",
                "kpi", "management_target", "statistical", "other", "none"]},
            solution_mentions=arr(S),
        ),
        relevant=obj(text=NS, linked_targets=arr(S)),
        time_bound=obj(text=NS, month=NI, year=NI),
        evidence=EVIDENCE,
    ),
    "2.2": obj(
        factors=arr(obj(
            factor={"type": "string", "enum": ["Q", "C", "D", "S", "M", "P", "E"]},
            parameter=S,
            unit=NS,
            before_value=NN,
            target_value=NN,
            description=NS,
            cost_breakdown=arr(obj(item=S, value=NN, unit=NS)),
        )),
        evidence=EVIDENCE,
    ),
}

EXTRACT_SYSTEM = (
    "You extract facts from one step of a QCC (Quality Control Circle) improvement report, "
    "written mostly in Indonesian. Describe ONLY what is present in the provided slides; "
    "never judge quality, never fill in missing values, never invent numbers. "
    "Use null when a field is not present. Copy numbers exactly as shown. "
    "For Pareto charts, list categories in the order they appear on the chart. "
    "Prefer NATIVE CHART and TABLE data over reading values from images. "
    "Put slide numbers and short quotes that support key fields in 'evidence'."
)

STEP_HINTS = {
    "1.1": "Step 1.1 Identifikasi & Stratifikasi Masalah. Capture every Pareto chart as one entry "
           "in pareto_levels, from most general (level 1) to most specific. 'solution_mentions' = any "
           "proposed fix or countermeasure mentioned on these slides.",
    "1.2": "Step 1.2 Penetapan Tema. 'verb' is the improvement verb (e.g. Menurunkan, Meningkatkan). "
           "'parameter' is the measured quantity; 'location' is the process/line/area named.",
    "1.3": "Step 1.3 Analisa Dampak. One entry per (party, impact). is_potential=true if the impact has "
           "not happened yet; labeled_as_potential=true only if the slide explicitly says so.",
    "2.1": "Step 2.1 Target SMART. Extract each of S, M, A, R, T as written.",
    "2.2": "Step 2.2 Tinjauan QCDSMPE. One entry per parameter, using the factor the author placed it under.",
}


def extract_step(llm: LLMClient, step: str, doc: ParsedDoc) -> dict:
    if step not in STEP_SCHEMAS:
        raise ValueError(f"No extraction schema for step {step}")
    user = f"{STEP_HINTS[step]}\n\nDOCUMENT CONTENT:\n{doc.as_prompt_text()}"
    return llm.json_call(
        system=EXTRACT_SYSTEM,
        user_text=user,
        schema=STEP_SCHEMAS[step],
        schema_name=f"qcc_step_{step.replace('.', '_')}",
        images=doc.images,
    )
