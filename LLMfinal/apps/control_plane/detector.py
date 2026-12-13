"""Pure sampled incident detection; never changes admission or the database fence."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from packages.contracts.models import IncidentSignal, ProbeCheck

DetectionPhase = Literal["HEALTHY", "SUSPECTED", "CONFIRMED", "RECOVERING"]


@dataclass(frozen=True)
class DetectorObservation:
    signal: IncidentSignal | None
    phase: DetectionPhase
    primary_stable: bool


class IncidentDetector:
    """Three spaced failed observations confirm one incident; recovery also needs three."""

    def __init__(
        self,
        interval_seconds: float = 2.0,
        failure_threshold: int = 3,
        recovery_threshold: int = 3,
    ) -> None:
        if (
            isinstance(interval_seconds, bool)
            or not isinstance(interval_seconds, (int, float))
            or not math.isfinite(interval_seconds)
            or not 2 <= interval_seconds <= 60
        ):
            raise ValueError("Sampling interval must be finite and between 2 and 60 seconds")
        if any(
            type(value) is not int or not 3 <= value <= 10
            for value in (failure_threshold, recovery_threshold)
        ):
            raise ValueError("Confirmation thresholds must be integers between 3 and 10")
        self.interval_seconds = interval_seconds
        self.failure_threshold = failure_threshold
        self.recovery_threshold = recovery_threshold
        self._last_seen: float | None = None
        self._last_accepted: float | None = None
        self._failures = 0
        self._successes = 0
        self._incident_id: UUID | None = None
        self._phase: DetectionPhase = "HEALTHY"
        self._primary_stable = False

    @property
    def incident_id(self) -> UUID | None:
        return self._incident_id

    def observe(
        self, checks: list[ProbeCheck], now: datetime, monotonic_time: float
    ) -> DetectorObservation:
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Observation wall time must be timezone-aware")
        if (
            isinstance(monotonic_time, bool)
            or not isinstance(monotonic_time, (int, float))
            or not math.isfinite(monotonic_time)
            or monotonic_time < 0
        ):
            raise ValueError("Monotonic time must be finite and nonnegative")
        if self._last_seen is not None and monotonic_time < self._last_seen:
            raise ValueError("Monotonic observation time moved backwards")
        if len(checks) != 2 or any(not isinstance(check, ProbeCheck) for check in checks):
            raise ValueError("Exactly the readiness and catalog probes are required")
        validated = [
            ProbeCheck(
                probe=check.probe, ok=check.ok, status=check.status, latency_ms=check.latency_ms
            )
            for check in checks
        ]
        if {check.probe for check in validated} != {"readiness", "catalog"}:
            raise ValueError("Probe names must be unique and complete")
        validated.sort(key=lambda check: check.probe != "readiness")
        self._last_seen = monotonic_time
        if (
            self._last_accepted is not None
            and monotonic_time - self._last_accepted < self.interval_seconds
        ):
            return DetectorObservation(None, self._phase, self._primary_stable)
        self._last_accepted = monotonic_time
        if all(check.ok for check in validated):
            self._failures = 0
            self._successes += 1
            self._primary_stable = self._successes >= self.recovery_threshold
            if self._primary_stable:
                self._phase = "HEALTHY"
                self._incident_id = None
            else:
                self._phase = "RECOVERING" if self._incident_id else "HEALTHY"
            return DetectorObservation(None, self._phase, self._primary_stable)
        self._successes = 0
        self._primary_stable = False
        self._failures += 1
        if self._incident_id is not None:
            self._phase = "CONFIRMED"
            return DetectorObservation(None, self._phase, False)
        if self._failures < self.failure_threshold:
            self._phase = "SUSPECTED"
            return DetectorObservation(None, self._phase, False)
        self._incident_id = uuid4()
        self._phase = "CONFIRMED"
        signal = IncidentSignal(
            incident_id=self._incident_id,
            service="primary",
            checks=validated,
            consecutive_failures=self._failures,
            confirmed=True,
            detected_at=now,
        )
        return DetectorObservation(signal, self._phase, False)
