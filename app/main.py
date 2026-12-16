"""LIGHT project -- Data team AI service (summary, tagging, compliance, storage).

Upload UI and submit flow belong to the Dev team; they call these endpoints.
Method is a path parameter so A3 / QCP can be added later by dropping in a
rubric YAML + extraction schemas, without new endpoints.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from . import store
from .compliance import evaluate_step, evaluate_step_baseline, load_rubric, step_rubric
from .extraction import STEP_SCHEMAS, extract_step
from .generation import summarize_step, tag_project, target_from_facts
from .llm import get_llm
from .parsing import parse_document

@asynccontextmanager
async def lifespan(_app: FastAPI):
    store.init_db(store._DB_PATH)
    yield


app = FastAPI(title="LIGHT AI service", version="0.1.0", lifespan=lifespan)

MasterKind = Literal["functions", "topics"]


# ---------- helpers ----------

def _check_method_step(method: str, step: str) -> str:
    method = method.upper()
    try:
        step_rubric(method, step)
    except (FileNotFoundError, KeyError) as e:
        raise HTTPException(404, str(e))
    if step not in STEP_SCHEMAS:
        raise HTTPException(404, f"No extraction schema for step {step}")
    return method


def _run_pipeline(method: str, step: str, project_id: str, filename: str, blob: bytes) -> dict:
    """parse -> extract -> compliance -> summary, all stored. Used by /process."""
    llm = get_llm()
    doc = parse_document(filename, blob)
    doc_text = doc.as_prompt_text()
    sub = store.create_submission(project_id, method, step, filename, doc_text)
    facts = extract_step(llm, step, doc)
    eid = store.save_extraction(sub["submission_id"], project_id, method, step, facts)

    prior = store.latest_facts_by_step(project_id, method)
    prior.pop(step, None)
    comp = evaluate_step(llm, method, step, facts, prior, doc_text, doc.images)
    comp_id = store.save_result(project_id, method, "compliance", comp, sub["submission_id"], step, comp["rubric_version"])

    summ = summarize_step(llm, method, step, comp["step_name"], facts)
    summ_id = store.save_result(project_id, method, "summary", summ, sub["submission_id"], step)

    return {
        **sub, "extraction_id": eid,
        "compliance_result_id": comp_id, "compliance": comp,
        "summary_result_id": summ_id, "summary": summ,
    }


# ---------- orchestrated endpoint (what the Dev team calls on each step upload) ----------

@app.post("/v1/{method}/steps/{step}/process", status_code=202)
async def process_step(method: str, step: str, background: BackgroundTasks,
                       project_id: str = Form(...), file: UploadFile = File(...),
                       sync: bool = Query(False, description="Run inline (dev/testing). Default is async job.")):
    method = _check_method_step(method, step)
    blob = await file.read()
    if sync:
        return _run_pipeline(method, step, project_id, file.filename, blob)
    job_id = store.create_job(project_id, step)

    def _job():
        store.update_job(job_id, "running")
        try:
            store.update_job(job_id, "done", result=_run_pipeline(method, step, project_id, file.filename, blob))
        except Exception as exc:
            store.update_job(job_id, "failed", error=repr(exc))

    background.add_task(_job)
    return {"job_id": job_id, "status": "queued"}


@app.get("/v1/jobs/{job_id}")
def get_job(job_id: str):
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(404, "job not found")
    return job


# ---------- granular endpoints (one problem each) ----------

@app.post("/v1/{method}/steps/{step}/extract")
async def extract(method: str, step: str, project_id: str = Form(...), file: UploadFile = File(...)):
    method = _check_method_step(method, step)
    blob = await file.read()
    try:
        doc = parse_document(file.filename, blob)
    except ValueError as e:
        raise HTTPException(415, str(e))
    sub = store.create_submission(project_id, method, step, file.filename, doc.as_prompt_text())
    facts = extract_step(get_llm(), step, doc)
    eid = store.save_extraction(sub["submission_id"], project_id, method, step, facts)
    return {**sub, "extraction_id": eid, "facts": facts}


class ExtractionRef(BaseModel):
    extraction_id: str
    mode: Literal["rubric", "baseline"] = "rubric"
    guideline_text: str | None = Field(None, description="Required for mode=baseline")


@app.post("/v1/{method}/steps/{step}/compliance")
def compliance(method: str, step: str, body: ExtractionRef):
    method = _check_method_step(method, step)
    ex = store.get_extraction(body.extraction_id)
    if not ex or ex["step"] != step:
        raise HTTPException(404, "extraction not found for this step")
    sub = store.get_submission(ex["submission_id"])
    if body.mode == "baseline":
        if not body.guideline_text:
            raise HTTPException(422, "guideline_text is required for mode=baseline")
        res = evaluate_step_baseline(get_llm(), method, step, body.guideline_text, sub["doc_text"])
        rid = store.save_result(ex["project_id"], method, "compliance_baseline", res, ex["submission_id"], step)
        return {"result_id": rid, **res}
    prior = store.latest_facts_by_step(ex["project_id"], method)
    prior.pop(step, None)
    res = evaluate_step(get_llm(), method, step, ex["facts"], prior, sub["doc_text"])
    rid = store.save_result(ex["project_id"], method, "compliance", res, ex["submission_id"], step, res["rubric_version"])
    return {"result_id": rid, **res}


@app.post("/v1/{method}/steps/{step}/summary")
def summary(method: str, step: str, body: ExtractionRef):
    method = _check_method_step(method, step)
    ex = store.get_extraction(body.extraction_id)
    if not ex or ex["step"] != step:
        raise HTTPException(404, "extraction not found for this step")
    res = summarize_step(get_llm(), method, step, step_rubric(method, step)["name"], ex["facts"])
    rid = store.save_result(ex["project_id"], method, "summary", res, ex["submission_id"], step)
    return {"result_id": rid, **res}


@app.get("/v1/{method}/projects/{project_id}/target")
def target(method: str, project_id: str):
    facts = store.latest_facts_by_step(project_id, method.upper())
    if "2.1" not in facts:
        raise HTTPException(409, "Step 2.1 has not been extracted for this project yet")
    res = target_from_facts(facts["2.1"])
    rid = store.save_result(project_id, method.upper(), "target", res, step="2.1")
    return {"result_id": rid, **res}


@app.post("/v1/{method}/projects/{project_id}/tags")
def tags(method: str, project_id: str):
    facts = store.latest_facts_by_step(project_id, method.upper())
    if not facts:
        raise HTTPException(409, "No extracted steps for this project yet")
    functions = [m["name"] for m in store.get_master("functions")]
    topics = [m["name"] for m in store.get_master("topics")]
    try:
        res = tag_project(get_llm(), functions, topics, facts)
    except ValueError as e:
        raise HTTPException(409, str(e))
    rid = store.save_result(project_id, method.upper(), "tags", res)
    return {"result_id": rid, **res}


@app.get("/v1/projects/{project_id}/results")
def results(project_id: str, kind: str | None = None):
    return store.list_results(project_id, kind)


# ---------- human-in-the-loop ----------

class ReviewItem(BaseModel):
    criterion_id: str | None = Field(None, description="null = review of the overall step status")
    human_verdict: str = Field(..., description="PASS/FAIL/NA/UNSURE per criterion, or COMPLIED/NEED REVISION for status")
    comment: str | None = None


class ReviewBody(BaseModel):
    reviewer: str
    items: list[ReviewItem]


@app.post("/v1/results/{result_id}/reviews")
def review(result_id: str, body: ReviewBody):
    res = store.get_result(result_id)
    if not res or res["kind"] != "compliance":
        raise HTTPException(404, "compliance result not found")
    by_id = {c["criterion_id"]: c["verdict"] for c in res["payload"]["criteria"]}
    ids = []
    for it in body.items:
        if it.criterion_id is not None and it.criterion_id not in by_id:
            raise HTTPException(422, f"unknown criterion {it.criterion_id}")
        ai = by_id.get(it.criterion_id) if it.criterion_id else res["payload"]["status"]
        ids.append(store.save_review(result_id, it.criterion_id, body.reviewer, ai, it.human_verdict, it.comment))
    return {"review_ids": ids}


@app.get("/v1/labels/export")
def labels_export():
    return store.export_labels()


# ---------- reference data ----------

@app.get("/v1/rubrics/{method}/{step}")
def get_rubric(method: str, step: str):
    method = _check_method_step(method, step)
    return {"version": load_rubric(method)["version"], **step_rubric(method, step)}


class MasterItem(BaseModel):
    name: str
    description: str | None = None


@app.get("/v1/master/{kind}")
def master_get(kind: MasterKind):
    return store.get_master(kind)


@app.put("/v1/master/{kind}")
def master_put(kind: MasterKind, items: list[MasterItem]):
    store.put_master(kind, [i.model_dump() for i in items])
    return {"count": len(items)}


@app.get("/health")
def health():
    return {"ok": True}
