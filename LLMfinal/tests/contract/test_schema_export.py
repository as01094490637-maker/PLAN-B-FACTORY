"""Exported schemas must faithfully describe the checked-in Python contracts."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from packages.contracts.models import ALL_MODELS

pytestmark = pytest.mark.phase1

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / "packages" / "contracts" / "schemas"


def objects(schema: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(schema, dict):
        if schema.get("type") == "object" and "properties" in schema:
            found.append(schema)
        for value in schema.values():
            found.extend(objects(value))
    elif isinstance(schema, list):
        for value in schema:
            found.extend(objects(value))
    return found


def test_registry_covers_all_documented_contract_families() -> None:
    required = {
        "EvidenceArtifact",
        "EvidenceBundle",
        "EvidenceRef",
        "Feature",
        "OrderField",
        "BusinessRule",
        "RuleParams",
        "Unknown",
        "RecoverySpec",
        "TestPlan",
        "TestCase",
        "TestRequest",
        "ExpectedResponse",
        "GeneratedFile",
        "GenerationOutput",
        "GenerationManifest",
        "WorkerRequest",
        "WorkerResponse",
        "SecurityReport",
        "VerificationReport",
        "ArtifactBinding",
        "CatalogSnapshot",
        "OrderDynamicFields",
        "CanonicalOrderRequest",
        "StoredOrder",
        "OrderResponse",
        "SyncBatch",
        "SyncEvent",
        "SyncReceipt",
        "IntentResolution",
        "ReconciliationReport",
        "ApprovalRequest",
        "WorkflowCommand",
        "EventEnvelope",
        "ModelCallRecord",
        "IncidentSignal",
        "EvaluationReport",
    }
    assert required <= set(ALL_MODELS)
    assert all(name == model.__name__ for name, model in ALL_MODELS.items())


@pytest.mark.parametrize("name", sorted(ALL_MODELS))
def test_checked_in_schemas_match_python_models_exactly(name: str) -> None:
    expected = ALL_MODELS[name].model_json_schema()
    exported = json.loads((SCHEMAS / f"{name}.json").read_text(encoding="utf-8"))
    assert exported == expected
    assert ALL_MODELS[name].model_json_schema() == expected


@pytest.mark.parametrize("name", sorted(ALL_MODELS))
def test_each_dto_schema_forbids_extra_properties_and_requires_nullable_fields(name: str) -> None:
    for schema in objects(ALL_MODELS[name].model_json_schema()):
        assert schema.get("additionalProperties") is False, (name, schema.get("title"))
        assert set(schema["properties"]) == set(schema.get("required", [])), (
            name,
            schema.get("title"),
        )


def test_schema_directory_has_no_unregistered_or_missing_models() -> None:
    assert {path.stem for path in SCHEMAS.glob("*.json")} == set(ALL_MODELS)


def test_export_check_reports_clean_deterministic_schema_artifacts() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/export_contracts.py", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
