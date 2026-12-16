"""SQLite persistence. Swap for Postgres in production; the queries are plain SQL.

Everything the AI produces is stored with model / prompt / rubric versions, and
every reviewer override is stored per criterion -- that log is the eval set and
any future fine-tuning data.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS submissions (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL, method TEXT NOT NULL, step TEXT NOT NULL,
  version INTEGER NOT NULL, filename TEXT, doc_text TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS extractions (
  id TEXT PRIMARY KEY, submission_id TEXT NOT NULL REFERENCES submissions(id),
  project_id TEXT NOT NULL, method TEXT NOT NULL, step TEXT NOT NULL, facts TEXT NOT NULL,
  model TEXT, prompt_version TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS results (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL, submission_id TEXT, method TEXT NOT NULL,
  step TEXT, kind TEXT NOT NULL, payload TEXT NOT NULL, model TEXT, prompt_version TEXT,
  rubric_version TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reviews (
  id TEXT PRIMARY KEY, result_id TEXT NOT NULL REFERENCES results(id), criterion_id TEXT,
  reviewer TEXT NOT NULL, ai_verdict TEXT, human_verdict TEXT NOT NULL, comment TEXT,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS master_data (
  kind TEXT NOT NULL, name TEXT NOT NULL, description TEXT, PRIMARY KEY (kind, name));
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, status TEXT NOT NULL, project_id TEXT, step TEXT, result TEXT,
  error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex


@contextmanager
def conn():
    c = sqlite3.connect(settings.db_path if _DB_PATH is None else _DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


_DB_PATH: str | None = None


def init_db(path: str | None = None) -> None:
    global _DB_PATH
    _DB_PATH = path
    with conn() as c:
        c.executescript(SCHEMA)


# ---------- submissions & extractions ----------

def create_submission(project_id, method, step, filename, doc_text) -> dict:
    with conn() as c:
        row = c.execute("SELECT COALESCE(MAX(version),0) v FROM submissions WHERE project_id=? AND method=? AND step=?",
                        (project_id, method, step)).fetchone()
        sid, ver = new_id(), row["v"] + 1
        c.execute("INSERT INTO submissions VALUES (?,?,?,?,?,?,?,?)",
                  (sid, project_id, method, step, ver, filename, doc_text, now()))
    return {"submission_id": sid, "version": ver}


def get_submission(submission_id) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM submissions WHERE id=?", (submission_id,)).fetchone()
    return dict(r) if r else None


def save_extraction(submission_id, project_id, method, step, facts) -> str:
    eid = new_id()
    with conn() as c:
        c.execute("INSERT INTO extractions VALUES (?,?,?,?,?,?,?,?,?)",
                  (eid, submission_id, project_id, method, step, json.dumps(facts, ensure_ascii=False),
                   settings.llm_model, settings.prompt_version, now()))
    return eid


def get_extraction(extraction_id) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM extractions WHERE id=?", (extraction_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["facts"] = json.loads(d["facts"])
    return d


def latest_facts_by_step(project_id, method) -> dict[str, dict]:
    """Latest extraction per step for a project -- the cross-step fact store."""
    with conn() as c:
        rows = c.execute("""
          SELECT e.step, e.facts FROM extractions e
          JOIN (SELECT step, MAX(rowid) mr FROM extractions WHERE project_id=? AND method=? GROUP BY step) l
            ON e.rowid=l.mr
          WHERE e.project_id=? AND e.method=?""", (project_id, method, project_id, method)).fetchall()
    return {r["step"]: json.loads(r["facts"]) for r in rows}


# ---------- results & reviews ----------

def save_result(project_id, method, kind, payload, submission_id=None, step=None, rubric_version=None) -> str:
    rid = new_id()
    with conn() as c:
        c.execute("INSERT INTO results VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (rid, project_id, submission_id, method, step, kind, json.dumps(payload, ensure_ascii=False),
                   settings.llm_model, settings.prompt_version, rubric_version, now()))
    return rid


def get_result(result_id) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM results WHERE id=?", (result_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["payload"] = json.loads(d["payload"])
    return d


def list_results(project_id, kind=None) -> list[dict]:
    q, args = "SELECT * FROM results WHERE project_id=?", [project_id]
    if kind:
        q += " AND kind=?"
        args.append(kind)
    with conn() as c:
        rows = c.execute(q + " ORDER BY created_at", args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["payload"] = json.loads(d["payload"])
        out.append(d)
    return out


def save_review(result_id, criterion_id, reviewer, ai_verdict, human_verdict, comment) -> str:
    vid = new_id()
    with conn() as c:
        c.execute("INSERT INTO reviews VALUES (?,?,?,?,?,?,?,?)",
                  (vid, result_id, criterion_id, reviewer, ai_verdict, human_verdict, comment, now()))
    return vid


def export_labels() -> list[dict]:
    """Joined AI verdict vs human verdict per criterion -- feed for the eval harness."""
    with conn() as c:
        rows = c.execute("""
          SELECT v.criterion_id, v.ai_verdict, v.human_verdict, v.reviewer, v.comment,
                 r.project_id, r.step, r.rubric_version, r.prompt_version, r.model, r.submission_id
          FROM reviews v JOIN results r ON r.id=v.result_id ORDER BY v.created_at""").fetchall()
    return [dict(r) for r in rows]


# ---------- master data ----------

def get_master(kind) -> list[dict]:
    with conn() as c:
        rows = c.execute("SELECT name, description FROM master_data WHERE kind=? ORDER BY name", (kind,)).fetchall()
    return [dict(r) for r in rows]


def put_master(kind, items: list[dict]) -> None:
    with conn() as c:
        c.execute("DELETE FROM master_data WHERE kind=?", (kind,))
        c.executemany("INSERT INTO master_data VALUES (?,?,?)",
                      [(kind, i["name"], i.get("description")) for i in items])


# ---------- jobs ----------

def create_job(project_id, step) -> str:
    jid = new_id()
    with conn() as c:
        c.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?)", (jid, "queued", project_id, step, None, None, now(), now()))
    return jid


def update_job(job_id, status, result=None, error=None) -> None:
    with conn() as c:
        c.execute("UPDATE jobs SET status=?, result=?, error=?, updated_at=? WHERE id=?",
                  (status, json.dumps(result, ensure_ascii=False) if result is not None else None, error, now(), job_id))


def get_job(job_id) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["result"] = json.loads(d["result"]) if d["result"] else None
    return d
