import os

from agent.config import load_config


def test_load_config_reads_shared_yaml(monkeypatch):
    monkeypatch.setenv("AGENT_CONFIG", "../../config/agent.yaml")
    monkeypatch.setenv("RUNTIME_CONFIG", "../../config/runtime.yaml")
    cfg = load_config()
    assert cfg.mode in ("isolated", "realistic")
    assert cfg.provider in ("mock", "anthropic", "azure_openai")
    assert cfg.workload["num_docs"] >= 1
    assert set(cfg.prompts) == {"supervisor", "worker_a", "worker_b", "aggregate"}
    assert cfg.app_port == 8001
