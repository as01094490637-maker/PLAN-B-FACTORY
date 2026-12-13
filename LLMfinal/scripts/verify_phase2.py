"""Verify trusted Phase 2 using a fresh local disposable Docker project."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[1]


def service_environment(parent: dict[str, str]) -> dict[str, str]:
    allowed = {
        "SYSTEMROOT",
        "WINDIR",
        "PATH",
        "PATHEXT",
        "COMSPEC",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "PROGRAMDATA",
        "LANG",
        "LC_ALL",
        "TZ",
        "VIRTUAL_ENV",
    }
    child = {key: value for key, value in parent.items() if key.upper() in allowed}
    child.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
    return child


def stop_process(process: subprocess.Popen[bytes] | None) -> None:
    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def main(*, phase3: bool = False) -> int:
    project = ("phase3-gate-" if phase3 else "phase2-gate-") + uuid4().hex[:12]
    output = ROOT / "tmp" / project
    output.mkdir(parents=True)
    cli = shutil.which("docker")
    if cli is None and os.name == "nt":
        cli = str(
            Path(os.environ["LOCALAPPDATA"]) / "Programs/DockerDesktop/resources/bin/docker.exe"
        )
    if not cli:
        raise RuntimeError("Docker CLI required")
    context = "desktop-linux" if os.name == "nt" else "default"
    base = [cli, "--context", context]
    compose = ["compose", "-p", project, "-f", str(ROOT / "compose.yaml")]
    runtime = [*compose, "-f", str(ROOT / "compose.phase2.yaml")]
    if phase3:
        runtime += ["-f", str(ROOT / "compose.phase3.yaml")]
    env = dict(os.environ)
    for inherited in list(env):
        if inherited.startswith(
            ("PG", "PBF_TEST_", "OPENAI_", "ANTHROPIC_", "AZURE_OPENAI_")
        ) or inherited.endswith("_API_KEY"):
            env.pop(inherited, None)
    for name in (
        "DOCKER_HOST",
        "DOCKER_CONTEXT",
        "DOCKER_TLS_VERIFY",
        "DOCKER_CERT_PATH",
        "DOCKER_API_VERSION",
        "COMPOSE_FILE",
        "COMPOSE_PROFILES",
        "COMPOSE_PROJECT_NAME",
        "COMPOSE_ENV_FILES",
        "PRIMARY_DATABASE_URL",
        "PRIMARY_CATALOG_PATH",
    ):
        env.pop(name, None)
    passwords = {
        name: secrets.token_hex(24) for name in ("admin", "primary", "controller", "observer")
    }
    gateway_token, controller_token = secrets.token_hex(32), secrets.token_hex(32)
    env.update(
        {
            "PG_PASSWORD": passwords["admin"],
            "PRIMARY_DB_PASSWORD": passwords["primary"],
            "PRIMARY_GATEWAY_TOKEN": gateway_token,
            "PRIMARY_HOST_PORT": "18001",
            "COMPOSE_DISABLE_ENV_FILE": "true",
            "PBF_TEST_ALLOW_RESET": "phase2-synthetic-disposable",
            "PBF_TEST_PRIMARY_PASSWORD": passwords["primary"],
            "PBF_TEST_FENCE_PASSWORD": passwords["controller"],
            "PBF_TEST_OBSERVER_PASSWORD": passwords["observer"],
        }
    )
    for label, role, password_name in (
        ("ADMIN", "plan_b_factory", "admin"),
        ("PRIMARY", "primary_regular", "primary"),
        ("FENCE", "controller_fence", "controller"),
        ("OBSERVER", "gateway_fence_read", "observer"),
    ):
        env[f"PBF_TEST_{label}_DSN"] = make_conninfo(
            host="127.0.0.1",
            hostaddr="127.0.0.1",
            port="5433",
            dbname="plan_b_factory",
            user=role,
            password=passwords[password_name],
            connect_timeout="3",
        )
    if phase3:
        env["PRIMARY_FAULT_TOKEN"] = secrets.token_hex(32)
        env["CONTROL_OPERATOR_TOKEN"] = secrets.token_hex(32)
    commands: list[dict[str, object]] = []
    checks: list[str] = []
    report: dict[str, object] = {
        "project": project,
        "commands": commands,
        "checks": checks,
        "success": False,
    }
    sensitive = [*passwords.values(), gateway_token, controller_token]
    if phase3:
        sensitive += [env["PRIMARY_FAULT_TOKEN"], env["CONTROL_OPERATOR_TOKEN"]]

    def redact(value: str) -> str:
        for secret in sensitive:
            value = value.replace(secret, "[synthetic-redacted]")
        return value

    def run(args: list[str], *, docker: bool = True, timeout: int = 600) -> str:
        started = time.monotonic()
        result = subprocess.run(
            (base if docker else []) + args,
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        text = redact(result.stdout + result.stderr)
        (output / f"{len(commands) + 1:02d}.log").write_text(text, encoding="utf-8")
        commands.append(
            {
                "args": args,
                "exit_code": result.returncode,
                "seconds": round(time.monotonic() - started, 2),
            }
        )
        print(json.dumps(commands[-1]), flush=True)
        if result.returncode:
            raise RuntimeError(text[-14000:])
        return result.stdout

    def check(name: str, condition: bool) -> None:
        if not condition:
            raise AssertionError(name)
        checks.append(name)
        print(json.dumps({"pass": name}), flush=True)

    def fixture_sql(statement: str) -> None:
        with psycopg.connect(env["PBF_TEST_ADMIN_DSN"]) as con:
            con.execute(statement)

    gateway: subprocess.Popen[bytes] | None = None
    gateway_log = (output / "gateway.log").open("wb")
    created = False
    try:
        endpoint = json.loads(
            run(
                ["context", "inspect", context, "--format", "{{json .Endpoints.docker.Host}}"],
                timeout=30,
            )
        )
        check(
            "docker_endpoint_is_local",
            isinstance(endpoint, str) and endpoint.startswith(("npipe://", "unix://")),
        )
        info = json.loads(run(["info", "--format", "{{json .}}"], timeout=30))
        check("linux_engine", info.get("OSType") == "linux")
        report["engine_version"] = info.get("ServerVersion")
        for port in (18000, 18001, 18002, 5433) if phase3 else (18000, 18001, 5433):
            with socket.socket() as sock:
                if os.name == "nt":
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                sock.bind(("127.0.0.1", port))
        run(runtime + ["config", "--quiet"], timeout=30)
        run(compose + ["build", "--pull", "primary"])
        created = True
        run(
            compose + ["up", "--no-build", "--detach", "--wait", "--wait-timeout", "90", "postgres"]
        )
        run([sys.executable, "scripts/init_phase2_db.py"], docker=False, timeout=30)
        run(
            [
                sys.executable,
                "-m",
                "pytest",
                "tests/unit",
                "tests/contract",
                "tests/integration",
                "-q",
                "-m",
                "phase2",
                "--junitxml",
                str(output / "pytest.xml"),
                "--basetemp",
                str(output / "pytest-temp"),
            ],
            docker=False,
            timeout=180,
        )
        suite = ET.parse(output / "pytest.xml").getroot()
        count = sum(int(node.get("tests", "0")) for node in suite.iter("testsuite"))
        check(
            "phase2_suite_collected_no_skips",
            count > 0 and all(node.get("skipped", "0") == "0" for node in suite.iter("testsuite")),
        )
        report["test_count"] = count
        fixture_sql(
            "TRUNCATE sync_receipts,orders RESTART IDENTITY; UPDATE service_write_fence SET mode='NONE',epoch=0,updated_at=CURRENT_TIMESTAMP WHERE singleton=1"
        )
        run(runtime + ["up", "--no-build", "--detach", "--wait", "--wait-timeout", "90", "primary"])
        gateway_env = service_environment(env)
        gateway_env.update(
            {
                "GATEWAY_DATABASE_PATH": str(output / "gateway.sqlite"),
                "PRIMARY_BASE_URL": "http://127.0.0.1:18001",
                "GATEWAY_TOKEN": gateway_token,
                "CONTROLLER_TOKEN": controller_token,
                "FENCE_READ_DSN": env["PBF_TEST_OBSERVER_DSN"],
            }
        )
        check(
            "gateway_child_has_no_admin_or_model_environment",
            not any(
                name.startswith("PBF_TEST_")
                or name in {"PG_PASSWORD", "OPENAI_API_KEY", "CONTROL_FENCE_DSN"}
                for name in gateway_env
            ),
        )

        def start_gateway() -> subprocess.Popen[bytes]:
            nonlocal gateway
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "apps.gateway.app:create_app",
                    "--factory",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "18000",
                    "--workers",
                    "1",
                    "--no-proxy-headers",
                ],
                cwd=ROOT,
                env=gateway_env,
                stdout=gateway_log,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            gateway = process
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("Gateway startup failed; inspect local gateway.log")
                try:
                    with httpx.Client(trust_env=False, timeout=1) as client:
                        if client.get("http://127.0.0.1:18000/health/live").status_code == 200:
                            return process
                except httpx.HTTPError:
                    pass
                time.sleep(0.2)
            stop_process(process)
            raise RuntimeError("Gateway startup deadline exceeded")

        if phase3:
            gateway_env["EVIDENCE_REGISTRY_PATH"] = str(output / "evidence-registry")
        gateway = start_gateway()
        with httpx.Client(base_url="http://127.0.0.1:18000", trust_env=False, timeout=10) as client:
            check("gateway_start_closed", client.get("/health/ready").status_code == 503)
            with httpx.Client(
                base_url="http://127.0.0.1:18001", trust_env=False, timeout=5
            ) as primary:
                check("primary_deep_ready", primary.get("/health/ready").status_code == 200)
                check("direct_primary_auth_blocked", primary.get("/api/catalog").status_code == 401)
            with psycopg.connect(env["PBF_TEST_FENCE_DSN"]) as con:
                check(
                    "primary_fence_initial_CAS",
                    con.execute(
                        "UPDATE service_write_fence SET mode='PRIMARY',epoch=1,updated_at=CURRENT_TIMESTAMP WHERE singleton=1 AND mode='NONE' AND epoch=0 RETURNING epoch"
                    ).fetchone()
                    == (1,),
                )
            auth = {"Authorization": "Bearer " + controller_token}
            with sqlite3.connect(output / "gateway.sqlite") as con:
                revision = con.execute(
                    "SELECT revision FROM admission WHERE singleton=1"
                ).fetchone()[0]
            opened = client.post(
                "/internal/admission",
                headers=auth,
                json={"expected_revision": revision, "mode": "PRIMARY", "epoch": 1},
            )
            check("operator_gateway_admission_opened", opened.status_code == 200)
            revision = opened.json()["revision"]
            check("gateway_ready_primary", client.get("/health/ready").status_code == 200)
            key = str(uuid4())
            order = {
                "schema_version": "1.0",
                "catalog_version": "dev_a_v1",
                "items": [{"product_id": "rice", "quantity": 1}],
                "customer_alias": "Synthetic HTTP guest",
                "fields": {"pickup_time": "12:30", "table_number": None, "allergy_memo": None},
            }

            def submit(_number: int) -> tuple[int, dict[str, object]]:
                with httpx.Client(
                    base_url="http://127.0.0.1:18000", trust_env=False, timeout=15
                ) as parallel:
                    response = parallel.post(
                        "/api/orders", headers={"Idempotency-Key": key}, json=order
                    )
                    return response.status_code, response.json()

            with ThreadPoolExecutor(max_workers=20) as pool:
                responses = list(pool.map(submit, range(20)))
            check(
                "real_HTTP_twenty_same_key_one_new",
                [v[0] for v in responses].count(201) == 1
                and [v[0] for v in responses].count(200) == 19,
            )
            check("real_HTTP_one_ref", len({v[1]["order_ref"] for v in responses}) == 1)
            with psycopg.connect(env["PBF_TEST_ADMIN_DSN"]) as con:
                check(
                    "real_HTTP_one_PG_row",
                    con.execute("SELECT count(*) FROM orders").fetchone() == (1,),
                )
            changed = dict(order, customer_alias="Different synthetic guest")
            check(
                "same_key_different_payload_409",
                client.post(
                    "/api/orders", headers={"Idempotency-Key": key}, json=changed
                ).status_code
                == 409,
            )
            ref = str(responses[0][1]["order_ref"])
            check(
                "key_bound_order_read",
                client.get("/api/orders/" + ref, headers={"Idempotency-Key": key}).status_code
                == 200,
            )
            check(
                "wrong_key_order_read_hidden",
                client.get(
                    "/api/orders/" + ref, headers={"Idempotency-Key": str(uuid4())}
                ).status_code
                == 404,
            )
            closed = client.post(
                "/internal/admission",
                headers=auth,
                json={"expected_revision": revision, "mode": "NONE", "epoch": 2},
            )
            check(
                "gateway_closed_and_drained",
                closed.status_code == 200 and closed.json().get("drained") is True,
            )
            with psycopg.connect(env["PBF_TEST_FENCE_DSN"]) as con:
                check(
                    "primary_fence_close_CAS",
                    con.execute(
                        "UPDATE service_write_fence SET mode='NONE',epoch=2,updated_at=CURRENT_TIMESTAMP WHERE singleton=1 AND mode='PRIMARY' AND epoch=1 RETURNING epoch"
                    ).fetchone()
                    == (2,),
                )
            check(
                "closed_gateway_rejects_orders",
                client.post(
                    "/api/orders", headers={"Idempotency-Key": str(uuid4())}, json=order
                ).status_code
                == 503,
            )
            stop_process(gateway)
            gateway = start_gateway()
            check("gateway_restart_stays_closed", client.get("/health/ready").status_code == 503)
            with sqlite3.connect(output / "gateway.sqlite") as con:
                check(
                    "durable_journal_after_restart",
                    con.execute(
                        "SELECT count(*) FROM inflight_primary WHERE outcome='COMMITTED'"
                    ).fetchone()[0]
                    == 20,
                )
            if phase3:
                from scripts.phase3_runtime import exercise

                def restart_gateway(database_path: Path | None = None) -> None:
                    nonlocal gateway
                    stop_process(gateway)
                    if database_path is not None:
                        gateway_env["GATEWAY_DATABASE_PATH"] = str(database_path)
                    gateway = start_gateway()

                exercise(
                    env,
                    output,
                    gateway_env,
                    restart_gateway,
                    lambda: run(compose + ["stop", "postgres"], timeout=30),
                    check,
                )
                run(
                    [
                        sys.executable,
                        "-m",
                        "pytest",
                        "tests/unit",
                        "tests/integration",
                        "tests/adversarial",
                        "-q",
                        "-m",
                        "phase3",
                        "--junitxml",
                        str(output / "phase3-pytest.xml"),
                        "--basetemp",
                        str(output / "phase3-pytest-temp"),
                    ],
                    docker=False,
                    timeout=180,
                )
                phase3_suite = ET.parse(output / "phase3-pytest.xml").getroot()
                check(
                    "phase3_suite_no_skips",
                    all(node.get("skipped", "0") == "0" for node in phase3_suite.iter("testsuite")),
                )
                report["phase3_test_count"] = sum(
                    int(node.get("tests", "0")) for node in phase3_suite.iter("testsuite")
                )
            else:
                run(compose + ["stop", "postgres"], timeout=30)
            with httpx.Client(trust_env=False, timeout=10) as primary:
                check(
                    "actual_DB_down_primary_not_ready",
                    primary.get("http://127.0.0.1:18001/health/ready").status_code == 503,
                )
        report["success"] = True
    except Exception as exc:
        report["error"] = redact(str(exc))
        print(json.dumps({"error": report["error"]}), flush=True)
    finally:
        try:
            stop_process(gateway)
        except Exception as exc:
            report["success"] = False
            report["process_cleanup_error"] = redact(str(exc))
        gateway_log.close()
        if created:
            try:
                for ident in run(
                    ["ps", "-a", "-q", "--filter", "label=com.docker.compose.project=" + project],
                    timeout=30,
                ).split():
                    value = json.loads(run(["inspect", ident], timeout=30))[0]
                    check(
                        "cleanup_container_owned_" + ident[:12],
                        value["Config"]["Labels"].get("com.docker.compose.project") == project,
                    )
                for volume in run(
                    [
                        "volume",
                        "ls",
                        "-q",
                        "--filter",
                        "label=com.docker.compose.project=" + project,
                    ],
                    timeout=30,
                ).split():
                    value = json.loads(run(["volume", "inspect", volume], timeout=30))[0]
                    check(
                        "cleanup_volume_owned",
                        volume == project + "_postgres_data"
                        and value["Labels"].get("com.docker.compose.project") == project,
                    )
                run(runtime + ["down", "--volumes"], timeout=90)
                remains = [
                    run(
                        args + ["--filter", "label=com.docker.compose.project=" + project],
                        timeout=30,
                    ).strip()
                    for args in (
                        ["ps", "-a", "-q"],
                        ["volume", "ls", "-q"],
                        ["network", "ls", "-q"],
                    )
                ]
                check("cleanup_no_fixture_resources_left", not any(remains))
                report["cleanup"] = "passed"
            except Exception as exc:
                report["success"] = False
                report["cleanup_error"] = redact(str(exc))
        report["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        (output / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(
            json.dumps({"success": report["success"], "report": str(output / "report.json")}),
            flush=True,
        )
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
