# LIGHT AI service (Data team scope)

Processes QCC steps with a self-hosted Qwen model: extraction, compliance (COMPLIED / NEED REVISION),
summary per step, target, tags, and storage. Upload UI and submit flow belong to the Dev team, who call these endpoints.

## Design in one paragraph

Each step document is **parsed once** (native PPTX chart data, tables, text, images) and **extracted once**
into a fixed JSON schema per step. Every other endpoint reads that stored extraction, so compliance,
summary, target and tags never disagree about the facts. Compliance runs **one criterion at a time**
from `app/rubrics/qcc.yaml`: arithmetic/format rules in Python (`app/checks.py`), judgement rules via the
LLM with a JSON-schema verdict. Cross-step rules (theme vs 1.1 data, 2.1 baseline vs 1.1 actual) read
earlier steps from the fact store. Reviewer overrides are logged per criterion and exported as labels.

## Endpoints

| Endpoint | MoM item | What it does |
|---|---|---|
| `POST /v1/{method}/steps/{step}/process` | Submit per step | Orchestrator: parse → extract → compliance → summary, stored. Async job by default (`?sync=true` for dev). **This is what Dev calls on each upload.** |
| `GET /v1/jobs/{job_id}` | — | Poll job status/result |
| `POST /v1/{method}/steps/{step}/extract` | Storage | Parse + extract only; returns `extraction_id` and facts |
| `POST /v1/{method}/steps/{step}/compliance` | Compliance check | Per-criterion verdicts + status. `mode=baseline` runs the single-prompt benchmark |
| `POST /v1/{method}/steps/{step}/summary` | Summary per step | Summary, key points, key numbers |
| `GET /v1/{method}/projects/{project_id}/target` | Target | Read from 2.1 extraction (no generation) |
| `POST /v1/{method}/projects/{project_id}/tags` | Tags (max 5) | 1 Function + ≤4 Topics, constrained to master data |
| `GET /v1/projects/{project_id}/results` | Storage | All stored results (`?kind=compliance|summary|target|tags`) |
| `POST /v1/results/{result_id}/reviews` | Calibration | CI reviewer override per criterion or overall status |
| `GET /v1/labels/export` | Calibration | AI vs human verdicts, for measuring agreement |
| `GET /v1/rubrics/{method}/{step}` | Patokan compliance | Current criteria for a step |
| `GET/PUT /v1/master/{functions|topics}` | Master data | Function and Problem/Solution Topic lists |

Interactive docs at `/docs` once running.

## Run

```bash
python3 -m venv .venv            # Ubuntu: sudo apt install python3-venv if this fails
source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q              # fake LLM, no GPU needed -> 17 passed

cp .env.example .env             # point LLM_BASE_URL at your vLLM/SGLang server
set -a; source .env; set +a      # JSON values in .env must stay single-quoted
uvicorn app.main:app --host 0.0.0.0 --port 8080   # runs in the foreground
```

Serve Qwen with an OpenAI-compatible server that supports `response_format: json_schema`
(vLLM / SGLang structured outputs). Thinking mode is controlled through `LLM_EXTRA_BODY` /
`JUDGE_EXTRA_BODY`; check the exact parameter name in your model card.

## Adding A3 / QCP later

1. Add `app/rubrics/a3.yaml` with its steps and criteria.
2. Add extraction schemas for those step IDs in `app/extraction.py` (namespace them if IDs collide with QCC).
3. Add any new code checks to `app/checks.py`.

No new endpoints needed.

## Open items for the CI team (status is UNSURE until set)

- `1.1-E` minimum data (periods / data points) -- currently `null`
- `1.1-F` Pareto house rules ("Lainnya" last? cumulative line mandatory?)
- `1.1-B` is the process flow always required?
- Severity (major vs minor) for every criterion -- current values are proposals
- Rubric for steps 3–8
- Per-criterion labels on the sample QCC documents (MoM item 6), not only an overall status
- Who generates the downloadable document (Data or Dev)? Results are stored as JSON; rendering is not built yet.
