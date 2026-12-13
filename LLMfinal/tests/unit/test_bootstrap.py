"""Remote address aliases and ambient libpq settings cannot escape the fixture."""

import pytest
from psycopg.conninfo import conninfo_to_dict

from scripts.init_phase2_db import local_fixture_dsn

pytestmark = pytest.mark.phase2


@pytest.mark.parametrize(
    "suffix", ["hostaddr=203.0.113.10", "hostaddr=::1", "hostaddr=127.0.0.1,203.0.113.10"]
)
def test_remote_hostaddr_cannot_bypass_displayed_local_host(suffix: str) -> None:
    with pytest.raises(RuntimeError, match="loopback"):
        local_fixture_dsn("host=127.0.0.1 port=5433 dbname=plan_b_factory " + suffix)


def test_actual_address_overrides_ambient_pghostaddr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PGHOSTADDR", "203.0.113.10")
    result = conninfo_to_dict(local_fixture_dsn("host=127.0.0.1 port=5433 dbname=plan_b_factory"))
    assert result["hostaddr"] == "127.0.0.1"


@pytest.mark.parametrize(
    "dsn",
    [
        "host=203.0.113.10 port=5433 dbname=plan_b_factory",
        "host=127.0.0.1 port=5432 dbname=plan_b_factory",
        "host=127.0.0.1 port=5433 dbname=other_database",
    ],
)
def test_different_fixture_endpoint_is_rejected(dsn: str) -> None:
    with pytest.raises(RuntimeError, match="loopback"):
        local_fixture_dsn(dsn)
