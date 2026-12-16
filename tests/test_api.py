import pytest
from fastapi.testclient import TestClient

from app import store
from app.llm import set_llm
from app.main import app

from .fakes import FakeLLM


@pytest.fixture()
def client(tmp_path):
    store.init_db(str(tmp_path / "t.sqlite3"))
    fake = FakeLLM()
    set_llm(fake)
    with TestClient(app) as c:
        c.fake = fake
        yield c


def _upload(c, step, sync=True, project="P1"):
    return c.post(f"/v1/qcc/steps/{step}/process", params={"sync": sync},
                  data={"project_id": project}, files={"file": (f"step{step}.txt", b"isi slide", "text/plain")})


def test_full_flow(client):
    c = client
    c.put("/v1/master/functions", json=[{"name": "Production"}, {"name": "Maintenance"}])
    c.put("/v1/master/topics", json=[{"name": t} for t in ["Downtime", "OEE", "Filling", "Preventive maintenance", "Setup"]])

    r = _upload(c, "1.1")
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["compliance"]["status"] == "COMPLIED"
    assert body["version"] == 1

    assert _upload(c, "1.2").json()["compliance"]["step"] == "1.2"
    r21 = _upload(c, "2.1").json()
    m2 = next(x for x in r21["compliance"]["criteria"] if x["criterion_id"] == "2.1-M2")
    assert m2["verdict"] == "PASS"  # cross-step: baseline matched 1.1 actual

    t = c.get("/v1/qcc/projects/P1/target").json()
    assert t["baseline_value"] == 1260 and t["target_value"] == 600 and t["deadline"] == "2027-06"

    tags = c.post("/v1/qcc/projects/P1/tags").json()
    assert tags["function"] in {"Production", "Maintenance"}
    assert len(tags["topics"]) <= 4 and len(tags["tags"]) <= 5

    rev = c.post(f"/v1/results/{body['compliance_result_id']}/reviews",
                 json={"reviewer": "ci.reviewer", "items": [
                     {"criterion_id": "1.1-B", "human_verdict": "FAIL", "comment": "flow kurang jelas"},
                     {"criterion_id": None, "human_verdict": "NEED REVISION"}]})
    assert rev.status_code == 200, rev.text
    labels = c.get("/v1/labels/export").json()
    assert {(l["criterion_id"], l["ai_verdict"], l["human_verdict"]) for l in labels} == {
        ("1.1-B", "PASS", "FAIL"), (None, "COMPLIED", "NEED REVISION")}

    assert len(c.get("/v1/projects/P1/results", params={"kind": "compliance"}).json()) == 3


def test_resubmission_increments_version(client):
    _upload(client, "1.1")
    assert _upload(client, "1.1").json()["version"] == 2


def test_async_job(client):
    r = _upload(client, "1.1", sync=False)
    job = client.get(f"/v1/jobs/{r.json()['job_id']}").json()
    assert job["status"] == "done", job  # TestClient runs background tasks before returning
    assert job["result"]["compliance"]["status"] in ("COMPLIED", "NEED REVISION")


def test_granular_endpoints_and_baseline(client):
    c = client
    ex = c.post("/v1/qcc/steps/1.1/extract", data={"project_id": "P2"},
                files={"file": ("s.txt", b"x", "text/plain")}).json()
    comp = c.post("/v1/qcc/steps/1.1/compliance", json={"extraction_id": ex["extraction_id"]}).json()
    assert comp["status"] == "COMPLIED"
    base = c.post("/v1/qcc/steps/1.1/compliance",
                  json={"extraction_id": ex["extraction_id"], "mode": "baseline", "guideline_text": "pedoman"}).json()
    assert base["mode"] == "baseline"
    summ = c.post("/v1/qcc/steps/1.1/summary", json={"extraction_id": ex["extraction_id"]}).json()
    assert summ["summary"]


def test_unknown_step_and_missing_prereqs(client):
    assert client.post("/v1/qcc/steps/9.9/process", data={"project_id": "P"},
                       files={"file": ("a.txt", b"x", "text/plain")}).status_code == 404
    assert client.get("/v1/qcc/projects/NOPE/target").status_code == 409
    _upload(client, "1.1", project="P3")
    assert client.post("/v1/qcc/projects/P3/tags").status_code == 409  # master data empty
