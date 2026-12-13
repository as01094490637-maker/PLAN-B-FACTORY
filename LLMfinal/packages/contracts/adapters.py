"""Type-only role interfaces. No model client, tool access, calls, or orchestration."""

from typing import Protocol

from .models import CatalogSnapshot, EvidenceBundle, GenerationOutput, RecoverySpec, TestPlan


class RecoveryPlannerAdapter(Protocol):
    def plan(self, bundle: EvidenceBundle) -> RecoverySpec: ...


class IndependentTestAuthorAdapter(Protocol):
    def author(self, spec: RecoverySpec, catalog: CatalogSnapshot) -> TestPlan: ...


class CodeGeneratorAdapter(Protocol):
    def generate(self, spec: RecoverySpec, catalog: CatalogSnapshot) -> GenerationOutput: ...
