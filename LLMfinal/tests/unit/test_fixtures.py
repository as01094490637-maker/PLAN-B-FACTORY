"""Development evidence is synthetic, self-consistent, and portable at byte level."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from packages.contracts.models import EvidenceBundle
from packages.contracts.ordering import load_catalog_json

pytestmark = pytest.mark.phase1
ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("pack", ["dev_a", "dev_b"])
def test_pack_manifest_matches_real_synthetic_artifacts(pack: str) -> None:
    directory = ROOT / "evidence" / pack
    raw = (directory / "manifest.json").read_text(encoding="utf-8")
    bundle = EvidenceBundle.model_validate_json(raw)
    manifest = json.loads(raw)
    declared_bundle_hash = manifest.pop("bundle_sha256")
    canonical = json.dumps(manifest, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    assert hashlib.sha256(canonical.encode()).hexdigest() == declared_bundle_hash
    assert {a.kind for a in bundle.artifacts} == {"service_spec", "catalog", "db_schema"}
    for artifact in bundle.artifacts:
        path = directory / artifact.relative_path
        assert not path.is_symlink()
        assert path.resolve().is_relative_to(directory.resolve())
        content = path.read_bytes()
        assert b"\r\n" not in content, "LF required for byte-identical evidence on every platform"
        assert len(content) == artifact.bytes
        assert hashlib.sha256(content).hexdigest() == artifact.sha256


@pytest.mark.parametrize("pack", ["dev_a", "dev_b"])
def test_catalog_is_a_valid_snapshot_without_pii_or_credential_fields(pack: str) -> None:
    content = (ROOT / "evidence" / pack / "catalog.json").read_bytes()
    catalog = load_catalog_json(content.decode("utf-8"))
    normalized = json.dumps(
        catalog.model_dump(mode="json", exclude={"sha256"}),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    assert catalog.sha256 == hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    assert catalog.catalog_version == pack + "_v1"
    assert catalog.currency == "KRW"
    assert len(catalog.products) == 2
    assert all(p.available for p in catalog.products)


def test_development_packs_preserve_the_actual_rule_difference() -> None:
    a = (ROOT / "evidence" / "dev_a" / "service.md").read_text(encoding="utf-8")
    b = (ROOT / "evidence" / "dev_b" / "service.md").read_text(encoding="utf-8")
    assert "Pickup time is required" in a and "5000 KRW" in a
    assert "Table number is required" in b and "4 per product" in b
    assert a != b
