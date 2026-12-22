"""Step-specific extraction: read the document once, fill a fixed JSON schema.

Every downstream endpoint (compliance, summary, target, tags) reads this JSON,
so the facts are read once and stay consistent across endpoints. The extractor
is told to describe what is on the slides, not to judge it.

IMPORTANT: vLLM uses `response_format` only to constrain decoding; the model does
not see the schema. Field meanings therefore live in `description`s here and are
rendered into the prompt by `field_guide()` -- one source of truth for both.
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


def d(base: dict, text: str) -> dict:
    """Attach a field definition (shown to the model via field_guide)."""
    return {**base, "description": text}


def obj(**props) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def arr(item: dict, desc: str | None = None) -> dict:
    a = {"type": "array", "items": item}
    return d(a, desc) if desc else a


LOCATION_DESC = ("Physical place in the plant where the problem occurs: plant/area/line/process/machine "
                 "(e.g. 'mesin filler, proses filling Line 2'). NEVER a slide or page number. null if not stated.")
PARAMETER_DESC = ("Only the measured quantity that goes up or down, without the object or place "
                  "(e.g. 'downtime', 'cycle time', 'jumlah reject', 'biaya energi').")
PARAMETER_WITH_LOC_DESC = PARAMETER_DESC + " The machine/area/line goes in the location field, not here."

EVIDENCE = arr(S, "Slide numbers and short quotes (max 15 words each) that support the key fields.")

PARETO_LEVEL = obj(
    level=d(NI, "1 = most general Pareto, 2 = next drill-down, etc."),
    title=d(NS, "Chart title as written."),
    dimension=d(NS, "What the bars are grouped by, e.g. 'area', 'line', 'mesin', 'jenis defect', 'komponen'."),
    unit=d(NS, "Unit of the bar values, e.g. 'menit', 'kali', 'pcs', 'Rp', '%'."),
    categories=arr(obj(name=d(S, "Bar label as written."),
                       value=d(NN, "Bar value exactly as shown; null if it cannot be read.")),
                   "Bars in the order they appear on the chart, left to right."),
    has_cumulative_line=d(NB, "true if a cumulative-% line is drawn, false if clearly absent, null if unsure."),
    source=d({"type": "string", "enum": ["native_chart", "table", "image", "text", "unknown"]},
             "Where the values were read from. Prefer NATIVE CHART or TABLE data over images."),
    slide=d(NI, "Slide/page number of this chart."),
)

STEP_SCHEMAS: dict[str, dict] = {
    "1.1": obj(
        process_flow_present=d(B, "true only if a flow diagram or step-by-step description of the reviewed process is shown."),
        process_name=d(NS, "Name of the process under review, e.g. 'proses filling Line 2'."),
        process_flow_description=d(NS, "The process steps in order, as shown (e.g. 'Mixing -> Filling -> Capping')."),
        actual_vs_standard=obj(
            present=d(B, "true only if actual performance is explicitly compared with a standard/target."),
            metric=d(NS, PARAMETER_DESC),
            unit=d(NS, "Unit of actual and standard."),
            actual=d(NN, "Actual (current) value as shown."),
            standard=d(NN, "Standard/target value as shown."),
            period=d(NS, "Period the actual value covers, e.g. 'Jan-Jun 2026'."),
        ),
        data_period=obj(
            start=d(NS, "Start of the historical data, e.g. '2026-01'."),
            end=d(NS, "End of the historical data."),
            n_periods=d(NI, "Number of periods (e.g. months) in the data, if countable from the slides."),
            n_data_points=d(NI, "Number of records/occurrences in the data, if stated."),
        ),
        problem_metric=d(NS, PARAMETER_DESC),
        pareto_levels=arr(PARETO_LEVEL, "Every Pareto chart in this step, one entry each. Empty if none."),
        selected_problem=obj(
            name=d(NS, "The category the team chose to work on, as written."),
            pareto_level=d(NI, "Which Pareto level the chosen category is on."),
            justification_if_not_largest=d(NS, "The reason given for choosing it if it is not the largest bar; null if none given."),
        ),
        importance_statement=d(NS, "Text explaining why this problem matters or is urgent; null if none."),
        solution_mentions=arr(S, "Any proposed fix, countermeasure or improvement action mentioned. Empty if none."),
        evidence=EVIDENCE,
    ),
    "1.2": obj(
        theme_text=d(NS, "The theme sentence exactly as written."),
        verb=d(NS, "The first word of the theme if it is an improvement verb (Menurunkan, Meningkatkan, ...); otherwise the first word."),
        parameter=d(NS, PARAMETER_WITH_LOC_DESC),
        direction=d({"type": ["string", "null"], "enum": ["increase", "decrease", "eliminate", None]},
                    "Direction the theme wants the parameter to move."),
        location=d(NS, LOCATION_DESC),
        solution_mentions=arr(S, "Any fix/countermeasure named in the theme or this step. Empty if none."),
        evidence=EVIDENCE,
    ),
    "1.3": obj(
        impacts=arr(obj(
            party=d(S, "Department or external party affected, e.g. 'Warehouse', 'Customer', 'Maintenance'."),
            party_type=d({"type": "string", "enum": ["internal", "external", "unknown"]},
                         "internal = a department of the company; external = vendor, customer, government, community."),
            impact=d(S, "The impact as written."),
            quantitative=d(B, "true if the impact is stated with a number."),
            value=d(NN, "The number, if quantitative."),
            unit=d(NS, "Unit of the number."),
            supporting_data=d(NS, "Data or evidence cited for this impact; null if none."),
            is_potential=d(B, "true if the impact has not happened yet (a risk)."),
            labeled_as_potential=d(B, "true only if the slide explicitly marks it as potential/risiko/potensi."),
            expectation=d(NS, "What this party expects/hopes for regarding this impact; null if not written."),
        ), "One entry per (party, impact) pair that is explicitly shown. Empty if none. Do not infer impacts."),
        evidence=EVIDENCE,
    ),
    "2.1": obj(
        specific=obj(
            text=d(NS, "The 'S' text as written."),
            location=d(NS, LOCATION_DESC),
            metric=d(NS, PARAMETER_WITH_LOC_DESC),
        ),
        measurable=obj(
            text=d(NS, "The 'M' text as written."),
            baseline_value=d(NN, "Starting (current) value."),
            baseline_unit=d(NS, "Unit of the starting value."),
            target_value=d(NN, "Target value."),
            target_unit=d(NS, "Unit of the target value."),
        ),
        achievable=obj(
            text=d(NS, "The 'A' text as written."),
            basis_type=d({"type": "string", "enum": [
                "benchmark", "literature_or_manual", "standard", "historical_data",
                "kpi", "management_target", "statistical", "other", "none"]},
                "Kind of reason given for why the target is reachable; 'none' if no reason is given."),
            solution_mentions=arr(S, "Any fix/countermeasure written in the 'A' part. Empty if none."),
        ),
        relevant=obj(
            text=d(NS, "The 'R' text as written."),
            linked_targets=arr(S, "Company KPIs/goals the target is linked to, as written. Empty if none."),
        ),
        time_bound=obj(
            text=d(NS, "The 'T' text as written."),
            month=d(NI, "Deadline month 1-12, only if a specific month is written."),
            year=d(NI, "Deadline year, only if written."),
        ),
        evidence=EVIDENCE,
    ),
    "2.2": obj(
        factors=arr(obj(
            factor=d({"type": "string", "enum": ["Q", "C", "D", "S", "M", "P", "E"]},
                     "The factor the AUTHOR placed this row under. Copy it; do not reclassify."),
            parameter=d(S, PARAMETER_DESC),
            unit=d(NS, "Unit of the values."),
            before_value=d(NN, "Value before improvement, as shown."),
            target_value=d(NN, "Target/after value, as shown."),
            description=d(NS, "Any explanation written for this row."),
            cost_breakdown=arr(obj(item=S, value=NN, unit=NS),
                               "ONLY for factor C: cost components listed (material, labor, ...). Empty for every other factor."),
        ), "One entry per row of the QCDSMPE table/list shown. Empty if no QCDSMPE review is shown. Do not infer rows."),
        evidence=EVIDENCE,
    ),
}


def field_guide(schema: dict, prefix: str = "") -> list[str]:
    """Flatten field descriptions into 'path: definition' lines for the prompt."""
    lines: list[str] = []
    if schema.get("type") == "object":
        for name, sub in schema["properties"].items():
            path = f"{prefix}.{name}" if prefix else name
            if "description" in sub:
                lines.append(f"- {path}: {sub['description']}")
            lines += field_guide(sub, path)
    elif schema.get("type") == "array":
        lines += field_guide(schema["items"], prefix + "[]")
    return lines


EXTRACT_SYSTEM = (
    "You extract facts from one step of a QCC (Quality Control Circle) improvement report, "
    "written mostly in Indonesian. Describe ONLY what is explicitly present in the provided slides; "
    "never judge quality, never infer or fill in missing content, never invent numbers. "
    "Use null for missing values and [] for missing lists -- an empty result is correct when the content "
    "is not there. Copy numbers exactly as shown. Follow the FIELD DEFINITIONS exactly."
)

STEP_HINTS = {
    "1.1": "Step 1.1 Identifikasi & Stratifikasi Masalah.",
    "1.2": "Step 1.2 Penetapan Tema.",
    "1.3": "Step 1.3 Analisa Dampak terhadap Pihak Terkait.",
    "2.1": "Step 2.1 Penetapan Target SMART.",
    "2.2": "Step 2.2 Tinjauan Faktor QCDSMPE.",
}


def build_prompt(step: str, doc: ParsedDoc) -> str:
    guide = "\n".join(field_guide(STEP_SCHEMAS[step]))
    return f"{STEP_HINTS[step]}\n\nFIELD DEFINITIONS:\n{guide}\n\nDOCUMENT CONTENT:\n{doc.as_prompt_text()}"


def extract_step(llm: LLMClient, step: str, doc: ParsedDoc) -> dict:
    if step not in STEP_SCHEMAS:
        raise ValueError(f"No extraction schema for step {step}")
    return llm.json_call(
        system=EXTRACT_SYSTEM,
        user_text=build_prompt(step, doc),
        schema=STEP_SCHEMAS[step],
        schema_name=f"qcc_step_{step.replace('.', '_')}",
        images=doc.images,
    )
