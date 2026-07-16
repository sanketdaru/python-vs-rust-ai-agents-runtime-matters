"""Load shared config (agent.yaml + runtime.yaml) plus infra endpoints from env."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class AppConfig:
    mode: str
    provider: str
    llm_base_url: str
    llm_model: str
    prompts: dict
    workers: list
    deepwiki: dict
    thresholds: dict
    workload: dict
    float_tolerance: float
    app_port: int
    pg: dict = field(default_factory=dict)
    s3: dict = field(default_factory=dict)


def _read_yaml(path: str) -> dict:
    return yaml.safe_load(Path(path).read_text())


def load_config() -> AppConfig:
    agent = _read_yaml(os.environ.get("AGENT_CONFIG", "config/agent.yaml"))
    runtime = _read_yaml(os.environ.get("RUNTIME_CONFIG", "config/runtime.yaml"))

    provider = runtime["provider"]
    base_url = os.environ.get("LLM_BASE_URL") or runtime["providers"][provider]["base_url"]
    model = os.environ.get("LLM_MODEL") or agent["model"]

    return AppConfig(
        mode=runtime["mode"],
        provider=provider,
        llm_base_url=base_url,
        llm_model=model,
        prompts=agent["prompts"],
        workers=agent["workers"],
        deepwiki=agent["tools"]["deepwiki"],
        thresholds=agent["thresholds"],
        workload=agent["workload"],
        float_tolerance=float(runtime["float_tolerance"]),
        app_port=int(os.environ.get("APP_PORT", runtime["server"]["python_port"])),
        pg={
            "host": os.environ.get("POSTGRES_HOST", "localhost"),
            "port": int(os.environ.get("POSTGRES_PORT", "5432")),
            "user": os.environ.get("POSTGRES_USER", "agent"),
            "password": os.environ.get("POSTGRES_PASSWORD", "agent"),
            "dbname": os.environ.get("POSTGRES_DB", "agentbench"),
        },
        s3={
            "endpoint": os.environ.get("MINIO_ENDPOINT", "http://localhost:9010"),
            "access_key": os.environ.get("MINIO_ROOT_USER", "minioadmin"),
            "secret_key": os.environ.get("MINIO_ROOT_PASSWORD", "minioadmin"),
            "bucket": os.environ.get("MINIO_BUCKET", "corpus"),
        },
    )
