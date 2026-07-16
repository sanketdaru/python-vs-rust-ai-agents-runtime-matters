"""Validate shared config YAMLs against their JSON schemas. Exit 1 on any failure."""
import json
import sys
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
PAIRS = [
    (ROOT / "config/agent.yaml", ROOT / "config/schema/agent.schema.json"),
    (ROOT / "config/runtime.yaml", ROOT / "config/schema/runtime.schema.json"),
]


def validate(doc_path: Path, schema_path: Path) -> list[str]:
    schema = json.loads(schema_path.read_text())
    doc = yaml.safe_load(doc_path.read_text())
    validator = Draft202012Validator(schema)
    return [f"{doc_path.name}: {e.json_path}: {e.message}"
            for e in validator.iter_errors(doc)]


def main() -> int:
    errors: list[str] = []
    for doc_path, schema_path in PAIRS:
        errors.extend(validate(doc_path, schema_path))
    # cross-check: runtime.provider must exist in providers map
    rt = yaml.safe_load((ROOT / "config/runtime.yaml").read_text())
    if rt["provider"] not in rt["providers"]:
        errors.append(f"runtime.yaml: provider '{rt['provider']}' not in providers map")
    if errors:
        print("CONFIG INVALID:")
        for e in errors:
            print("  -", e)
        return 1
    print("CONFIG OK: agent.yaml, runtime.yaml valid against schemas")
    return 0


if __name__ == "__main__":
    sys.exit(main())
