"""Hand-authored FAKE CLI inputs; never model output or a live service snapshot.

Original checked-in evidence is read without modification. New timestamps describe
creation of this synthetic fixture, not reacquisition of real service evidence.
Generated-source strings are inert and deliberately fail if imported or executed.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4

from apps.control_plane.evidence import MAX_MANIFEST_BYTES, _directory, _read
from apps.control_plane.generation.prompts import build_request
from apps.control_plane.generation.types import RecordedExchange, Role, RoleReply
from apps.control_plane.generation.validation import FrozenContext, load_context, validate_spec
from packages.contracts.common import Mode, canonical_bytes, contract_digest
from packages.contracts.models import (
    GENERATED_PATHS,
    GenerationOutput,
    ModelCallRecord,
    RecoverySpec,
    TestPlan,
    validate_test_plan_against_spec,
)
from scripts import generate_local

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_MODEL = "hand-authored-synthetic-phase4-cli"
TEST_CANARY = "authored_private_test_canary"
SOURCE_FILES = ("service.md", "catalog.json", "schema.sql", "manifest.json")
PackId = Literal["dev_a", "dev_b"]
Scenario = Literal["valid", "invalid_quote", "retry_generator"]


@dataclass(frozen=True)
class PreparedFixture:
    root: Path
    pack_id: PackId
    scenario: Scenario
    run_id: UUID
    incident_id: UUID
    registry_root: Path
    bundle_sha256: str
    exchange_paths: tuple[Path, ...]
    provenance_path: Path


def _json(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _write(path: Path, value: bytes) -> None:
    with path.open("xb") as target:
        target.write(value)


def _spec(context: FrozenContext, pack_id: PackId) -> RecoverySpec:
    service = next(a for a in context.bundle.artifacts if a.kind == "service_spec")

    def ref(line: int) -> dict[str, Any]:
        return {
            "artifact_id": str(service.artifact_id),
            "locator": f"lines:{line}-{line}",
            "quote": context.content["service.md"].splitlines()[line - 1],
        }

    field = "pickup_time" if pack_id == "dev_a" else "table_number"
    params = {"min_total_krw": None, "max_per_item": None, "time_start": None, "time_end": None}
    aggregate = (
        {"rule_id": "minimum", "kind": "min_total", "parameters": dict(params, min_total_krw=5000)}
        if pack_id == "dev_a"
        else {
            "rule_id": "maximum",
            "kind": "max_quantity",
            "parameters": dict(params, max_per_item=4),
        }
    )
    return RecoverySpec.model_validate_json(
        _json(
            {
                "schema_version": "1.0",
                "run_id": str(context.run_id),
                "domain": "food_ordering",
                "catalog_version": context.catalog.catalog_version,
                "evidence_bundle_sha256": context.bundle.bundle_sha256,
                "features": [
                    {"feature_id": name, "evidence_refs": [ref(2)]}
                    for name in ("catalog_view", "cart", "order_submit", "order_confirmation")
                ],
                "order_fields": [
                    {
                        "name": field,
                        "value_type": "local_time" if pack_id == "dev_a" else "integer",
                        "required": True,
                        "enum_values": None,
                        "max_length": None,
                        "evidence_refs": [ref(3)],
                    }
                ],
                "business_rules": [
                    {
                        "rule_id": "pickup_required" if pack_id == "dev_a" else "table_required",
                        "kind": "required_field",
                        "target_field": field,
                        "parameters": params,
                        "statement": "Hand-authored synthetic required-field declaration",
                        "evidence_refs": [ref(3)],
                    },
                    {
                        **aggregate,
                        "target_field": None,
                        "statement": "Hand-authored synthetic aggregate-rule declaration",
                        "evidence_refs": [ref(3)],
                    },
                ],
                "source_evidence_ids": [str(service.artifact_id)],
                "unknowns": [],
            }
        )
    )


def _plan(spec: RecoverySpec, pack_id: PackId) -> TestPlan:
    """Structural declarations only; these cases are not run or claimed to pass."""
    requirements = [feature.feature_id for feature in spec.features] + [
        rule.rule_id for rule in spec.business_rules
    ]
    fields = {
        "pickup_time": "12:30" if pack_id == "dev_a" else None,
        "table_number": 7 if pack_id == "dev_b" else None,
        "allergy_memo": None,
    }
    request = {
        "items": [{"product_id": "rice" if pack_id == "dev_a" else "coffee", "quantity": 1}],
        "customer_alias": TEST_CANARY,
        "fields": fields,
        "key_label": "synthetic_key",
    }
    rejected = dict(
        request, fields={"pickup_time": None, "table_number": None, "allergy_memo": None}
    )
    plan = TestPlan.model_validate_json(
        _json(
            {
                "schema_version": "1.0",
                "run_id": str(spec.run_id),
                "recovery_spec_sha256": contract_digest(spec),
                "cases": [
                    {
                        "case_id": case_id,
                        "requirement_ids": requirements,
                        "action": "order_submit",
                        "page_id": None,
                        "request": value,
                        "expected": {
                            "status": status,
                            "error_code": None if status == 201 else "REQUIRED_FIELD",
                            "contains_field_names": ["order_ref"] if status == 201 else [],
                            "order_count_delta": 1 if status == 201 else 0,
                        },
                    }
                    for case_id, value, status in (
                        ("synthetic_positive_declaration", request, 201),
                        ("synthetic_rejection_declaration", rejected, 422),
                    )
                ],
            }
        )
    )
    validate_test_plan_against_spec(plan, spec, contract_digest(spec))
    return plan


def _generated(spec: RecoverySpec) -> GenerationOutput:
    tripwire = 'raise RuntimeError("FAKE_SOURCE_MUST_NOT_EXECUTE")\n'
    note = "# Hand-authored FAKE placeholder; not model output or working business logic.\n"
    field = spec.order_fields[0].name
    files = {
        "generated/routes.py": tripwire
        + note
        + "def handle(request):\n"
        + "    return {'template_id': 'index', 'context': {'fixture': 'FAKE'}}\n",
        "generated/validation.py": tripwire
        + note
        + "def validate_order(order, catalog):\n"
        + "    return {'accepted': False, 'errors': [{'field': 'order', 'code': 'OFFLINE_FIXTURE'}]}\n",
        "generated/mapping.json": '{"index":"index.html","checkout":"checkout.html","confirmation":"confirmation.html"}',
        "generated/templates/index.html": "<p>FAKE hand-authored offline fixture</p>",
        "generated/templates/checkout.html": f'<p>FAKE offline fixture</p><input name="{field}">',
        "generated/templates/confirmation.html": "<p>FAKE: no actual order or receipt</p>",
        "generated/static/generated.css": "/* FAKE hand-authored fixture */ p { color: black; }",
    }
    return GenerationOutput.model_validate_json(
        _json(
            {
                "schema_version": "1.0",
                "run_id": str(spec.run_id),
                "recovery_spec_sha256": contract_digest(spec),
                "files": [{"path": path, "content_utf8": files[path]} for path in GENERATED_PATHS],
                "implemented_requirement_ids": [f.feature_id for f in spec.features]
                + [r.rule_id for r in spec.business_rules],
                "unresolved_requirement_ids": [],
            }
        )
    )


def prepare_fixture(
    root: Path,
    pack_id: PackId,
    now: datetime,
    *,
    scenario: Scenario = "valid",
) -> PreparedFixture:
    """Create an exclusive synthetic fixture tree suitable for the actual FAKE CLI."""
    if pack_id not in ("dev_a", "dev_b") or scenario not in (
        "valid",
        "invalid_quote",
        "retry_generator",
    ):
        raise ValueError("INVALID_SYNTHETIC_FIXTURE_PROFILE")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("AWARE_FIXTURE_CLOCK_REQUIRED")
    now = now.astimezone(UTC)
    # Reuse the exact safe archival verification and real collector used by the
    # local-inference entrypoint. That prepares evidence only, never responses.
    evidence_origin = generate_local.prepare_evidence(root, pack_id, now)
    original_root = _directory(generate_local.ROOT / "evidence" / pack_id)
    original = {
        name: _read(
            original_root, name, MAX_MANIFEST_BYTES if name == "manifest.json" else 1_048_576
        )
        for name in SOURCE_FILES
    }
    if {name: _sha(raw) for name, raw in original.items()} != evidence_origin[
        "original_file_hashes"
    ]:
        raise ValueError("ORIGINAL_FIXTURE_CHANGED_DURING_PREPARATION")
    registry, exchanges_dir = Path(evidence_origin["registry_root"]), root / "exchanges"
    exchanges_dir.mkdir()
    run_id, incident_id = UUID(evidence_origin["run_id"]), UUID(evidence_origin["incident_id"])
    context = load_context(
        registry, run_id, evidence_origin["bundle_sha256"], now=now, incident_id=incident_id
    )
    spec = _spec(context, pack_id)
    validate_spec(spec, context)
    paths: list[Path] = []

    def exchange(
        role: Role,
        value: dict[str, Any],
        *,
        feedback: str | None = None,
        error: str | None = None,
    ) -> None:
        request = build_request(
            role, context, spec if role != "planner" else None, feedback, model=FIXTURE_MODEL
        )
        reply = RoleReply(
            status="completed",
            content_utf8=_json(value).decode("utf-8"),
            response_id=None,
            reported_model=None,
            input_tokens=None,
            output_tokens=None,
            cached_tokens=None,
            latency_ms=0,
            error_code=None,
        )
        record = ModelCallRecord(
            call_id=uuid4(),
            run_id=run_id,
            role=role,
            mode=Mode.FAKE,
            provider_model_requested=FIXTURE_MODEL,
            provider_model_reported=None,
            prompt_version=request.prompt_version,
            prompt_sha256=request.request_sha256,
            input_artifact_hashes=request.input_artifact_hashes,
            response_id=None,
            status="error" if error else "completed",
            attempt=len(paths) + 1,
            input_tokens=None,
            output_tokens=None,
            cached_tokens=None,
            latency_ms=0,
            cost_usd=None,
            pricing_version=None,
            error_code=error,
        )
        item = RecordedExchange(request=request, reply=reply, record=record, recorded_at=now)
        path = exchanges_dir / f"{len(paths) + 1:02d}.json"
        _write(path, canonical_bytes(item))
        paths.append(path)

    if scenario == "invalid_quote":
        invalid = spec.model_dump(mode="json")
        invalid["features"][0]["evidence_refs"][0]["quote"] = "SYNTHETIC_QUOTE_NOT_IN_SOURCE"
        exchange("planner", invalid, error="EVIDENCE_QUOTE_MISMATCH")
        exchange(
            "planner", invalid, feedback="EVIDENCE_QUOTE_MISMATCH", error="EVIDENCE_QUOTE_MISMATCH"
        )
    else:
        exchange("planner", spec.model_dump(mode="json"))
        exchange("test_author", _plan(spec, pack_id).model_dump(mode="json"))
        generated = _generated(spec).model_dump(mode="json")
        if scenario == "retry_generator":
            invalid = json.loads(_json(generated))
            invalid["files"][0]["path"] = "../escape.py"
            exchange("generator", invalid, error="INVALID_OUTPUT_SCHEMA")
        exchange(
            "generator",
            generated,
            feedback="INVALID_OUTPUT_SCHEMA" if scenario == "retry_generator" else None,
        )

    unchanged = all(
        _read(original_root, name, MAX_MANIFEST_BYTES if name == "manifest.json" else 1_048_576)
        == raw
        for name, raw in original.items()
    )
    if not unchanged:
        raise ValueError("ORIGINAL_FIXTURE_CHANGED_DURING_PREPARATION")
    provenance_path = root / "provenance.json"
    _write(
        provenance_path,
        _json(
            {
                "schema_version": "phase4-offline-fixture-1",
                "origin": "hand_authored_synthetic",
                "model_generated": False,
                "real_service_snapshot": False,
                "research_result": False,
                "generated_response_fixture_used": True,
                "mode": "FAKE",
                "model": FIXTURE_MODEL,
                "pack_id": pack_id,
                "scenario": scenario,
                "run_id": str(run_id),
                "incident_id": str(incident_id),
                "fixture_created_at": now.isoformat(),
                "timestamp_meaning": "synthetic fixture creation; not live evidence reacquisition",
                "original_source": f"evidence/{pack_id}",
                "original_capture_metadata": {
                    "manifest_collected_at": evidence_origin["original_fixture_collected_at"],
                    "catalog_captured_at": evidence_origin["original_catalog_captured_at"],
                    "artifact_captured_at": evidence_origin["original_artifact_captured_at"],
                },
                "original_files": {
                    name: {"sha256": _sha(raw), "bytes": len(raw)} for name, raw in original.items()
                },
                "source_unchanged": unchanged,
                "bundle_sha256": context.bundle.bundle_sha256,
                "catalog_sha256": context.catalog.sha256,
                "exchange_count": len(paths),
                "test_plan_status": "hand-authored structural declarations; not executed",
                "source_status": "reject-all placeholder with import/execute tripwire; NOT_VERIFIED",
            }
        ),
    )
    return PreparedFixture(
        root,
        pack_id,
        scenario,
        run_id,
        incident_id,
        registry,
        context.bundle.bundle_sha256,
        tuple(paths),
        provenance_path,
    )
