"""Tests run against a fake LLM, so they must not depend on the shell's LLM settings.
conftest.py is loaded before the test modules import app.config."""
import os

for _var in ("LLM_EXTRA_BODY", "JUDGE_EXTRA_BODY", "DB_PATH", "RUBRIC_DIR"):
    os.environ.pop(_var, None)
