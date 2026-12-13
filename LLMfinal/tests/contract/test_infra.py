"""Static regression guards for trusted Phase 1 Compose and build boundaries."""

import re
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.phase1
ROOT = Path(__file__).resolve().parents[2]


def test_compose_service_and_secret_boundaries() -> None:
    text = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    config = yaml.safe_load(text)
    services = config["services"]
    assert set(services) == {"postgres", "primary"}
    assert services["postgres"]["ports"] == ["127.0.0.1:5433:5432"]
    assert "${PG_PASSWORD:?" in services["postgres"]["environment"]["POSTGRES_PASSWORD"]
    assert set(services["primary"]["environment"]) == {
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONUNBUFFERED",
        "PGHOST",
        "PGPORT",
    }
    assert services["primary"]["environment"]["PGHOST"] == "postgres"
    assert services["primary"]["environment"]["PGPORT"] == "5432"
    assert services["postgres"]["volumes"] == [
        "postgres_data:/var/lib/postgresql/data"
    ]
    assert "postgres_data" in config["volumes"]
    assert "OPENAI" not in text
    assert "docker.sock" not in text
    for service in services.values():
        assert "env_file" not in service
        assert not service.get("privileged", False)
        assert service.get("network_mode") != "host"
        assert "no-new-privileges:true" in service["security_opt"]


def test_primary_host_port_is_configurable_without_changing_loopback_boundary() -> None:
    config = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    ports = config["services"]["primary"]["ports"]
    assert len(ports) == 1
    mapping = re.fullmatch(
        r"(?P<host>[^:]+):\$\{(?P<variable>[A-Z_]+):-(?P<default>\d+)\}:(?P<container>\d+)",
        ports[0],
    )
    assert mapping is not None
    assert mapping["host"] == "127.0.0.1"
    assert mapping["variable"] == "PRIMARY_HOST_PORT"
    assert int(mapping["default"]) == 8001
    assert int(mapping["container"]) == 8000


def test_trusted_network_is_project_scoped_and_supports_host_port_publication() -> None:
    config = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    assert set(config["networks"]) == {"trusted"}
    trusted = config["networks"]["trusted"]
    assert trusted["driver"] == "bridge"
    assert trusted["internal"] is False
    assert not trusted.get("external", False)
    assert "name" not in trusted  # Compose must retain project-scoped names.
    for service in config["services"].values():
        assert service["networks"] == ["trusted"]
        assert "network_mode" not in service


def test_primary_container_has_no_host_mounts_or_extra_privileges() -> None:
    config = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    primary = config["services"]["primary"]
    assert primary["user"] == "10001:10001"
    assert primary["read_only"] is True
    assert primary["cap_drop"] == ["ALL"]
    assert not primary.get("volumes")
    assert primary["pids_limit"] <= 64
    assert primary["cpus"] <= 1
    assert primary["healthcheck"]["test"][-1].find("/health/live") >= 0


def test_trusted_base_images_and_build_context_are_pinned() -> None:
    config = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    postgres = config["services"]["postgres"]["image"]
    assert re.fullmatch(r"postgres:17@sha256:[a-f0-9]{64}", postgres)
    dockerfile = (ROOT / "apps/primary/Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^FROM python:3\.12-slim@sha256:[a-f0-9]{64}$", dockerfile, re.M)
    assert "--require-hashes" in dockerfile
    assert "--only-binary=:all:" in dockerfile
    assert "COPY . " not in dockerfile
    assert "USER 10001:10001" in dockerfile
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert "\n**\n" in dockerignore
    assert "!requirements.lock" in dockerignore
    assert "!generation_workspace" not in dockerignore


def test_ci_actions_are_commit_pinned_and_do_not_use_runtime_secrets() -> None:
    text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    assert workflow["permissions"] == {"contents": "read"}
    assert "secrets." not in text
    assert "OPENAI_API_KEY" not in text
    actions = re.findall(r"uses:\s*(\S+)", text)
    assert actions
    assert all(re.fullmatch(r"[\w-]+/[\w-]+@[a-f0-9]{40}", action) for action in actions)
