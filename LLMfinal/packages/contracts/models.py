"""Phase 1 wire contracts. Validation has no DB, filesystem, network, or execution effects."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, field_validator, model_validator

from .common import (
    Actor,
    Hash,
    Id,
    ImageDigest,
    LocalTime,
    Mode,
    Money,
    NonEmpty,
    NonNegative,
    Positive,
    Slug,
    StrictModel,
    Timestamp,
    canonical_bytes,
    nfc,
    safe_relative_path,
    utf8_size,
)
from .state import RecoveryState, TransitionContext

DynamicFieldName = Literal["pickup_time", "table_number", "allergy_memo"]
FeatureId = Literal["catalog_view", "cart", "order_submit", "order_confirmation"]
GENERATED_PATHS = (
    "generated/routes.py",
    "generated/validation.py",
    "generated/mapping.json",
    "generated/templates/index.html",
    "generated/templates/checkout.html",
    "generated/templates/confirmation.html",
    "generated/static/generated.css",
)
GeneratedPath = Literal[
    "generated/routes.py",
    "generated/validation.py",
    "generated/mapping.json",
    "generated/templates/index.html",
    "generated/templates/checkout.html",
    "generated/templates/confirmation.html",
    "generated/static/generated.css",
]
MediaType = Literal[
    "text/markdown", "text/plain", "application/json", "application/sql", "image/png"
]
CORE_RESPONSE_FIELDS = {
    "order_ref",
    "idempotency_key",
    "request_digest",
    "total_amount_krw",
    "status",
    "replayed",
    "product_id",
    "name",
    "price_krw",
    "available",
    "quantity",
}
ExpectedFieldName = Literal[
    "pickup_time",
    "table_number",
    "allergy_memo",
    "order_ref",
    "idempotency_key",
    "request_digest",
    "total_amount_krw",
    "status",
    "replayed",
    "product_id",
    "name",
    "price_krw",
    "available",
    "quantity",
]


class EvidenceArtifact(StrictModel):
    artifact_id: Id
    kind: Literal["service_spec", "catalog", "db_schema", "screen_sample", "log_sample"]
    relative_path: Annotated[str, Field(min_length=1, max_length=200)]
    media_type: MediaType
    sha256: Hash
    bytes: Annotated[int, Field(gt=0, le=1_048_576)]
    captured_at: Timestamp
    catalog_version: Slug | None
    trust: Literal["untrusted"]

    @field_validator("relative_path")
    @classmethod
    def safe_path(cls, value: str) -> str:
        safe_relative_path(value)
        if value.rsplit(".", 1)[-1] not in {"md", "txt", "json", "sql", "png"}:
            raise ValueError("unsupported artifact extension")
        return value

    @model_validator(mode="after")
    def compatible_media(self) -> Self:
        expected = {
            "md": "text/markdown",
            "txt": "text/plain",
            "json": "application/json",
            "sql": "application/sql",
            "png": "image/png",
        }
        if self.media_type != expected[self.relative_path.rsplit(".", 1)[-1]]:
            raise ValueError("artifact MIME type and extension differ")
        return self


class EvidenceBundle(StrictModel):
    schema_version: Literal["1.0"]
    incident_id: Id
    bundle_id: Id
    artifacts: Annotated[list[EvidenceArtifact], Field(min_length=3, max_length=20)]
    bundle_sha256: Hash
    collected_at: Timestamp

    @model_validator(mode="after")
    def complete_bundle(self) -> Self:
        if len({a.artifact_id for a in self.artifacts}) != len(self.artifacts):
            raise ValueError("duplicate artifact ID")
        if len({a.relative_path.casefold() for a in self.artifacts}) != len(self.artifacts):
            raise ValueError("duplicate or case-colliding artifact path")
        if not {"service_spec", "catalog", "db_schema"}.issubset({a.kind for a in self.artifacts}):
            raise ValueError("mandatory evidence missing")
        if sum(a.bytes for a in self.artifacts) > 5_242_880:
            raise ValueError("bundle exceeds 5 MiB")
        return self


class EvidenceRef(StrictModel):
    artifact_id: Id
    locator: Annotated[
        str, StringConstraints(pattern=r"^(?:lines:[1-9][0-9]*-[1-9][0-9]*|(?:/[^\x00]*)?)$")
    ]
    quote: Annotated[str, Field(min_length=1, max_length=240)]

    @field_validator("locator")
    @classmethod
    def ordered_lines(cls, value: str) -> str:
        if value.startswith("lines:"):
            start, end = map(int, value.removeprefix("lines:").split("-"))
            if start > end:
                raise ValueError("reversed evidence line range")
        return value


class Feature(StrictModel):
    feature_id: FeatureId
    evidence_refs: Annotated[list[EvidenceRef], Field(min_length=1, max_length=20)]


class OrderField(StrictModel):
    name: DynamicFieldName
    value_type: Literal["string", "integer", "enum", "local_time"]
    required: bool
    enum_values: Annotated[list[NonEmpty], Field(min_length=1, max_length=20)] | None
    max_length: Annotated[int, Field(gt=0, le=200)] | None
    evidence_refs: Annotated[list[EvidenceRef], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def enum_shape(self) -> Self:
        if (self.value_type == "enum") != (self.enum_values is not None):
            raise ValueError("enum_values is required only for enum fields")
        if self.enum_values is not None and len(set(self.enum_values)) != len(self.enum_values):
            raise ValueError("duplicate enum values")
        return self


class RuleParams(StrictModel):
    min_total_krw: Money | None
    max_per_item: Annotated[int, Field(ge=1, le=99)] | None
    time_start: LocalTime | None
    time_end: LocalTime | None


class BusinessRule(StrictModel):
    rule_id: Slug
    kind: Literal["required_field", "min_total", "max_quantity", "allowed_time_window"]
    target_field: DynamicFieldName | None
    parameters: RuleParams
    statement: Annotated[str, Field(min_length=1, max_length=500)]
    evidence_refs: Annotated[list[EvidenceRef], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def typed_rule_parameters(self) -> Self:
        p = self.parameters
        active = {key for key, value in p.model_dump().items() if value is not None}
        expected = {
            "required_field": set(),
            "min_total": {"min_total_krw"},
            "max_quantity": {"max_per_item"},
            "allowed_time_window": {"time_start", "time_end"},
        }
        if active != expected[self.kind]:
            raise ValueError("rule parameters do not match rule kind")
        if self.kind == "required_field" and self.target_field is None:
            raise ValueError("required_field needs a target field")
        if self.kind in {"min_total", "max_quantity"} and self.target_field is not None:
            raise ValueError("aggregate rules must not target a dynamic field")
        if self.kind == "allowed_time_window":
            if self.target_field != "pickup_time" or p.time_start is None or p.time_end is None:
                raise ValueError("time window requires pickup_time")
            if p.time_start >= p.time_end:
                raise ValueError("P0 time windows must be nonempty within one day")
        return self


class Unknown(StrictModel):
    subject: NonEmpty
    reason: NonEmpty
    severity: Literal["blocking", "nonblocking"]
    evidence_refs: Annotated[list[EvidenceRef], Field(max_length=20)]


class RecoverySpec(StrictModel):
    schema_version: Literal["1.0"]
    run_id: Id
    domain: Literal["food_ordering"]
    catalog_version: Slug
    evidence_bundle_sha256: Hash
    features: Annotated[list[Feature], Field(min_length=1, max_length=4)]
    order_fields: Annotated[list[OrderField], Field(max_length=3)]
    business_rules: Annotated[list[BusinessRule], Field(max_length=30)]
    source_evidence_ids: Annotated[list[Id], Field(min_length=1, max_length=20)]
    unknowns: Annotated[list[Unknown], Field(max_length=30)]

    @model_validator(mode="after")
    def consistent_requirements(self) -> Self:
        feature_ids = [f.feature_id for f in self.features]
        field_ids = [f.name for f in self.order_fields]
        rule_ids = [r.rule_id for r in self.business_rules]
        for identifiers in (feature_ids, field_ids, rule_ids, self.source_evidence_ids):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError("duplicate spec identifier")
        if set(feature_ids) & set(rule_ids):
            raise ValueError("feature and rule ID namespaces collide")
        refs = [ref for f in self.features for ref in f.evidence_refs]
        refs += [ref for f in self.order_fields for ref in f.evidence_refs]
        refs += [ref for r in self.business_rules for ref in r.evidence_refs]
        refs += [ref for u in self.unknowns for ref in u.evidence_refs]
        if not {ref.artifact_id for ref in refs}.issubset(set(self.source_evidence_ids)):
            raise ValueError("unlisted source evidence reference")
        if any(
            rule.target_field not in field_ids for rule in self.business_rules if rule.target_field
        ):
            raise ValueError("rule targets an undeclared field")
        return self


def validate_spec_against_bundle(spec: RecoverySpec, bundle: EvidenceBundle) -> None:
    """Cross-reference metadata only; source quotes still need collector/semantic verification."""
    if spec.evidence_bundle_sha256 != bundle.bundle_sha256:
        raise ValueError("evidence bundle hash mismatch")
    if not set(spec.source_evidence_ids).issubset({a.artifact_id for a in bundle.artifacts}):
        raise ValueError("unknown evidence ID")
    if any(a.catalog_version not in {None, spec.catalog_version} for a in bundle.artifacts):
        raise ValueError("catalog version mismatch")
    if any(u.severity == "blocking" for u in spec.unknowns):
        raise ValueError("blocking unknown prevents SPEC_READY")


class CatalogProduct(StrictModel):
    product_id: Slug
    name: Annotated[str, Field(min_length=1, max_length=100)]
    price_krw: Money
    available: bool


class CatalogSnapshot(StrictModel):
    catalog_version: Slug
    captured_at: Timestamp
    currency: Literal["KRW"]
    products: Annotated[list[CatalogProduct], Field(min_length=1, max_length=200)]
    sha256: Hash

    @field_validator("products")
    @classmethod
    def unique_products(cls, values: list[CatalogProduct]) -> list[CatalogProduct]:
        if len({p.product_id for p in values}) != len(values):
            raise ValueError("duplicate catalog product")
        return values


class OrderDynamicFields(StrictModel):
    pickup_time: LocalTime | None
    table_number: Annotated[int, Field(ge=1, le=999)] | None
    allergy_memo: Annotated[str, Field(max_length=200)] | None

    @field_validator("allergy_memo")
    @classmethod
    def normalize_memo(cls, value: str | None) -> str | None:
        return nfc(value) if value is not None else None


class OrderItem(StrictModel):
    product_id: Slug
    quantity: Annotated[int, Field(ge=1, le=99)]


class CanonicalOrderRequest(StrictModel):
    schema_version: Literal["1.0"]
    catalog_version: Slug
    items: Annotated[list[OrderItem], Field(min_length=1, max_length=20)]
    customer_alias: Annotated[str, Field(min_length=1, max_length=40)]
    fields: OrderDynamicFields

    @field_validator("items")
    @classmethod
    def canonical_items(cls, values: list[OrderItem]) -> list[OrderItem]:
        if len({item.product_id for item in values}) != len(values):
            raise ValueError("duplicate product in request")
        return sorted(values, key=lambda item: item.product_id)

    @field_validator("customer_alias")
    @classmethod
    def normalize_alias(cls, value: str) -> str:
        normalized = nfc(value)
        if not normalized.strip():
            raise ValueError("blank alias")
        return normalized


class PricedItem(StrictModel):
    product_id: Slug
    quantity: Annotated[int, Field(ge=1, le=99)]
    unit_price_krw: Money


class StoredOrder(StrictModel):
    order_ref: Id
    idempotency_key: Id
    request_digest: Hash
    order_digest: Hash
    catalog_version: Slug
    normalized_request: CanonicalOrderRequest
    priced_items: Annotated[list[PricedItem], Field(min_length=1, max_length=20)]
    total_amount_krw: Money
    created_at: Timestamp
    source: Literal["primary", "fallback"]
    incident_id: Id | None
    source_local_seq: Positive | None

    @model_validator(mode="after")
    def stored_shape(self) -> Self:
        if self.catalog_version != self.normalized_request.catalog_version:
            raise ValueError("stored catalog version mismatch")
        expected = {(i.product_id, i.quantity) for i in self.normalized_request.items}
        if len({i.product_id for i in self.priced_items}) != len(self.priced_items):
            raise ValueError("duplicate priced item")
        if {(i.product_id, i.quantity) for i in self.priced_items} != expected:
            raise ValueError("stored priced items differ from request")
        if sum(i.quantity * i.unit_price_krw for i in self.priced_items) != self.total_amount_krw:
            raise ValueError("stored total is inconsistent")
        if self.source == "fallback" and (
            self.incident_id is None or self.source_local_seq is None
        ):
            raise ValueError("fallback order requires source provenance")
        if self.source == "primary" and self.source_local_seq is not None:
            raise ValueError("primary order has no fallback sequence")
        return self


class OrderResponse(StrictModel):
    order_ref: Id
    idempotency_key: Id
    request_digest: Hash
    total_amount_krw: Money
    status: Literal["accepted"]
    replayed: bool


class ErrorResponse(StrictModel):
    code: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")]
    message: NonEmpty
    request_id: Id
    retryable: bool


class TestOrderItem(StrictModel):
    product_id: Slug
    quantity: Annotated[int, Field(ge=-1000, le=1000)]


class TestRequest(StrictModel):
    items: Annotated[list[TestOrderItem], Field(max_length=21)]
    customer_alias: Annotated[str, Field(max_length=41)]
    fields: OrderDynamicFields
    key_label: Slug


class ExpectedResponse(StrictModel):
    status: Annotated[int, Field(ge=100, le=599)]
    error_code: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")] | None
    contains_field_names: Annotated[list[ExpectedFieldName], Field(max_length=14)]
    order_count_delta: Annotated[int, Field(ge=0, le=1)] | None


class TestCase(StrictModel):
    case_id: Slug
    requirement_ids: Annotated[list[Slug], Field(min_length=1, max_length=34)]
    action: Literal["catalog_get", "page_get", "order_submit", "order_get"]
    page_id: Slug | None
    request: TestRequest | None
    expected: ExpectedResponse

    @model_validator(mode="after")
    def action_shape(self) -> Self:
        if len(set(self.requirement_ids)) != len(self.requirement_ids):
            raise ValueError("duplicate requirement ID")
        if self.action == "page_get":
            if self.page_id is None or self.request is not None:
                raise ValueError("page_get requires only a page ID")
        elif self.action in {"order_submit", "order_get"}:
            if self.request is None or self.page_id is not None:
                raise ValueError("order actions require fixture request/key_label")
        elif self.request is not None or self.page_id is not None:
            raise ValueError("catalog_get takes no request or page")
        return self


class TestPlan(StrictModel):
    schema_version: Literal["1.0"]
    run_id: Id
    recovery_spec_sha256: Hash
    cases: Annotated[list[TestCase], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def bounded_cases(self) -> Self:
        if len({case.case_id for case in self.cases}) != len(self.cases):
            raise ValueError("duplicate case ID")
        if len(canonical_bytes(self)) > 131_072:
            raise ValueError("TestPlan exceeds 128 KiB")
        return self


def validate_test_plan_against_spec(plan: TestPlan, spec: RecoverySpec, spec_sha256: str) -> None:
    """Validate declared coverage and representable empty-fixture expectations.

    Every feature needs a positive case; every business rule needs both signs.
    Read-only features must not acquire fictional failure cases just to satisfy
    coverage. Fixed security/API tests and actual behavior remain separate gates.
    """
    if plan.run_id != spec.run_id or plan.recovery_spec_sha256 != spec_sha256:
        raise ValueError("TestPlan binding mismatch")
    features = {feature.feature_id for feature in spec.features}
    rules = {rule.rule_id for rule in spec.business_rules}
    required = features | rules
    covered: set[str] = set()
    rejected: set[str] = set()
    allowed_fields = {field.name for field in spec.order_fields} | CORE_RESPONSE_FIELDS
    for case in plan.cases:
        refs = set(case.requirement_ids)
        if not refs.issubset(required) or not set(case.expected.contains_field_names).issubset(
            allowed_fields
        ):
            raise ValueError("unknown requirement or field in test plan")
        expected = case.expected
        if case.action == "catalog_get":
            if (
                expected.status != 200
                or expected.error_code is not None
                or expected.order_count_delta != 0
            ):
                raise ValueError("catalog_get expected response is impossible in the fixture")
        elif case.action == "page_get":
            status = 200 if case.page_id in {"index", "checkout", "confirmation"} else 404
            if expected.status != status:
                raise ValueError("page_get expected status is impossible in the fixture")
        elif case.action == "order_get":
            if expected.status != 404:
                raise ValueError("order_get requires an empty-fixture not-found expectation")
        elif expected.status not in {201, 422}:
            raise ValueError("order_submit expected status must be 201 or 422")
        if (expected.status < 400 and expected.error_code is not None) or (
            expected.status >= 400 and expected.error_code is None
        ):
            raise ValueError("test expected status and error code disagree")
        if case.expected.status < 400:
            covered.update(refs)
        else:
            rejected.update(refs)
    if not required.issubset(covered):
        raise ValueError("positive requirement coverage missing")
    if not rules.issubset(rejected):
        raise ValueError("requirement rejection/boundary coverage missing")


class GeneratedFile(StrictModel):
    path: GeneratedPath
    content_utf8: str

    @field_validator("content_utf8")
    @classmethod
    def bounded_content(cls, value: str) -> str:
        if utf8_size(value) > 65_536 or "\x00" in value:
            raise ValueError("generated file must be bounded UTF-8 text")
        return value


class GenerationOutput(StrictModel):
    schema_version: Literal["1.0"]
    run_id: Id
    recovery_spec_sha256: Hash
    files: Annotated[list[GeneratedFile], Field(min_length=7, max_length=7)]
    implemented_requirement_ids: Annotated[list[Slug], Field(min_length=1, max_length=34)]
    unresolved_requirement_ids: Annotated[list[Slug], Field(max_length=34)]

    @model_validator(mode="after")
    def allowlisted_tree(self) -> Self:
        if {file.path for file in self.files} != set(GENERATED_PATHS):
            raise ValueError("exact generated file allowlist required")
        if sum(utf8_size(file.content_utf8) for file in self.files) > 262_144:
            raise ValueError("candidate exceeds 256 KiB")
        if len(set(self.implemented_requirement_ids)) != len(self.implemented_requirement_ids):
            raise ValueError("duplicate implemented requirement")
        if len(set(self.unresolved_requirement_ids)) != len(self.unresolved_requirement_ids):
            raise ValueError("duplicate unresolved requirement")
        if set(self.implemented_requirement_ids) & set(self.unresolved_requirement_ids):
            raise ValueError("requirement cannot be both implemented and unresolved")
        return self


class ManifestFile(StrictModel):
    path: GeneratedPath
    sha256: Hash
    bytes: Annotated[int, Field(ge=0, le=65_536)]


class GenerationManifest(StrictModel):
    candidate_id: Id
    run_id: Id
    attempt: Annotated[int, Field(ge=1, le=2)]
    spec_sha256: Hash
    files: Annotated[list[ManifestFile], Field(min_length=7, max_length=7)]
    candidate_sha256: Hash
    runtime_image_digest: ImageDigest
    runtime_interface_version: Literal["1.0"]
    catalog_sha256: Hash
    created_at: Timestamp
    mode: Mode
    model_call_id: Id

    @model_validator(mode="after")
    def manifest_tree(self) -> Self:
        if {file.path for file in self.files} != set(GENERATED_PATHS):
            raise ValueError("manifest file allowlist mismatch")
        if sum(file.bytes for file in self.files) > 262_144:
            raise ValueError("manifest candidate too large")
        return self


class WorkerRequest(StrictModel):
    schema_version: Literal["1.0"]
    request_id: Id
    candidate_id: Id
    operation: Literal["render_page", "validate_order"]
    method: Literal["GET", "POST"]
    page_id: Slug | None
    order: CanonicalOrderRequest | None
    catalog: CatalogSnapshot
    spec_sha256: Hash

    @model_validator(mode="after")
    def bounded_operation(self) -> Self:
        if self.operation == "render_page":
            if self.method != "GET" or self.page_id is None or self.order is not None:
                raise ValueError("render_page must be a GET with only page_id")
        elif self.method != "POST" or self.order is None or self.page_id is not None:
            raise ValueError("validate_order must be a POST with only order")
        if self.order is not None and self.order.catalog_version != self.catalog.catalog_version:
            raise ValueError("worker catalog version mismatch")
        if len(canonical_bytes(self)) > 131_072:
            raise ValueError("worker input exceeds 128 KiB")
        return self


class ValidationIssue(StrictModel):
    field: Annotated[str, Field(min_length=1, max_length=80)]
    code: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")]


class WorkerResponse(StrictModel):
    schema_version: Literal["1.0"]
    request_id: Id
    outcome: Literal["ok", "invalid"]
    html: str | None
    accepted: bool | None
    errors: Annotated[list[ValidationIssue], Field(max_length=50)]
    implemented_route: (
        Annotated[str, StringConstraints(pattern=r"^/fallback/[a-z][a-z0-9_]{0,47}$")] | None
    )

    @model_validator(mode="after")
    def exclusive_response(self) -> Self:
        if self.outcome == "invalid":
            if self.accepted is not False or not self.errors or self.html is not None:
                raise ValueError("invalid response must reject with bounded errors")
        elif self.errors:
            raise ValueError("successful response cannot contain errors")
        elif self.html is not None:
            if self.accepted is not None or self.implemented_route is None:
                raise ValueError("page response cannot claim order acceptance")
        elif self.accepted is not True or self.implemented_route is not None:
            raise ValueError("validation response must explicitly accept")
        if len(canonical_bytes(self)) > 262_144:
            raise ValueError("worker output exceeds 256 KiB")
        return self


class SecurityCheck(StrictModel):
    check_id: Slug
    status: Literal["pass", "fail", "error"]
    file: GeneratedPath | None
    line: Positive | None
    reason: NonEmpty


class SecurityReport(StrictModel):
    candidate_id: Id
    candidate_sha256: Hash
    policy_version: NonEmpty
    policy_sha256: Hash
    checks: Annotated[list[SecurityCheck], Field(min_length=1, max_length=200)]
    fatal_count: NonNegative
    scanned_at: Timestamp

    @model_validator(mode="after")
    def check_totals(self) -> Self:
        if len({c.check_id for c in self.checks}) != len(self.checks):
            raise ValueError("duplicate security check")
        if self.fatal_count != sum(c.status != "pass" for c in self.checks):
            raise ValueError("security fatal count does not match failures/errors")
        return self


class TestCounts(StrictModel):
    required: Positive
    executed: NonNegative
    passed: NonNegative
    failed: NonNegative
    skipped: NonNegative

    @model_validator(mode="after")
    def counts_add_up(self) -> Self:
        if (
            self.executed != self.passed + self.failed + self.skipped
            or self.executed > self.required
        ):
            raise ValueError("test counts are inconsistent")
        return self

    def complete(self) -> bool:
        return self.required == self.executed == self.passed and self.failed == self.skipped == 0


class ArtifactBinding(StrictModel):
    spec_sha256: Hash
    candidate_sha256: Hash
    test_plan_sha256: Hash
    oracle_version: NonEmpty
    oracle_sha256: Hash
    runtime_image_digest: ImageDigest
    catalog_sha256: Hash
    policy_sha256: Hash
    contract_version: Literal["1.0"]


class VerificationReport(StrictModel):
    report_id: Id
    run_id: Id
    candidate_id: Id
    artifact_binding: ArtifactBinding
    security_report_sha256: Hash
    fixed_tests: TestCounts
    authored_tests: TestCounts
    oracle_tests: TestCounts
    timeout: bool
    sandbox_profile_sha256: Hash
    started_at: Timestamp
    completed_at: Timestamp
    eligible: bool

    @model_validator(mode="after")
    def eligibility_is_not_a_bypass(self) -> Self:
        if self.completed_at < self.started_at:
            raise ValueError("verification completion precedes start")
        if self.eligible and (
            self.timeout
            or not all(
                c.complete() for c in (self.fixed_tests, self.authored_tests, self.oracle_tests)
            )
        ):
            raise ValueError("eligible cannot override incomplete or failed tests")
        return self


class SyncEvent(StrictModel):
    event_id: Id
    source_local_seq: Positive
    fallback_order_ref: Id
    idempotency_key: Id
    request_digest: Hash
    order_digest: Hash
    stored_order: StoredOrder

    @model_validator(mode="after")
    def matches_order(self) -> Self:
        order = self.stored_order
        if order.source != "fallback" or (
            self.source_local_seq,
            self.fallback_order_ref,
            self.idempotency_key,
            self.request_digest,
            self.order_digest,
        ) != (
            order.source_local_seq,
            order.order_ref,
            order.idempotency_key,
            order.request_digest,
            order.order_digest,
        ):
            raise ValueError("sync envelope and source order binding differ")
        return self


class SyncBatch(StrictModel):
    schema_version: Literal["1.0"]
    run_id: Id
    incident_id: Id
    epoch: NonNegative
    frozen_hwm: NonNegative
    frozen_source_sha256: Hash
    events: Annotated[list[SyncEvent], Field(min_length=1, max_length=50)]

    @model_validator(mode="after")
    def frozen_scope(self) -> Self:
        for identifiers in (
            [e.event_id for e in self.events],
            [e.idempotency_key for e in self.events],
            [e.source_local_seq for e in self.events],
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError("duplicate sync event/key/sequence")
        if any(e.source_local_seq > self.frozen_hwm for e in self.events):
            raise ValueError("sync event exceeds frozen high-water mark")
        if any(e.stored_order.incident_id != self.incident_id for e in self.events):
            raise ValueError("sync event belongs to a different incident")
        return self


class SyncReceipt(StrictModel):
    event_id: Id
    receipt_id: Id
    primary_order_ref: Id
    idempotency_key: Id
    request_digest: Hash
    order_digest: Hash
    outcome: Literal["created", "already_present"]


class IntentResolution(StrictModel):
    idempotency_key: Id
    request_digest: Hash
    outcome: Literal["COMMITTED", "ABSENT", "CONFLICT"]
    primary_order_ref: Id | None
    order_digest: Hash | None

    @model_validator(mode="after")
    def outcome_shape(self) -> Self:
        if self.outcome == "COMMITTED" and (
            self.primary_order_ref is None or self.order_digest is None
        ):
            raise ValueError("committed resolution requires original identity/digest")
        if self.outcome == "ABSENT" and (
            self.primary_order_ref is not None or self.order_digest is not None
        ):
            raise ValueError("absent resolution cannot invent an order")
        return self


class ReconciliationReport(StrictModel):
    run_id: Id
    epoch: NonNegative
    frozen_hwm: NonNegative
    source_sha256: Hash
    source_count: NonNegative
    receipt_count: NonNegative
    target_matched_count: NonNegative
    missing_keys: Annotated[list[Id], Field(max_length=10000)]
    unexpected_receipt_keys: Annotated[list[Id], Field(max_length=10000)]
    duplicate_keys: Annotated[list[Id], Field(max_length=10000)]
    request_digest_mismatches: Annotated[list[Id], Field(max_length=10000)]
    order_digest_mismatches: Annotated[list[Id], Field(max_length=10000)]
    orphan_outbox_refs: Annotated[list[Id], Field(max_length=10000)]
    missing_outbox_refs: Annotated[list[Id], Field(max_length=10000)]
    unresolved_unknown_primary_keys: Annotated[list[Id], Field(max_length=10000)]
    unacknowledged_committed_count: NonNegative
    client_ack_missing_keys: Annotated[list[Id], Field(max_length=10000)] | None
    exact: bool
    report_sha256: Hash
    checked_at: Timestamp

    @model_validator(mode="after")
    def exact_requires_evidence(self) -> Self:
        mismatches = (
            self.missing_keys,
            self.unexpected_receipt_keys,
            self.duplicate_keys,
            self.request_digest_mismatches,
            self.order_digest_mismatches,
            self.orphan_outbox_refs,
            self.missing_outbox_refs,
            self.unresolved_unknown_primary_keys,
        )
        if self.unacknowledged_committed_count > self.source_count:
            raise ValueError("unacknowledged count exceeds committed source")
        if self.exact and (
            any(mismatches)
            or not self.source_count == self.receipt_count == self.target_matched_count
        ):
            raise ValueError("exact cannot override missing, conflicting, or unresolved data")
        return self


class ApprovalRequest(StrictModel):
    approval_id: Id
    action: Literal["ACTIVATE", "FALLBACK_RETURN"]
    run_id: Id
    expected_revision: NonNegative
    epoch: NonNegative
    artifact_binding: ArtifactBinding
    verification_report_sha256: Hash
    reconciliation_report_sha256: Hash | None
    frozen_hwm: NonNegative | None
    expires_at: Timestamp

    @model_validator(mode="after")
    def action_binding(self) -> Self:
        if self.action == "ACTIVATE":
            if self.reconciliation_report_sha256 is not None or self.frozen_hwm is not None:
                raise ValueError("activation approval must not claim a future reconciliation")
        elif self.reconciliation_report_sha256 is None or self.frozen_hwm is None:
            raise ValueError("return approval requires a known frozen HWM and reconciliation")
        return self


class ProbeCheck(StrictModel):
    probe: Literal["readiness", "catalog"]
    ok: bool
    status: Annotated[int, Field(ge=100, le=599)] | None
    latency_ms: NonNegative


class IncidentSignal(StrictModel):
    incident_id: Id
    service: Literal["primary"]
    checks: Annotated[list[ProbeCheck], Field(min_length=1, max_length=2)]
    consecutive_failures: NonNegative
    confirmed: bool
    detected_at: Timestamp

    @model_validator(mode="after")
    def confirmation_threshold(self) -> Self:
        if len({c.probe for c in self.checks}) != len(self.checks):
            raise ValueError("duplicate probe")
        if self.confirmed and (
            {c.probe for c in self.checks} != {"readiness", "catalog"}
            or self.consecutive_failures < 3
            or all(c.ok for c in self.checks)
        ):
            raise ValueError("confirmed incident lacks persistent failure evidence")
        return self


class ModelCallRecord(StrictModel):
    call_id: Id
    run_id: Id
    role: Literal["planner", "test_author", "generator"]
    mode: Mode
    provider_model_requested: NonEmpty
    provider_model_reported: NonEmpty | None
    prompt_version: NonEmpty
    prompt_sha256: Hash
    input_artifact_hashes: Annotated[list[Hash], Field(max_length=30)]
    response_id: NonEmpty | None
    status: Literal["completed", "refused", "incomplete", "error", "timeout"]
    attempt: Annotated[int, Field(ge=1, le=6)]
    input_tokens: NonNegative | None
    output_tokens: NonNegative | None
    cached_tokens: NonNegative | None
    latency_ms: NonNegative
    cost_usd: Annotated[float, Field(ge=0)] | None
    pricing_version: NonEmpty | None
    error_code: NonEmpty | None

    @model_validator(mode="after")
    def measurable_usage(self) -> Self:
        if self.cached_tokens is not None and (
            self.input_tokens is None or self.cached_tokens > self.input_tokens
        ):
            raise ValueError("cached tokens exceed known input tokens")
        if self.cost_usd is not None and self.pricing_version is None:
            raise ValueError("known model cost requires a pricing version")
        return self


class StateEventPayload(StrictModel):
    kind: Literal["state_transition"]
    previous: RecoveryState
    next: RecoveryState
    reason: NonEmpty
    artifact_sha256: Hash | None


class IncidentEventPayload(StrictModel):
    kind: Literal["incident"]
    signal: IncidentSignal


class ArtifactEventPayload(StrictModel):
    kind: Literal["artifact"]
    artifact_type: Literal[
        "evidence", "spec", "test_plan", "candidate", "verification", "reconciliation"
    ]
    sha256: Hash
    candidate_id: Id | None


class ApprovalEventPayload(StrictModel):
    kind: Literal["approval"]
    approval_id: Id
    action: Literal["ACTIVATE", "FALLBACK_RETURN"]
    operator_id: Slug


class FailureEventPayload(StrictModel):
    kind: Literal["failure"]
    code: NonEmpty
    reason: NonEmpty
    retryable: bool


class StageEventPayload(StrictModel):
    kind: Literal["stage"]
    stage: Literal[
        "outage_injected",
        "incident_confirmed",
        "primary_fence_closed",
        "evidence_ready",
        "generation_requested",
        "planner_started",
        "planner_completed",
        "test_author_started",
        "test_author_completed",
        "generator_started",
        "generator_completed",
        "candidate_verified",
        "activation_approval_requested",
        "activation_approval_granted",
        "fallback_admission_opened",
        "first_probe_order_committed",
        "primary_readiness_stable",
        "failback_prepared",
        "fallback_drained",
        "primary_intents_resolved",
        "sync_started",
        "sync_completed",
        "reconciliation_completed",
        "failback_approval_requested",
        "failback_approval_granted",
        "primary_admission_opened",
    ]
    job_id: Id | None
    candidate_id: Id | None
    model_call_id: Id | None
    duration_ms: NonNegative | None


EventPayload = Annotated[
    StateEventPayload
    | IncidentEventPayload
    | ArtifactEventPayload
    | ApprovalEventPayload
    | FailureEventPayload
    | StageEventPayload,
    Field(discriminator="kind"),
]


class EventEnvelope(StrictModel):
    schema_version: Literal["1.0"]
    event_id: Id
    run_id: Id | None
    incident_id: Id | None
    event_type: Literal["state_transition", "incident", "artifact", "approval", "failure", "stage"]
    actor: Actor
    timestamp: Timestamp
    boot_id: Id
    monotonic_ns: NonNegative
    sequence: Positive
    payload: EventPayload
    prev_hash: Hash
    event_hash: Hash

    @model_validator(mode="after")
    def event_shape(self) -> Self:
        if self.event_type != self.payload.kind:
            raise ValueError("event_type and typed payload differ")
        if self.event_type in {"state_transition", "artifact", "approval"} and self.run_id is None:
            raise ValueError("run event requires run_id")
        if (
            isinstance(self.payload, IncidentEventPayload)
            and self.incident_id != self.payload.signal.incident_id
        ):
            raise ValueError("incident event identity mismatch")
        return self


class CreateRunPayload(StrictModel):
    incident: IncidentSignal
    epoch: NonNegative


class TransitionPayload(StrictModel):
    current: RecoveryState
    target: RecoveryState
    reason: NonEmpty
    observed_effect_sha256: Hash


class RecordApprovalPayload(StrictModel):
    approval: ApprovalRequest
    operator_id: Slug


class ConsumeApprovalPayload(StrictModel):
    approval_id: Id
    operator_id: Slug


class FreezeForSyncPayload(StrictModel):
    epoch: NonNegative


class MarkSyncedPayload(StrictModel):
    receipt: SyncReceipt


class AppendEventPayload(StrictModel):
    event: EventEnvelope


class WorkflowCommand(StrictModel):
    command_id: Id
    expected_revision: NonNegative
    run_id: Id | None
    kind: Literal[
        "create_run",
        "transition",
        "record_approval",
        "consume_approval",
        "freeze_for_sync",
        "mark_synced",
        "append_event",
    ]
    payload: (
        CreateRunPayload
        | TransitionPayload
        | RecordApprovalPayload
        | ConsumeApprovalPayload
        | FreezeForSyncPayload
        | MarkSyncedPayload
        | AppendEventPayload
    )

    @model_validator(mode="after")
    def typed_command(self) -> Self:
        expected = {
            "create_run": CreateRunPayload,
            "transition": TransitionPayload,
            "record_approval": RecordApprovalPayload,
            "consume_approval": ConsumeApprovalPayload,
            "freeze_for_sync": FreezeForSyncPayload,
            "mark_synced": MarkSyncedPayload,
            "append_event": AppendEventPayload,
        }
        if not isinstance(self.payload, expected[self.kind]):
            raise ValueError("workflow command kind/payload mismatch")
        if isinstance(self.payload, CreateRunPayload) and (
            self.run_id is not None or not self.payload.incident.confirmed
        ):
            raise ValueError(
                "create_run requires a confirmed incident and a server-assigned run ID"
            )
        if self.kind != "create_run" and self.run_id is None:
            raise ValueError("existing-run command requires run_id")
        if (
            isinstance(self.payload, RecordApprovalPayload)
            and self.payload.approval.run_id != self.run_id
        ):
            raise ValueError("approval belongs to a different run")
        if (
            isinstance(self.payload, RecordApprovalPayload)
            and self.payload.approval.expected_revision != self.expected_revision
        ):
            raise ValueError("approval revision differs from command revision")
        if (
            isinstance(self.payload, AppendEventPayload)
            and self.payload.event.run_id != self.run_id
        ):
            raise ValueError("event belongs to a different run")
        return self


class MetricTiming(StrictModel):
    name: Literal[
        "detection", "generation", "human_wait", "activation", "restore", "sync", "failback"
    ]
    duration_ms: NonNegative | None


class SecurityFixtureResult(StrictModel):
    fixture_id: Slug
    expected_blocked: bool
    observed: Literal["blocked", "accepted", "error", "not_run"]


class EvaluationReport(StrictModel):
    run_id: Id
    mode: Mode
    protocol_version: NonEmpty
    pack_id: NonEmpty
    condition: Literal["S0", "S1", "G"]
    success: bool
    failure_stage: NonEmpty | None
    timings: Annotated[list[MetricTiming], Field(max_length=7)]
    feature_passed: NonNegative
    feature_required: Positive
    generation_attempts: Annotated[int, Field(ge=0, le=2)]
    orders_committed: NonNegative
    orders_client_acked: NonNegative | None
    reconciliation_report_hash: Hash | None
    security_fixture_results: Annotated[list[SecurityFixtureResult], Field(max_length=200)]
    model_call_ids: Annotated[list[Id], Field(max_length=6)]
    cost_usd: Annotated[float, Field(ge=0)] | None
    source_commit: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
    machine_profile_hash: Hash

    @model_validator(mode="after")
    def consistent_metrics(self) -> Self:
        if self.feature_passed > self.feature_required:
            raise ValueError("passed features exceed required features")
        if (
            self.orders_client_acked is not None
            and self.orders_client_acked > self.orders_committed
        ):
            raise ValueError("client ACK count exceeds committed source")
        if len({t.name for t in self.timings}) != len(self.timings):
            raise ValueError("duplicate timing metric")
        if self.success and (
            self.failure_stage is not None or self.reconciliation_report_hash is None
        ):
            raise ValueError("success requires reconciled evidence without a failure stage")
        if self.success and self.feature_passed != self.feature_required:
            raise ValueError("success cannot hide missing required features")
        if self.condition in {"S0", "S1"} and (self.generation_attempts or self.model_call_ids):
            raise ValueError("deterministic baselines cannot claim model generation")
        return self


class DevFaultRequest(StrictModel):
    """Authenticated opt-in development fault, never a shell command."""

    scenario: Literal["readiness_failure", "clear"]


class AdmissionRequest(StrictModel):
    """Phase 2 controller command; FALLBACK is deliberately unavailable."""

    expected_revision: NonNegative
    epoch: NonNegative
    mode: Literal["PRIMARY", "NONE"]


ALL_MODELS: dict[str, type[StrictModel]] = {
    name: value
    for name, value in list(globals().items())
    if isinstance(value, type) and issubclass(value, StrictModel) and value.__module__ == __name__
}
ALL_MODELS["TransitionContext"] = TransitionContext
