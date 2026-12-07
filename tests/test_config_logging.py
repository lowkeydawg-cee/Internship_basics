import json

import pytest

from opportunity_atlas.config import DEFAULT_MODEL, Settings
from opportunity_atlas.observability import configure, get_logger


def test_model_default_and_override() -> None:
    assert Settings.from_env({}).claude_model == DEFAULT_MODEL
    assert (
        Settings.from_env({"CLAUDE_MODEL": "claude-sonnet-5-5"}).claude_model == "claude-sonnet-5-5"
    )


def test_api_key_not_in_repr() -> None:
    s = Settings.from_env({"ANTHROPIC_API_KEY": "sk-ant-secret-value-123"})
    assert "sk-ant" not in repr(s)


def test_http_attempts_bounded() -> None:
    assert Settings.from_env({"ATLAS_HTTP_MAX_ATTEMPTS": "99"}).http_max_attempts == 5


def test_logs_redact_secrets(capsys: pytest.CaptureFixture[str]) -> None:
    configure()
    get_logger(run_id="r1").info(
        "x", api_key="sk-ant-abcdefghijkl", note="header Bearer abcdefghijklmnop", input_tokens=5
    )
    line = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert line["api_key"] == "[REDACTED]"
    assert "abcdefghijklmnop" not in line["note"]
    assert line["input_tokens"] == 5
    assert line["run_id"] == "r1"
