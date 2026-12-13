"""Sampled detector counterexamples and bounded primary probes; no DB or live API."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from apps.control_plane.detector import IncidentDetector
from apps.control_plane.probes import PrimaryProber
from packages.contracts.models import ProbeCheck
from packages.contracts.ordering import load_catalog_json

pytestmark = pytest.mark.phase3
NOW = datetime(2026, 11, 16, tzinfo=UTC)
TOKEN = "phase3-synthetic-probe-gateway-capability"
ROOT = Path(__file__).resolve().parents[2]


def checks(ready: bool, catalog: bool = True) -> list[ProbeCheck]:
    return [
        ProbeCheck(probe="readiness", ok=ready, status=200 if ready else 503, latency_ms=1),
        ProbeCheck(probe="catalog", ok=catalog, status=200 if catalog else 503, latency_ms=2),
    ]


def test_transient_failure_does_not_confirm_and_recovery_needs_three_samples() -> None:
    detector = IncidentDetector()
    first = detector.observe(checks(False), NOW, 0)
    assert first.phase == "SUSPECTED" and first.signal is None
    for time in (2, 4):
        result = detector.observe(checks(True), NOW, time)
        assert result.signal is None and not result.primary_stable
    final = detector.observe(checks(True), NOW, 6)
    assert final.phase == "HEALTHY" and final.primary_stable
    assert detector.incident_id is None


def test_rapid_duplicate_samples_do_not_increment_or_reset_counters() -> None:
    detector = IncidentDetector()
    assert detector.observe(checks(False), NOW, 0).signal is None
    for time in (0, 0.1, 0.2, 1.9):
        assert detector.observe(checks(True), NOW, time).signal is None
    assert detector.observe(checks(False), NOW, 2).signal is None
    confirmed = detector.observe(checks(False), NOW, 4)
    assert confirmed.signal is not None and confirmed.signal.consecutive_failures == 3
    assert {probe.probe for probe in confirmed.signal.checks} == {"readiness", "catalog"}


def test_one_incident_identity_is_stable_until_three_successes_then_next_is_new() -> None:
    detector = IncidentDetector()
    for time in (0, 2):
        detector.observe(checks(False, False), NOW, time)
    confirmed = detector.observe(checks(False, False), NOW, 4)
    assert confirmed.signal is not None
    incident = confirmed.signal.incident_id
    assert detector.observe(checks(False), NOW, 6).signal is None
    assert detector.incident_id == incident
    assert detector.observe(checks(True), NOW, 8).phase == "RECOVERING"
    assert detector.observe(checks(False), NOW, 10).signal is None
    assert detector.incident_id == incident
    for time in (12, 14):
        assert not detector.observe(checks(True), NOW, time).primary_stable
    assert detector.observe(checks(True), NOW, 16).primary_stable
    for time in (18, 20):
        detector.observe(checks(False), NOW, time)
    next_incident = detector.observe(checks(False), NOW, 22)
    assert next_incident.signal is not None and next_incident.signal.incident_id != incident


def test_wall_clock_jumps_do_not_accelerate_or_stop_detection() -> None:
    detector = IncidentDetector()
    detector.observe(checks(False), NOW, 0)
    detector.observe(checks(False), NOW + timedelta(days=2), 2)
    confirmed = detector.observe(checks(False), NOW - timedelta(days=1), 4)
    assert confirmed.signal is not None
    assert confirmed.signal.detected_at == NOW - timedelta(days=1)


def test_restart_resets_counters_without_creating_a_confirmation() -> None:
    detector = IncidentDetector()
    for time in (0, 2):
        detector.observe(checks(False), NOW, time)
    restarted = IncidentDetector()
    sample = restarted.observe(checks(False), NOW, 4)
    assert sample.signal is None and sample.phase == "SUSPECTED" and not sample.primary_stable


@pytest.mark.parametrize(
    "bad_checks", [[], checks(False)[:1], [checks(False)[0], checks(False)[0]]]
)
def test_missing_or_duplicate_probes_do_not_mutate_detector(bad_checks: list[ProbeCheck]) -> None:
    detector = IncidentDetector()
    with pytest.raises(ValueError):
        detector.observe(bad_checks, NOW, 0)
    assert detector.observe(checks(False), NOW, 0).signal is None


def test_invalid_time_and_forged_boolean_are_rejected() -> None:
    detector = IncidentDetector()
    detector.observe(checks(False), NOW, 2)
    with pytest.raises(ValueError, match="backwards"):
        detector.observe(checks(False), NOW, 1)
    with pytest.raises(ValueError, match="timezone"):
        detector.observe(checks(False), NOW.replace(tzinfo=None), 4)
    for value in (float("nan"), float("inf"), -1, True):
        with pytest.raises(ValueError):
            detector.observe(checks(False), NOW, value)
    forged = ProbeCheck.model_construct(probe="readiness", ok="false", status=503, latency_ms=1)
    with pytest.raises(ValueError):
        detector.observe([forged, checks(True)[1]], NOW, 4)


@pytest.mark.parametrize(
    "options",
    [
        {"interval_seconds": 1.9},
        {"interval_seconds": float("nan")},
        {"interval_seconds": True},
        {"failure_threshold": 1},
        {"failure_threshold": 3.0},
        {"recovery_threshold": True},
    ],
)
def test_detector_configuration_cannot_weaken_minimum_thresholds(
    options: dict[str, object],
) -> None:
    with pytest.raises(ValueError):
        IncidentDetector(**options)  # type: ignore[arg-type]


def catalog_payload() -> dict[str, object]:
    catalog = load_catalog_json((ROOT / "evidence/dev_a/catalog.json").read_text(encoding="utf-8"))
    return catalog.model_dump(mode="json")


def test_primary_prober_records_both_authenticated_probes() -> None:
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer " + TOKEN
        assert request.url.host == "127.0.0.1"
        seen.append(request.url.path)
        body = (
            {"status": "ready", "phase": 2, "service": "primary"}
            if request.url.path == "/health/ready"
            else catalog_payload()
        )
        return httpx.Response(200, json=body)

    result = PrimaryProber(
        "http://127.0.0.1:18001", TOKEN, transport=httpx.MockTransport(handler)
    ).sample()
    assert seen == ["/health/ready", "/api/catalog"]
    assert all(probe.ok and probe.status == 200 for probe in result)


@pytest.mark.parametrize(
    "kind",
    ["redirect", "bad_hash", "missing_hash", "oversize", "compressed", "bad_json", "bad_status"],
)
def test_bad_catalog_probe_fails_without_skipping_readiness(kind: str) -> None:
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ready", "phase": 2, "service": "primary"})
        if kind == "redirect":
            return httpx.Response(307, headers={"location": "http://outside.invalid/"})
        if kind == "oversize":
            return httpx.Response(200, content=b"x" * 131_073)
        if kind == "compressed":
            return httpx.Response(
                200, content=b"not-compressed", headers={"content-encoding": "identity,gzip"}
            )
        if kind == "bad_json":
            return httpx.Response(200, content=b'{"catalog_version":"a","catalog_version":"b"}')
        if kind == "bad_status":
            return httpx.Response(999, content=b"")
        body = catalog_payload()
        if kind == "bad_hash":
            body["sha256"] = "0" * 64
        else:
            body.pop("sha256")
        return httpx.Response(200, json=body)

    result = PrimaryProber(
        "http://127.0.0.1:18001", TOKEN, transport=httpx.MockTransport(handler)
    ).sample()
    assert result[0].ok and not result[1].ok
    assert len(seen) == 2


@pytest.mark.parametrize(
    "payload",
    [
        {"status": "ready", "phase": 2.0, "service": "primary"},
        {"status": "alive", "phase": 2, "service": "primary"},
        {"status": "ready", "phase": 1, "service": "primary"},
    ],
)
def test_http_200_is_not_sufficient_for_primary_deep_ready(payload: dict[str, object]) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=payload if request.url.path == "/health/ready" else catalog_payload()
        )

    result = PrimaryProber(
        "http://127.0.0.1:18001", TOKEN, transport=httpx.MockTransport(handler)
    ).sample()
    assert not result[0].ok and result[1].ok


def test_each_stalled_probe_has_a_total_deadline_and_both_are_recorded() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    result = PrimaryProber(
        "http://127.0.0.1:18001", TOKEN, 0.01, transport=httpx.MockTransport(handler)
    ).sample()
    assert len(result) == 2 and all(not probe.ok and probe.status is None for probe in result)


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1:18001",
        "http://outside.invalid:80",
        "http://user:pass@127.0.0.1:18001",
        "http://127.0.0.1:18001/path",
        "http://127.0.0.1",
        "http://127.0.0.1:0",
    ],
)
def test_probe_destination_is_fixed_to_an_explicit_loopback_port(url: str) -> None:
    with pytest.raises(ValueError):
        PrimaryProber(url, TOKEN)
