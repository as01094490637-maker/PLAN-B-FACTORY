"""Fixed synthetic Phase 3 HTTP exercise inside verify_phase2's owned fixture."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import psycopg

from apps.control_plane.client import GatewayClient
from apps.control_plane.coordinator import RecoveryCoordinator
from apps.control_plane.detector import IncidentDetector
from apps.control_plane.evidence import verify_registered_bundle
from apps.control_plane.fence import FenceController
from apps.control_plane.probes import PrimaryProber
from packages.contracts.ordering import load_catalog_json
from scripts.verify_phase2 import service_environment, stop_process


def exercise(
    env: dict[str, str],
    output: Path,
    gateway_env: dict[str, str],
    restart_gateway: Callable[[Path | None], None],
    stop_database: Callable[[], None],
    check: Callable[[str, bool], None],
) -> None:
    root = Path(__file__).resolve().parents[1]
    registry = output / "evidence-registry"
    source = output / "synthetic-source"
    source.mkdir()
    # This is a new synthetic fixture snapshot, captured by actual reads before fault.
    # Original checked-in fixtures are immutable; their dates are never relabelled in place.
    captured = datetime.now(UTC).isoformat()
    with httpx.Client(trust_env=False, timeout=3) as primary:
        response = primary.get(
            "http://127.0.0.1:18001/api/catalog",
            headers={"Authorization": "Bearer " + env["PRIMARY_GATEWAY_TOKEN"]},
        )
        response.raise_for_status()
        observed = load_catalog_json(response.text)
    catalog = observed.model_dump(mode="json", exclude={"sha256"})
    catalog["captured_at"] = captured
    (source / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    for name in ("service.md", "schema.sql"):
        (source / name).write_bytes((root / "evidence/dev_a" / name).read_bytes())
    manifest = json.loads((root / "evidence/dev_a/manifest.json").read_text("utf-8"))
    manifest.update(bundle_id=str(uuid4()), incident_id=str(uuid4()), collected_at=captured)
    for artifact in manifest["artifacts"]:
        content = (source / artifact["relative_path"]).read_bytes()
        artifact.update(
            captured_at=captured, bytes=len(content), sha256=hashlib.sha256(content).hexdigest()
        )
    manifest.pop("bundle_sha256")
    manifest["bundle_sha256"] = hashlib.sha256(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    (source / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    check(
        "fresh_synthetic_snapshot_from_actual_reads",
        observed.catalog_version == catalog["catalog_version"],
    )
    controller_token = gateway_env["CONTROLLER_TOKEN"]
    operator_token = env["CONTROL_OPERATOR_TOKEN"]
    control_env = service_environment(gateway_env)
    control_env.update(
        {
            "CONTROL_SOURCE_ROOT": str(source),
            "EVIDENCE_REGISTRY_PATH": str(registry),
            "GATEWAY_BASE_URL": "http://127.0.0.1:18000",
            "CONTROL_FENCE_DSN": env["PBF_TEST_FENCE_DSN"],
            "CONTROL_OPERATOR_TOKEN": operator_token,
            "GATEWAY_TOKEN": gateway_env["GATEWAY_TOKEN"],
            "CONTROLLER_TOKEN": controller_token,
            "PRIMARY_FAULT_TOKEN": env["PRIMARY_FAULT_TOKEN"],
            "PRIMARY_BASE_URL": gateway_env["PRIMARY_BASE_URL"],
        }
    )
    check(
        "control_child_has_no_admin_or_model_environment",
        not any(
            name.startswith("PBF_TEST_")
            or name in {"PG_PASSWORD", "OPENAI_API_KEY", "FENCE_READ_DSN"}
            for name in control_env
        ),
    )
    log = (output / "control.log").open("wb")
    control: subprocess.Popen[bytes] | None = None

    def start_control() -> subprocess.Popen[bytes]:
        nonlocal control
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "apps.control_plane.app:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                "18002",
                "--workers",
                "1",
                "--no-proxy-headers",
            ],
            cwd=root,
            env=control_env,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        control = process
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Control startup failed; see local control.log")
            try:
                with httpx.Client(trust_env=False, timeout=1) as client:
                    if client.get("http://127.0.0.1:18002/health/live").status_code == 200:
                        return process
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        stop_process(process)
        raise RuntimeError("Control startup deadline exceeded")

    try:
        control = start_control()
        with httpx.Client(base_url="http://127.0.0.1:18002", trust_env=False, timeout=10) as client:
            auth = {"Authorization": "Bearer " + operator_token}

            def status() -> dict[str, object]:
                response = client.get("/admin/status", headers=auth)
                response.raise_for_status()
                value = response.json()
                if not isinstance(value, dict):
                    raise RuntimeError("Invalid control status")
                return value

            def wait_for(
                predicate: Callable[[dict[str, object]], bool], timeout: float = 25
            ) -> dict[str, object]:
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    value = status()
                    if predicate(value):
                        return value
                    time.sleep(0.2)
                raise AssertionError("Control condition timed out: " + str(status()))

            check("control_operator_auth_required", client.get("/admin/status").status_code == 401)
            gw = GatewayClient("http://127.0.0.1:18000", controller_token)
            check("control_startup_closes_gateway", gw.admission()["mode"] == "NONE")
            wait_for(lambda value: value.get("primary_stable") is True)
            with psycopg.connect(env["PBF_TEST_FENCE_DSN"]) as con:
                check(
                    "phase3_normal_fence_CAS",
                    con.execute(
                        "UPDATE service_write_fence SET mode='PRIMARY',epoch=3,updated_at=CURRENT_TIMESTAMP WHERE singleton=1 AND mode='NONE' AND epoch=2 RETURNING epoch"
                    ).fetchone()
                    == (3,),
                )
            admission = gw.admission()
            with httpx.Client(
                base_url="http://127.0.0.1:18000", trust_env=False, timeout=8
            ) as gateway:
                opened = gateway.post(
                    "/internal/admission",
                    headers={"Authorization": "Bearer " + controller_token},
                    json={
                        "mode": "PRIMARY",
                        "epoch": 3,
                        "expected_revision": admission["revision"],
                    },
                )
                check("phase3_normal_admission_explicitly_opened", opened.status_code == 200)

            def fault(scenario: str) -> None:
                response = client.post(
                    "/admin/incidents/simulate", headers=auth, json={"scenario": scenario}
                )
                check("fixed_fault_" + scenario, response.status_code == 200)

            fault("readiness_failure")
            wait_for(lambda value: value.get("phase") == "SUSPECTED")
            fault("clear")
            transient = wait_for(lambda value: value.get("phase") == "HEALTHY")
            check("one_failed_probe_round_no_incident", transient.get("active_run") is None)
            fault("readiness_failure")
            final = wait_for(
                lambda value: (
                    isinstance(value.get("active_run"), dict)
                    and value["active_run"].get("state") == "CONTEXT_READY"
                )
            )  # type: ignore[union-attr]
            active = final["active_run"]
            assert isinstance(active, dict)
            run_id, incident_id = UUID(str(active["run_id"])), UUID(str(active["incident_id"]))
            binding = active["artifact_binding"]
            assert isinstance(binding, dict)
            bundle_hash = str(binding["evidence_bundle_sha256"])
            check("real_outage_reaches_context_ready", active["state_revision"] == 1)
            check(
                "registered_evidence_rehashed_and_bound",
                verify_registered_bundle(registry, run_id, bundle_hash, incident_id),
            )
            check("gateway_remains_closed_after_context", gw.admission()["mode"] == "NONE")
            with psycopg.connect(env["PBF_TEST_FENCE_DSN"]) as con:
                check(
                    "actual_primary_fence_NONE",
                    con.execute(
                        "SELECT mode,epoch FROM service_write_fence WHERE singleton=1"
                    ).fetchone()
                    == ("NONE", 4),
                )
            events = gw.events(run_id)
            assert isinstance(events, list)
            check(
                "audit_has_incident_and_context_transition",
                any(isinstance(e, dict) and e.get("type") == "incident" for e in events)
                and any(
                    isinstance(e, dict) and e.get("type") == "state_transition" for e in events
                ),
            )
            time.sleep(2.1)
            check("sustained_outage_keeps_same_run", gw.active_run()["run_id"] == str(run_id))  # type: ignore[index]
            fault("clear")
            wait_for(lambda value: value.get("primary_stable") is True)
            check("stable_recovery_does_not_reopen", gw.admission()["mode"] == "NONE")
            registered = registry / str(run_id) / "service.md"
            registered.write_bytes(registered.read_bytes() + b"\nSynthetic tamper fixture\n")
            check(
                "registered_tamper_is_rejected",
                not verify_registered_bundle(registry, run_id, bundle_hash, incident_id),
            )
            stop_process(control)
            control = start_control()
            restarted = wait_for(
                lambda value: (
                    isinstance(value.get("active_run"), dict)
                    and value["active_run"].get("state") == "RECOVERY_REQUIRED"
                )
            )  # type: ignore[union-attr]
            check(
                "control_restart_preserves_run_and_closes",
                restarted["active_run"]["run_id"] == str(run_id)
                and gw.admission()["mode"] == "NONE",
            )  # type: ignore[index]
        stop_process(control)
        control = None
        # A fresh independent gateway journal tests fence-unavailable preparation.
        restart_gateway(output / "blocked-gateway.sqlite")
        stop_database()
        prober = PrimaryProber("http://127.0.0.1:18001", env["PRIMARY_GATEWAY_TOKEN"])
        detector = IncidentDetector()
        signal = None
        for index in range(3):
            observation = detector.observe(prober.sample(), datetime.now(UTC), time.monotonic())
            signal = observation.signal or signal
            if index < 2:
                time.sleep(2.05)
        assert signal is not None
        blocked = RecoveryCoordinator(
            GatewayClient("http://127.0.0.1:18000", controller_token),
            FenceController(env["PBF_TEST_FENCE_DSN"]),
            source,
            registry,
        ).handle_incident(signal)
        check("real_PG_unavailable_blocks_context", blocked["state"] == "RECOVERY_REQUIRED")
        check(
            "blocked_run_has_no_evidence_publication",
            not (registry / str(blocked["run_id"])).exists(),
        )
    finally:
        try:
            stop_process(control)
        finally:
            log.close()
