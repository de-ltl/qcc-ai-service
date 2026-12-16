"""Fake LLM for tests: returns canned JSON by schema name. Lets the whole API be
tested without a GPU; swap in the real client to run against Qwen."""

GOOD_1_1 = {
    "process_flow_present": True,
    "process_name": "Filling Line 2",
    "process_flow_description": "Mixing -> Filling -> Capping -> Labeling",
    "actual_vs_standard": {"present": True, "metric": "downtime", "unit": "menit/bulan",
                           "actual": 1260, "standard": 600, "period": "Jan-Jun 2026"},
    "data_period": {"start": "2026-01", "end": "2026-06", "n_periods": 6, "n_data_points": 182},
    "problem_metric": "downtime",
    "pareto_levels": [
        {"level": 1, "title": "Downtime per line", "dimension": "line", "unit": "menit",
         "categories": [{"name": "Line 2", "value": 1260}, {"name": "Line 1", "value": 540},
                        {"name": "Line 3", "value": 300}, {"name": "Lainnya", "value": 80}],
         "has_cumulative_line": True, "source": "native_chart", "slide": 3},
        {"level": 2, "title": "Downtime Line 2 per mesin", "dimension": "mesin", "unit": "menit",
         "categories": [{"name": "Filler", "value": 760}, {"name": "Capper", "value": 300},
                        {"name": "Labeler", "value": 200}],
         "has_cumulative_line": True, "source": "native_chart", "slide": 4},
    ],
    "selected_problem": {"name": "Filler", "pareto_level": 2, "justification_if_not_largest": None},
    "importance_statement": "Downtime filler menyebabkan target OEE 85% tidak tercapai.",
    "solution_mentions": [],
    "evidence": ["slide 3", "slide 4"],
}

BAD_1_1 = {
    **GOOD_1_1,
    "actual_vs_standard": {"present": False, "metric": None, "unit": None, "actual": None, "standard": None, "period": None},
    "pareto_levels": [
        {"level": 1, "title": "Downtime filler per komponen", "dimension": "komponen", "unit": "menit",
         "categories": [{"name": "Lainnya", "value": 50}, {"name": "Nozzle", "value": 300},
                        {"name": "Seal", "value": 400}],
         "has_cumulative_line": False, "source": "image", "slide": 3},
    ],
    "selected_problem": {"name": "Nozzle", "pareto_level": 1, "justification_if_not_largest": None},
    "solution_mentions": ["Mengganti nozzle dengan tipe baru"],
}

FACTS_1_2 = {"theme_text": "Menurunkan downtime mesin filler pada proses filling Line 2",
             "verb": "Menurunkan", "parameter": "downtime", "direction": "decrease",
             "location": "mesin filler, proses filling Line 2", "solution_mentions": [], "evidence": []}

FACTS_2_1 = {
    "specific": {"text": "Downtime filler Line 2", "location": "Filler Line 2", "metric": "downtime"},
    "measurable": {"text": "Dari 1260 menit/bulan menjadi 600 menit/bulan", "baseline_value": 1260,
                   "baseline_unit": "menit/bulan", "target_value": 600, "target_unit": "menit/bulan"},
    "achievable": {"text": "Benchmark Line 1 rata-rata 540 menit/bulan", "basis_type": "benchmark", "solution_mentions": []},
    "relevant": {"text": "Mendukung KPI OEE plant 85%", "linked_targets": ["KPI OEE 85%"]},
    "time_bound": {"text": "Juni 2027", "month": 6, "year": 2027},
    "evidence": [],
}


class FakeLLM:
    def __init__(self, extraction_by_step=None, judge_verdict="PASS"):
        self.extraction_by_step = extraction_by_step or {"1.1": GOOD_1_1, "1.2": FACTS_1_2, "2.1": FACTS_2_1}
        self.judge_verdict = judge_verdict
        self.calls = []

    def json_call(self, system, user_text, schema, schema_name, images=None, extra_body=None):
        self.calls.append(schema_name)
        if schema_name.startswith("qcc_step_"):
            step = schema_name.removeprefix("qcc_step_").replace("_", ".")
            return self.extraction_by_step[step]
        if schema_name == "criterion_verdict":
            return {"verdict": self.judge_verdict, "evidence": ["slide 3"], "reason": "Uji.",
                    "gap_description": "Kurang jelas." if self.judge_verdict == "FAIL" else None}
        if schema_name == "step_summary":
            return {"summary": "Ringkasan uji.", "key_points": ["a"], "key_numbers": []}
        if schema_name == "project_tags":
            fn = schema["properties"]["function"]["enum"][0]
            topics = schema["properties"]["topics"]["items"]["enum"]
            return {"function": fn, "topics": topics[:6], "rationale": "Uji."}
        if schema_name == "baseline_verdict":
            return {"status": "NEED REVISION", "comments": ["Uji."]}
        raise AssertionError(f"unexpected schema {schema_name}")
