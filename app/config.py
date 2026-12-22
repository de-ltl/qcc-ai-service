"""Runtime configuration, read from environment variables."""
import json
import os
from dataclasses import dataclass, field


def _json_env(name: str, default: dict) -> dict:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(
            f"{name} is not valid JSON: {raw!r}. Quote it in .env with single quotes "
            f"and load with: set -a; source .env; set +a  (a stale value may still be "
            f"in this shell: run 'unset {name}' or open a new terminal)"
        ) from e


@dataclass(frozen=True)
class Settings:
    # OpenAI-compatible endpoint of your self-hosted Qwen (vLLM / SGLang).
    llm_base_url: str = os.getenv("LLM_BASE_URL", "http://localhost:8000/v1")
    llm_api_key: str = os.getenv("LLM_API_KEY", "EMPTY")
    llm_model: str = os.getenv("LLM_MODEL", "Qwen/Qwen3.8-27B")
    llm_timeout_s: float = float(os.getenv("LLM_TIMEOUT_S", "300"))
    # Extra body merged into every request. Use it for thinking control, e.g.
    # {"chat_template_kwargs": {"enable_thinking": false}} -- check the exact
    # parameter name in your model card / serving framework docs.
    llm_extra_body: dict = field(default_factory=lambda: _json_env("LLM_EXTRA_BODY", {}))
    # Separate extra body for the judge calls, so thinking can be on for judging
    # and off for extraction (or vice versa) and measured independently.
    judge_extra_body: dict = field(default_factory=lambda: _json_env("JUDGE_EXTRA_BODY", {}))
    max_images_per_call: int = int(os.getenv("MAX_IMAGES_PER_CALL", "12"))
    db_path: str = os.getenv("DB_PATH", "qcc_ai.sqlite3")
    rubric_dir: str = os.getenv(
        "RUBRIC_DIR", os.path.join(os.path.dirname(__file__), "rubrics")
    )
    # Bump whenever a prompt changes, so stored results stay traceable.
    prompt_version: str = os.getenv("PROMPT_VERSION", "p1")


settings = Settings()
