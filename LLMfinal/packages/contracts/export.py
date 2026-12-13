"""Deterministic schema manifest; never imports candidate paths or scans the workspace."""

from __future__ import annotations

import hashlib
import json

from pydantic import BaseModel

from .ddl import postgres_ddl, primary_runtime_ddl, sqlite_ddl
from .models import ALL_MODELS
from .state import TRANSITIONS, TransitionContext


def exported_files() -> dict[str, str]:
    models: dict[str, type[BaseModel]] = dict(ALL_MODELS)
    models["TransitionContext"] = TransitionContext
    files: dict[str, str] = {}
    for name, model in sorted(models.items()):
        files[f"schemas/{name}.json"] = (
            json.dumps(
                model.model_json_schema(),
                indent=2,
                ensure_ascii=False,
                sort_keys=True,
            )
            + "\n"
        )
    transitions = [
        {"current": current.value, "target": target.value, "guards": list(guards)}
        for (current, target), guards in sorted(TRANSITIONS.items())
    ]
    files["transitions.json"] = json.dumps(transitions, indent=2, sort_keys=True) + "\n"
    manifest = {
        "schema_version": "1.0",
        "model_names": sorted(models),
        "files_sha256": {
            name: hashlib.sha256(content.encode("utf-8")).hexdigest()
            for name, content in sorted(files.items())
        },
        "ddl_sha256": {
            "sqlite.sql": hashlib.sha256(sqlite_ddl().encode("utf-8")).hexdigest(),
            "postgres.sql": hashlib.sha256(postgres_ddl().encode("utf-8")).hexdigest(),
            "primary_runtime.sql": hashlib.sha256(
                primary_runtime_ddl().encode("utf-8")
            ).hexdigest(),
        },
    }
    files["schema_manifest.json"] = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    return files
