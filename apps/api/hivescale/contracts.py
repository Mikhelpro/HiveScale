"""Wire contracts shared by the API, worker, simulator and tests."""
import json
from functools import lru_cache

from jsonschema import Draft202012Validator

from .config import get_settings

CELLS = ("Left rear", "Left front", "Right rear", "Right front")  # C1..C4, never reorder
TOPIC = "hivescale/v1/devices/{device}/{suffix}"


def topic(device: str, suffix: str) -> str:
    return TOPIC.format(device=device, suffix=suffix)


@lru_cache
def validator(name: str) -> Draft202012Validator:
    schema = json.loads((get_settings().contracts_dir / f"{name}.schema.json").read_text("utf-8"))
    return Draft202012Validator(schema)


def schema_error(name: str, payload) -> str | None:
    err = next(iter(sorted(validator(name).iter_errors(payload), key=lambda e: list(map(str, e.path)))), None)
    if err is None:
        return None
    return f"{'/'.join(map(str, err.path)) or 'payload'}: {err.message[:160]}"
