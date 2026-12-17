from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from cubby_library.interfaces.rest.app import health_payload

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "contracts" / "schema"


def test_health_schema_valid_and_payload_matches() -> None:
    schema = json.loads((SCHEMA_DIR / "health.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(health_payload()), key=lambda err: list(err.path))
    assert errors == []


def test_health_schema_rejects_bad_payload() -> None:
    schema = json.loads((SCHEMA_DIR / "health.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    assert list(validator.iter_errors({"status": "bad"}))
