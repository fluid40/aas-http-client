"""Custom Auth selection and transport before the first request."""

# ruff: noqa: S101
import inspect
import json
from unittest.mock import Mock

import pytest
from requests.auth import AuthBase

from aas_http_client import AasHttpClient, AuthMethod, SdkWrapper, aas_client, sdk_wrapper


class MarkerAuth(AuthBase):
    def __call__(self, request):
        request.headers["Authorization"] = "Synthetic custom-marker"
        return request


class FalseAuth(MarkerAuth):
    def __bool__(self):
        return False


class EmptyAuth(MarkerAuth):
    def __len__(self):
        return 0


class BrokenAuth(MarkerAuth):
    def __bool__(self):
        raise RuntimeError("synthetic-sensitive-marker")


@pytest.fixture(
    params=["client-url", "client-dict", "client-config", "wrapper-url", "wrapper-dict", "wrapper-config", "wrapper-constructor", "initialize"]
)
def build_client(request, http_server, tmp_path):
    def build(auth=None, settings=None, secrets=("", "", "")):
        config = {"BaseUrl": http_server.base_url, "TrustEnv": False, "AuthenticationSettings": settings or {}}
        module = sdk_wrapper if request.param.startswith("wrapper") else aas_client
        kind = request.param.split("-")[-1]
        if kind == "url":
            native = config["AuthenticationSettings"]
            basic = native.get("BasicAuth", {})
            oauth = native.get("OAuth", {})
            result = module.create_by_url(
                http_server.base_url,
                basic.get("Username", ""),
                secrets[0],
                oauth.get("ClientId", ""),
                secrets[1],
                oauth.get("TokenUrl", ""),
                secrets[2],
                trust_env=False,
                request_auth=auth,
            )
        elif kind == "config":
            path = tmp_path / "custom-auth.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            result = module.create_by_config(path, *secrets, request_auth=auth)
        elif kind == "constructor":
            result = SdkWrapper(config, *secrets, request_auth=auth)
        elif kind == "initialize":
            result = AasHttpClient.model_validate(config)
            result.auth_settings.basic_auth.set_password(secrets[0])
            result.auth_settings.o_auth.set_client_secret(secrets[1])
            result.auth_settings.bearer_auth.set_token(secrets[2])
            result.initialize(request_auth=auth)
        else:
            result = module.create_by_dict(config, *secrets, request_auth=auth)
        return result.get_client() if isinstance(result, SdkWrapper) else result

    return build


def test_original_auth_covers_bootstrap_and_followup(build_client, http_server):
    auth = MarkerAuth()
    client = build_client(auth)
    try:
        assert client.get_session().auth is auth
        assert client.get_auth_method() == AuthMethod.custom
        assert client.set_token() is None
        assert client.get_root() == {"result": []}
        assert client.shells.get_asset_administration_shell_by_id("id") == {"result": []}
        assert client.shell_registry.get_asset_administration_shell_descriptor_by_id("id") == {"result": []}
        assert client.submodel_registry.get_submodel_descriptor_by_id("id") == {"result": []}
        assert http_server.requests[0]["path"] == "/shells"
        assert all(event["authorization"] == "Synthetic custom-marker" for event in http_server.requests)
        assert all(event["path"] != "/token" for event in http_server.requests)
    finally:
        client.get_session().close()


def test_explicit_none_keeps_native_mode(build_client, http_server):
    client = build_client(None)
    try:
        assert client.get_auth_method() == AuthMethod.No
        client.get_root()
        assert all(event["authorization"] is None for event in http_server.requests)
    finally:
        client.get_session().close()


@pytest.mark.parametrize(
    ("auth", "error"), [(object(), TypeError), (False, TypeError), (FalseAuth(), ValueError), (EmptyAuth(), ValueError), (BrokenAuth(), ValueError)]
)
def test_invalid_auth_is_rejected_before_session_creation(build_client, http_server, monkeypatch, caplog, auth, error):
    session_factory = Mock(side_effect=AssertionError("Session must not be allocated"))
    monkeypatch.setattr(aas_client.requests, "Session", session_factory)
    with pytest.raises(error) as caught:
        build_client(auth)
    session_factory.assert_not_called()
    assert http_server.requests == []
    assert "synthetic-sensitive-marker" not in str(caught.value)
    assert "synthetic-sensitive-marker" not in caplog.text
    assert caught.value.__cause__ is None
    if isinstance(auth, BrokenAuth):
        assert caught.value.__suppress_context__


@pytest.mark.parametrize("mode", ["basic", "oauth", "bearer"])
def test_active_native_auth_conflicts(build_client, http_server, monkeypatch, mode):
    settings = {"BasicAuth": {"Username": "synthetic-user"}, "OAuth": {"ClientId": "synthetic-client", "TokenUrl": http_server.base_url + "/token"}}
    secrets = {"basic": ("synthetic-password", "", ""), "oauth": ("", "synthetic-secret", ""), "bearer": ("", "", "synthetic-token")}[mode]
    factory = Mock(side_effect=AssertionError("Session must not be allocated"))
    monkeypatch.setattr(aas_client.requests, "Session", factory)
    with pytest.raises(ValueError, match="mutually exclusive"):
        build_client(MarkerAuth(), settings, secrets)
    factory.assert_not_called()
    assert http_server.requests == []


def test_inactive_native_sections_are_allowed(build_client, http_server):
    settings = {
        "BasicAuth": {"Username": "synthetic-user"},
        "OAuth": {"ClientId": "synthetic-client", "TokenUrl": http_server.base_url + "/token"},
        "BearerAuth": {},
    }
    client = build_client(MarkerAuth(), settings)
    try:
        assert client.get_auth_method() == AuthMethod.custom
        client.get_root()
        assert all(event["authorization"] == "Synthetic custom-marker" for event in http_server.requests)
    finally:
        client.get_session().close()


@pytest.mark.parametrize("auth", [object(), FalseAuth(), EmptyAuth(), BrokenAuth()])
def test_invalid_reinitialization_preserves_session(http_server, auth):
    client = AasHttpClient(BaseUrl=http_server.base_url, TrustEnv=False)
    client.initialize(request_auth=MarkerAuth())
    session = client.get_session()
    try:
        with pytest.raises((TypeError, ValueError)):
            client.initialize(request_auth=auth)
        assert client.get_session() is session
        assert client.get_auth_method() == AuthMethod.custom
        assert http_server.requests == []
        assert client.get_root() == {"result": []}
    finally:
        session.close()


def test_new_parameter_is_keyword_only():
    entries = [AasHttpClient.initialize, SdkWrapper.__init__]
    for module in (aas_client, sdk_wrapper):
        entries.extend([module.create_by_url, module.create_by_dict, module.create_by_config])
    for entry in entries:
        parameter = inspect.signature(entry).parameters["request_auth"]
        assert parameter.kind == inspect.Parameter.KEYWORD_ONLY
        assert parameter.default is None
    assert AuthMethod.custom.value == 5
