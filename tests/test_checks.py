from app.checks import REGISTRY
from app.compliance import evaluate_step

from .fakes import BAD_1_1, FACTS_1_2, FACTS_2_1, GOOD_1_1, FakeLLM

PARETO_PARAMS = {"other_labels": ["lain", "lainnya", "others"], "require_cumulative_line": True}


def test_pareto_good():
    assert REGISTRY["pareto_correct"](GOOD_1_1, {}, PARETO_PARAMS).verdict == "PASS"


def test_pareto_bad_sorting_other_position_no_cumulative():
    r = REGISTRY["pareto_correct"](BAD_1_1, {}, PARETO_PARAMS)
    assert r.verdict == "FAIL"
    assert "diurutkan" in r.reason and "Lainnya" in r.reason and "kumulatif" in r.reason


def test_selected_not_largest_without_justification_fails():
    assert REGISTRY["selected_problem_largest_or_justified"](BAD_1_1, {}, {}).verdict == "FAIL"


def test_selected_not_largest_with_justification_is_unsure():
    f = {**BAD_1_1, "selected_problem": {"name": "Nozzle", "pareto_level": 1,
                                         "justification_if_not_largest": "Seal sedang ditangani tim lain"}}
    assert REGISTRY["selected_problem_largest_or_justified"](f, {}, {}).verdict == "UNSURE"


def test_solution_mentioned_fails():
    assert REGISTRY["no_solution_mentioned"](BAD_1_1, {}, {}).verdict == "FAIL"


def test_data_sufficient_unsure_until_ci_sets_threshold():
    assert REGISTRY["data_sufficient"](GOOD_1_1, {}, {"min_periods": None}).verdict == "UNSURE"
    assert REGISTRY["data_sufficient"](GOOD_1_1, {}, {"min_periods": 12}).verdict == "FAIL"
    assert REGISTRY["data_sufficient"](GOOD_1_1, {}, {"min_periods": 6}).verdict == "PASS"


def test_cross_step_baseline_and_direction():
    prior = {"1.1": GOOD_1_1, "1.2": FACTS_1_2}
    assert REGISTRY["baseline_matches_step_1_1"](FACTS_2_1, prior, {"rel_tolerance": 0.02}).verdict == "PASS"
    wrong = {**FACTS_2_1, "measurable": {**FACTS_2_1["measurable"], "baseline_value": 1500}}
    assert REGISTRY["baseline_matches_step_1_1"](wrong, prior, {"rel_tolerance": 0.02}).verdict == "FAIL"
    up = {**FACTS_2_1, "measurable": {**FACTS_2_1["measurable"], "target_value": 1400}}
    assert REGISTRY["target_direction_matches_theme"](up, prior, {}).verdict == "FAIL"


def test_time_bound_requires_month_and_year():
    f = {**FACTS_2_1, "time_bound": {"text": "tahun depan", "month": None, "year": 2027}}
    assert REGISTRY["smart_time_bound"](f, {}, {}).verdict == "FAIL"


def test_theme_verb():
    assert REGISTRY["theme_verb_problem"](FACTS_1_2, {}, {"verbs": ["menurunkan"]}).verdict == "PASS"
    sol = {**FACTS_1_2, "theme_text": "Pemasangan sensor pada filler Line 2"}
    assert REGISTRY["theme_verb_problem"](sol, {}, {"verbs": ["menurunkan"]}).verdict == "FAIL"


def test_step_aggregation_good_vs_bad():
    good = evaluate_step(FakeLLM(), "QCC", "1.1", GOOD_1_1, {})
    assert good["status"] == "COMPLIED"
    assert good["needs_human_review"] is True  # 1.1-E threshold not yet defined by CI team
    bad = evaluate_step(FakeLLM(), "QCC", "1.1", BAD_1_1, {})
    assert bad["status"] == "NEED REVISION"
    failed = {p.split("]")[0].strip("[") for p in bad["revision_points"]}
    assert {"1.1-A", "1.1-F", "1.1-G", "1.1-H"} <= failed


def test_llm_fail_drives_status():
    res = evaluate_step(FakeLLM(judge_verdict="FAIL"), "QCC", "1.1", GOOD_1_1, {})
    assert res["status"] == "NEED REVISION"


def test_cross_step_llm_criterion_unsure_without_prior():
    res = evaluate_step(FakeLLM(), "QCC", "1.2", FACTS_1_2, {})
    c = next(c for c in res["criteria"] if c["criterion_id"] == "1.2-C")
    assert c["verdict"] == "UNSURE"


def test_slide_reference_is_not_a_location():
    f = {**FACTS_2_1, "specific": {**FACTS_2_1["specific"], "location": "Slide 1"}}
    assert REGISTRY["smart_specific"](f, {}, {}).verdict == "FAIL"
    assert REGISTRY["theme_has_location"]({**FACTS_1_2, "location": "Halaman 3"}, {}, {}).verdict == "FAIL"


def test_field_definitions_reach_the_prompt():
    from app.extraction import build_prompt
    from app.parsing import ParsedDoc
    p = build_prompt("2.1", ParsedDoc(slides=[{"index": 1, "text": "x", "tables": [], "charts": [], "image_ids": []}]))
    assert "specific.location: Physical place" in p and "NEVER a slide" in p
    assert "measurable.baseline_value" in p
