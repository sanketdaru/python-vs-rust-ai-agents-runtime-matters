"""End-to-end isolated-mode invoke against running infra. Validates result schema."""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator


@pytest.mark.integration
def test_invoke_isolated_returns_valid_result():
    from fastapi.testclient import TestClient
    from agent.server import app  # requires isolated mode + running infra reachable via env

    root = Path(__file__).resolve().parents[3]
    schema = json.loads((root / "config/schema/result.schema.json").read_text())
    client = TestClient(app)
    r = client.post("/invoke", json={"query": "what is this repo about?"})
    assert r.status_code == 200
    payload = r.json()
    Draft202012Validator(schema).validate(payload)   # raises on invalid
    assert payload["runtime"] == "python"
    assert payload["mode"] == "isolated"
    assert payload["step_metrics"]["total_ms"] >= 0
