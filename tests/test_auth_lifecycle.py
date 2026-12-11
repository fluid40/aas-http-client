"""Session ownership, cleanup and repeated initialization on real transports."""

# ruff: noqa: S101
from unittest.mock import Mock

import pytest
import requests

from aas_http_client import AasHttpClient, aas_client
from aas_http_client.classes.Configuration.config_classes import ClientConfiguration


def _fail_session_close(session):
    real_close = session.close

    def fail_close():
        real_close()
        raise RuntimeError("synthetic-cleanup-error")

    session.close = Mock(side_effect=fail_close)


@pytest.fixture
def sessions(monkeypatch):
    original = requests.Session
    opened = []

    def create():
        session = original()
        session.close = Mock(wraps=session.close)
        opened.append(session)
        return session

    monkeypatch.setattr(aas_client.requests, "Session", create)
    yield opened
    for session in opened:
        original.close(session)


def test_close_before_initialization_is_harmless(http_server, sessions):
    client = AasHttpClient(ClientConfiguration.model_validate({"BaseUrl": http_server.base_url}))
    client.close()
    client.close()
    assert sessions == []


@pytest.mark.parametrize("mode", ["none", "basic", "bearer", "oauth"])
def test_native_sessions_are_also_owned(http_server, sessions, mode):
    client = aas_client.create_by_url(
        http_server.base_url,
        basic_auth_username="synthetic-user" if mode == "basic" else "",
        basic_auth_password="synthetic-password" if mode == "basic" else "",
        bearer_auth_token="synthetic-token" if mode == "bearer" else "",
        o_auth_client_id="synthetic-client" if mode == "oauth" else "",
        o_auth_client_secret="synthetic-secret" if mode == "oauth" else "",
        o_auth_token_url=http_server.base_url + "/token" if mode == "oauth" else "",
        trust_env=False,
    )
    client.close()
    client.close()
    sessions[0].close.assert_called_once_with()


@pytest.mark.parametrize(
    "component",
    [
        "ShellRepoImplementation",
        "SubmodelRepoImplementation",
        "ShellRegistryImplementation",
        "SubmodelRegistryImplementation",
        "ExperimentalImplementation",
        "_handle_auth_method",
    ],
)
@pytest.mark.parametrize("close_fails", [False, True])
def test_initialization_failure_cleans_partially_built_client(http_server, sessions, monkeypatch, component, close_fails):
    client = AasHttpClient(ClientConfiguration.model_validate({"BaseUrl": http_server.base_url}))
    error = LookupError("synthetic-initialization-error")

    def fail(*_args, **_kwargs):
        if close_fails:
            _fail_session_close(sessions[0])
        raise error

    if component == "_handle_auth_method":
        monkeypatch.setattr(AasHttpClient, component, fail)
    else:
        monkeypatch.setattr(aas_client, component, fail)
    with pytest.raises(LookupError) as caught:
        client.initialize()
    assert caught.value is error
    assert client.get_session() is None
    assert all(api is None for api in (client.shells, client.submodels, client.shell_registry, client.submodel_registry, client.experimental))
    sessions[0].close.assert_called_once_with()
    assert http_server.requests == []


def test_oauth_reinitialization_does_not_reuse_previous_session_token(http_server, sessions):
    client = aas_client.create_by_url(
        http_server.base_url,
        o_auth_client_id="synthetic-client",
        o_auth_client_secret="synthetic-secret",  # noqa: S106 -- synthetic test credential
        o_auth_token_url=http_server.base_url + "/token",
        trust_env=False,
    )
    try:
        http_server.responses["POST", "/token"] = (200, {"access_token": "synthetic-token-2", "token_type": "Bearer", "expires_in": 3600}, {})
        client.initialize()
        assert client.get_root() == {"result": []}
        assert http_server.requests[-1]["authorization"] == "Bearer synthetic-token-2"
        sessions[0].close.assert_called_once_with()
        assert len([r for r in http_server.requests if r["path"] == "/token"]) == 2
    finally:
        client.close()


def test_explicit_close_failure_detaches_session_once(http_server, sessions):
    client = AasHttpClient(ClientConfiguration.model_validate({"BaseUrl": http_server.base_url}))
    client.initialize()
    sessions[0].close.side_effect = RuntimeError("synthetic-close-error")
    with pytest.raises(RuntimeError, match="synthetic-close-error"):
        client.close()
    client.close()
    assert client.get_session() is None
    sessions[0].close.assert_called_once_with()


def test_false_connection_result_also_closes_session(http_server, sessions, monkeypatch):
    monkeypatch.setattr(aas_client, "__connect_to_api", lambda _client: False)
    assert aas_client.create_by_url(http_server.base_url) is None
    sessions[0].close.assert_called_once_with()


def test_session_allocation_failure_releases_old_session(http_server, sessions, monkeypatch):
    client = AasHttpClient(ClientConfiguration.model_validate({"BaseUrl": http_server.base_url}))
    client.initialize()
    error = RuntimeError("synthetic-allocation-error")
    monkeypatch.setattr(aas_client.requests, "Session", Mock(side_effect=error))
    with pytest.raises(RuntimeError) as caught:
        client.initialize()
    assert caught.value is error
    assert client.get_session() is None
    sessions[0].close.assert_called_once_with()


def test_old_session_close_failure_prevents_new_allocation(http_server, sessions):
    client = AasHttpClient(ClientConfiguration.model_validate({"BaseUrl": http_server.base_url}))
    client.initialize()
    sessions[0].close.side_effect = RuntimeError("synthetic-close-error")
    with pytest.raises(RuntimeError, match="synthetic-close-error"):
        client.initialize()
    assert len(sessions) == 1
    assert client.get_session() is None
    client.close()
    sessions[0].close.assert_called_once_with()


def test_cancellation_keeps_original_error_despite_cleanup_failure(http_server, sessions, monkeypatch):
    client = AasHttpClient(ClientConfiguration.model_validate({"BaseUrl": http_server.base_url}))
    error = KeyboardInterrupt()

    def cancel(_client):
        sessions[0].close.side_effect = SystemExit("synthetic-cleanup-cancellation")
        raise error

    monkeypatch.setattr(aas_client, "ExperimentalImplementation", cancel)
    with pytest.raises(KeyboardInterrupt) as caught:
        client.initialize()
    assert caught.value is error
    assert client.get_session() is None
    sessions[0].close.assert_called_once_with()
