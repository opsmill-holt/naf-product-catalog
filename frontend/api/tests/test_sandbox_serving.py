"""Tests for how the service signs in to Infrahub and for serving the web app from the service."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from catalog_web.infrahub import DEFAULT_ADDRESS, build_config
from catalog_web.main import serve_web_app

ADDRESS = "http://infrahub:8000"


@pytest.fixture(autouse=True)
def no_infrahub_settings_in_the_process(monkeypatch) -> None:
    """The SDK reads INFRAHUB_* variables itself, so a variable of the test runner must not leak in."""
    for name in ("INFRAHUB_ADDRESS", "INFRAHUB_API_TOKEN", "INFRAHUB_USERNAME", "INFRAHUB_PASSWORD"):
        monkeypatch.delenv(name, raising=False)


def test_token_signs_in_with_the_token() -> None:
    config = build_config({"INFRAHUB_ADDRESS": ADDRESS, "INFRAHUB_API_TOKEN": "token-value"})
    assert config.api_token == "token-value"
    assert config.username is None
    assert config.address == ADDRESS


def test_user_name_and_password_sign_in_with_the_login() -> None:
    config = build_config({"INFRAHUB_ADDRESS": ADDRESS, "INFRAHUB_USERNAME": "guest", "INFRAHUB_PASSWORD": "pass"})
    assert (config.username, config.password) == ("guest", "pass")
    assert config.api_token is None


def test_token_wins_when_both_are_set(monkeypatch) -> None:
    # The SDK also reads the process environment, so set it as the container would.
    for name, value in {"INFRAHUB_USERNAME": "guest", "INFRAHUB_PASSWORD": "pass"}.items():
        monkeypatch.setenv(name, value)
    config = build_config(
        {"INFRAHUB_API_TOKEN": "token-value", "INFRAHUB_USERNAME": "guest", "INFRAHUB_PASSWORD": "pass"}
    )
    assert config.api_token == "token-value"


def test_address_defaults_to_the_local_instance() -> None:
    assert build_config({"INFRAHUB_API_TOKEN": "t"}).address == DEFAULT_ADDRESS


@pytest.mark.parametrize(
    "environment",
    [{}, {"INFRAHUB_USERNAME": "guest"}, {"INFRAHUB_PASSWORD": "pass"}, {"INFRAHUB_API_TOKEN": ""}],
)
def test_no_complete_sign_in_stops_with_a_message(environment) -> None:
    with pytest.raises(RuntimeError, match="INFRAHUB_API_TOKEN"):
        build_config(environment)


def make_app(directory: str | None) -> tuple[FastAPI, bool]:
    application = FastAPI()

    @application.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return application, serve_web_app(application, directory)


def test_the_service_serves_the_page_and_keeps_its_routes(tmp_path) -> None:
    (tmp_path / "index.html").write_text("<div id=\"root\"></div>")
    (tmp_path / "app.js").write_text("console.log(1)")
    application, served = make_app(str(tmp_path))
    client = TestClient(application)

    assert served
    page = client.get("/")
    assert page.status_code == 200
    assert 'id="root"' in page.text
    assert client.get("/app.js").status_code == 200
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/nothing").status_code == 404
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["x-frame-options"] == "DENY"


def test_nothing_is_served_without_a_directory(tmp_path) -> None:
    for directory in (None, "", str(tmp_path / "missing")):
        application, served = make_app(directory)
        assert not served
        assert TestClient(application).get("/").status_code == 404


def test_health_is_unavailable_without_credentials_and_ok_with_them(monkeypatch) -> None:
    from catalog_web import main

    client = TestClient(main.app)
    refused = client.get("/api/health")
    assert refused.status_code == 503
    assert "credentials" in refused.json()["detail"]

    monkeypatch.setenv("INFRAHUB_USERNAME", "guest")
    monkeypatch.setenv("INFRAHUB_PASSWORD", "pass")
    assert client.get("/api/health").json() == {"status": "ok"}


def test_client_is_forgotten_when_infrahub_refuses_the_credentials(monkeypatch) -> None:
    from infrahub_sdk.exceptions import AuthenticationError

    from catalog_web import main

    forgotten = []

    async def refuse(client):
        raise AuthenticationError("Invalid token")

    monkeypatch.setattr(main, "get_client", lambda: None)
    monkeypatch.setattr(main.cache, "get", refuse)
    monkeypatch.setattr(main, "reset_client", lambda: forgotten.append(True))

    response = TestClient(main.app).get("/api/catalog")

    assert response.status_code == 503
    assert forgotten == [True]


def test_client_is_kept_for_other_infrahub_errors(monkeypatch) -> None:
    from infrahub_sdk.exceptions import ServerNotReachableError

    from catalog_web import main

    forgotten = []

    async def unreachable(client):
        raise ServerNotReachableError(address="http://infrahub:8000")

    monkeypatch.setattr(main, "get_client", lambda: None)
    monkeypatch.setattr(main.cache, "get", unreachable)
    monkeypatch.setattr(main, "reset_client", lambda: forgotten.append(True))

    assert TestClient(main.app).get("/api/catalog").status_code == 503
    assert forgotten == []


def test_page_is_compressed_and_has_the_transport_header(tmp_path) -> None:
    (tmp_path / "index.html").write_text('<div id="root"></div>' + "<!-- filler -->" * 200)
    application, _ = make_app(str(tmp_path))
    response = TestClient(application).get("/", headers={"Accept-Encoding": "gzip"})

    assert response.headers["content-encoding"] == "gzip"
    assert response.headers["strict-transport-security"] == "max-age=31536000"
