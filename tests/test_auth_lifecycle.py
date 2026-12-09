"""Session ownership, cleanup and repeated initialization on real transports."""

# ruff: noqa: S101
from unittest.mock import Mock

import pytest
import requests
from requests.auth import AuthBase

from aas_http_client import AASAuthenticationError, AASConnectionError, AasHttpClient, AuthMethod, aas_client, sdk_wrapper


class OwnedAuth(AuthBase):
    def __init__(self):
        self.close = Mock()
        self.credential = Mock()
        self.failure = None
        self.hook = None

    def __call__(self, request):
        if self.failure is not None:
            raise self.failure
        request.headers["Authorization"] = "Synthetic lifecycle"
        if self.hook is not None:
            request.register_hook("response", self.hook)
        return request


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


@pytest.mark.parametrize("module", [aas_client, sdk_wrapper], ids=["client", "wrapper"])
def test_close_is_idempotent_and_does_not_close_auth(http_server, sessions, module):
    auth = OwnedAuth()
    result = module.create_by_url(http_server.base_url, trust_env=False, request_auth=auth)
    client = result.get_client() if module is sdk_wrapper else result
    result.close()
    result.close()
    sessions[0].close.assert_called_once_with()
    auth.close.assert_not_called()
    auth.credential.close.assert_not_called()
    assert client.get_session() is None
    assert client.shells is None
    assert client.submodels is None
    assert client.shell_registry is None
    assert client.submodel_registry is None
    assert client.experimental is None


def test_close_before_initialization_is_harmless(http_server, sessions):
    client = AasHttpClient(BaseUrl=http_server.base_url)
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


@pytest.mark.parametrize("module", [aas_client, sdk_wrapper], ids=["client", "wrapper"])
@pytest.mark.parametrize("close_fails", [False, True])
@pytest.mark.parametrize("failure", ["401", "403", "404", "provider", "hook", "json", "empty"])
def test_factory_failures_close_sessions_and_preserve_errors(http_server, sessions, monkeypatch, module, close_fails, failure):
    auth = OwnedAuth()
    error = LookupError("synthetic-original-error")
    if failure in {"401", "403", "404"}:
        for path in ("/shells", "/submodels", "/shell-descriptors", "/submodel-descriptors"):
            http_server.responses["GET", path] = (int(failure), {}, {})
        expected = AASConnectionError if failure == "404" else AASAuthenticationError
    elif failure == "provider":
        auth.failure = error
        expected = LookupError
    elif failure == "hook":

        def fail(response, **_kwargs):
            response.close()
            raise error

        auth.hook = fail
        expected = LookupError
    elif failure == "json":
        http_server.responses["GET", "/shells"] = (200, b"{", {})
        expected = ValueError
    else:
        http_server.responses["GET", "/shells"] = (200, {}, {})
        expected = TimeoutError
    if close_fails:
        create = aas_client.requests.Session

        def create_with_failed_close():
            session = create()
            _fail_session_close(session)
            return session

        monkeypatch.setattr(aas_client.requests, "Session", create_with_failed_close)
    with pytest.raises(expected) as caught:
        module.create_by_url(http_server.base_url, connection_time_out=0, trust_env=False, request_auth=auth)
    if failure in {"provider", "hook"}:
        assert caught.value is error
    assert len(sessions) == 1
    sessions[0].close.assert_called_once_with()
    auth.close.assert_not_called()
    auth.credential.close.assert_not_called()
    assert len(http_server.requests) == {"provider": 0, "hook": 1, "json": 1, "401": 1, "403": 1, "404": 4, "empty": 1}[failure]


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
    client = AasHttpClient(BaseUrl=http_server.base_url)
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


def test_reinitialization_rebuilds_every_api_and_removes_custom_hooks(http_server, sessions):
    auth = OwnedAuth()
    client = AasHttpClient(BaseUrl=http_server.base_url, TrustEnv=False)
    client.initialize(request_auth=auth)
    old_apis = (client.shells, client.submodels, client.shell_registry, client.submodel_registry, client.experimental)
    try:
        assert client.get_root() == {"result": []}
        client.auth_settings.basic_auth.username = "synthetic-user"
        client.auth_settings.basic_auth.set_password("synthetic-password")
        client.initialize()
        sessions[0].close.assert_called_once_with()
        assert client.get_session() is sessions[1]
        assert client.get_auth_method() == AuthMethod.basic_auth
        assert sessions[1].hooks["response"] == []
        new_apis = (client.shells, client.submodels, client.shell_registry, client.submodel_registry, client.experimental)
        for old, new in zip(old_apis, new_apis, strict=True):
            assert new is not old
            assert new._session is sessions[1]  # noqa: SLF001 -- verify rebuilt transport references
        http_server.responses["GET", "/shells/id"] = (401, {}, {})
        assert client.shells.get_asset_administration_shell_by_id("id") is None
        assert http_server.requests[-1]["authorization"].startswith("Basic ")
        auth.close.assert_not_called()
        auth.credential.close.assert_not_called()
    finally:
        client.close()


def test_custom_to_custom_uses_new_object_and_one_hook(http_server, sessions):
    first, second = OwnedAuth(), OwnedAuth()
    client = AasHttpClient(BaseUrl=http_server.base_url, TrustEnv=False)
    client.initialize(request_auth=first)
    client.initialize(request_auth=second)
    try:
        sessions[0].close.assert_called_once_with()
        assert client.get_session().auth is second
        assert len(client.get_session().hooks["response"]) == 1
        assert client.get_root() == {"result": []}
        first.close.assert_not_called()
        second.close.assert_not_called()
    finally:
        client.close()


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


def test_shared_auth_survives_one_client_closing(http_server, sessions):
    auth = OwnedAuth()
    first = aas_client.create_by_url(http_server.base_url, trust_env=False, request_auth=auth)
    second = sdk_wrapper.create_by_url(http_server.base_url, trust_env=False, request_auth=auth)
    try:
        first.close()
        assert second.get_client().get_session().auth is auth
        assert second.get_client().get_root() == {"result": []}
        auth.close.assert_not_called()
        auth.credential.close.assert_not_called()
    finally:
        first.close()
        second.close()
    for session in sessions:
        session.close.assert_called_once_with()


def test_rejected_new_auth_does_not_close_existing_session(http_server, sessions):
    client = AasHttpClient(BaseUrl=http_server.base_url, TrustEnv=False)
    client.initialize(request_auth=OwnedAuth())
    api = client.shells
    try:
        with pytest.raises(TypeError):
            client.initialize(request_auth=object())
        assert len(sessions) == 1
        sessions[0].close.assert_not_called()
        assert client.shells is api
        assert client.get_root() == {"result": []}
    finally:
        client.close()


def test_explicit_close_failure_detaches_session_once(http_server, sessions):
    client = AasHttpClient(BaseUrl=http_server.base_url)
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
    client = AasHttpClient(BaseUrl=http_server.base_url)
    client.initialize()
    error = RuntimeError("synthetic-allocation-error")
    monkeypatch.setattr(aas_client.requests, "Session", Mock(side_effect=error))
    with pytest.raises(RuntimeError) as caught:
        client.initialize()
    assert caught.value is error
    assert client.get_session() is None
    sessions[0].close.assert_called_once_with()


def test_old_session_close_failure_prevents_new_allocation(http_server, sessions):
    client = AasHttpClient(BaseUrl=http_server.base_url)
    client.initialize()
    sessions[0].close.side_effect = RuntimeError("synthetic-close-error")
    with pytest.raises(RuntimeError, match="synthetic-close-error"):
        client.initialize()
    assert len(sessions) == 1
    assert client.get_session() is None
    client.close()
    sessions[0].close.assert_called_once_with()


def test_cancellation_keeps_original_error_despite_cleanup_failure(http_server, sessions, monkeypatch):
    client = AasHttpClient(BaseUrl=http_server.base_url)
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
