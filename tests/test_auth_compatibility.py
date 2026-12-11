"""Legacy authentication behavior; known limitations are not safety promises."""

# Test assertions intentionally use Python's assert statement.
# ruff: noqa: S101

import base64
import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest

from aas_http_client import AASConnectionError, AasHttpClient, AuthMethod, SdkWrapper, aas_client, sdk_wrapper
from aas_http_client.classes.Configuration.config_classes import ClientConfiguration

FACTORIES = [
    pytest.param(aas_client, "url", id="client-url"),
    pytest.param(aas_client, "dict", id="client-dict"),
    pytest.param(aas_client, "config", id="client-config"),
    pytest.param(sdk_wrapper, "url", id="wrapper-url"),
    pytest.param(sdk_wrapper, "dict", id="wrapper-dict"),
    pytest.param(sdk_wrapper, "config", id="wrapper-config"),
    pytest.param(sdk_wrapper, "constructor", id="wrapper-constructor"),
]


@pytest.fixture(params=["none", "basic", "bearer", "oauth"])
def auth_case(request, http_server):
    mode = request.param
    username = "synthetic-user" if mode == "basic" else ""
    password = "synthetic-password" if mode == "basic" else ""
    client_id = "synthetic-client" if mode == "oauth" else ""
    secret = "synthetic-secret" if mode == "oauth" else ""
    token_url = f"{http_server.base_url}/token" if mode == "oauth" else ""
    bearer = "synthetic-bearer" if mode == "bearer" else ""
    return {
        "mode": mode,
        "username": username,
        "client_id": client_id,
        "token_url": token_url,
        "secrets": (password, secret, bearer),
        "method": {"none": AuthMethod.No, "basic": AuthMethod.basic_auth, "bearer": AuthMethod.bearer, "oauth": AuthMethod.o_auth}[mode],
        "header": {
            "none": None,
            "basic": "Basic " + base64.b64encode(b"synthetic-user:synthetic-password").decode("ascii"),
            "bearer": "Bearer synthetic-bearer",
            "oauth": "Bearer synthetic-token-1",
        }[mode],
        "configuration": {
            "BaseUrl": http_server.base_url + "/",
            "TimeOut": 7,
            "ConnectionTimeOut": 2,
            "TrustEnv": False,
            "EncodedIds": False,
            "AuthenticationSettings": {
                "BasicAuth": {"Username": username},
                "OAuth": {"ClientId": client_id, "TokenUrl": token_url},
                "BearerAuth": {},
            },
        },
    }


@pytest.fixture
def legacy_client(auth_case):
    client = aas_client.create_by_dict(auth_case["configuration"] | {"EncodedIds": True}, *auth_case["secrets"])
    try:
        yield client
    finally:
        client.get_session().close()


@pytest.mark.parametrize(("module", "factory"), FACTORIES)
def test_factories_preserve_positional_arguments(module, factory, auth_case, http_server, tmp_path):
    configuration = auth_case["configuration"]
    secrets = auth_case["secrets"]
    if factory == "url":
        result = module.create_by_url(
            configuration["BaseUrl"],
            auth_case["username"],
            secrets[0],
            auth_case["client_id"],
            secrets[1],
            auth_case["token_url"],
            secrets[2],
            "",
            "",
            7,
            2,
            # These existing boolean positions are part of the compatibility test.
            True,  # noqa: FBT003
            False,  # noqa: FBT003
            False,  # noqa: FBT003
        )
    elif factory == "dict":
        result = module.create_by_dict(configuration, *secrets)
    elif factory == "config":
        path = tmp_path / "synthetic-config.json"
        path.write_text(json.dumps(configuration), encoding="utf-8")
        result = module.create_by_config(path, *secrets)
    else:
        result = SdkWrapper(configuration, *secrets)

    client = result.get_client() if isinstance(result, SdkWrapper) else result
    try:
        assert isinstance(client, AasHttpClient)
        assert client.get_auth_method() == auth_case["method"]
        assert client.base_url == http_server.base_url
        assert (client.time_out, client.connection_time_out, client.encoded_ids) == (7, 2, False)
        assert client.get_session().trust_env is False
        assert client.get_session().verify is True
        assert client.get_root() == {"result": []}
        api_requests = [event for event in http_server.requests if event["path"] != "/token"]
        assert [event["path"] for event in api_requests] == ["/shells", "/shells"]
        assert [event["authorization"] for event in api_requests] == [auth_case["header"]] * 2
        token_requests = [event for event in http_server.requests if event["path"] == "/token"]
        assert len(token_requests) == (1 if auth_case["mode"] == "oauth" else 0)
        if token_requests:
            assert http_server.requests[0] == token_requests[0]
            assert token_requests[0]["method"] == "POST"
            assert parse_qs(token_requests[0]["body"].decode()) == {"grant_type": ["client_credentials"]}
            expected_basic = "Basic " + base64.b64encode(b"synthetic-client:synthetic-secret").decode("ascii")
            assert token_requests[0]["authorization"] == expected_basic
    finally:
        client.get_session().close()


@pytest.mark.parametrize(("module", "factory"), FACTORIES)
def test_defaults_need_no_auth_configuration(module, factory, http_server, tmp_path):
    configuration = {"BaseUrl": http_server.base_url}
    if factory == "url":
        result = module.create_by_url(http_server.base_url)
    elif factory == "dict":
        result = module.create_by_dict(configuration)
    elif factory == "config":
        path = tmp_path / "minimal-config.json"
        path.write_text(json.dumps(configuration), encoding="utf-8")
        result = module.create_by_config(path)
    else:
        result = SdkWrapper(configuration)

    client = result.get_client() if isinstance(result, SdkWrapper) else result
    try:
        assert client.get_auth_method() == AuthMethod.No
        assert client.time_out == 200
        assert client.connection_time_out == (60 if factory == "url" else 100)
        assert client.encoded_ids is True
        assert client.get_session().verify is True
        assert client.get_session().trust_env is True
        assert [(event["method"], event["path"], event["authorization"]) for event in http_server.requests] == [("GET", "/shells", None)]
    finally:
        client.get_session().close()


def test_direct_initialization_keeps_one_shared_session(auth_case, http_server):
    client = AasHttpClient(ClientConfiguration.model_validate(auth_case["configuration"]))
    assert client.get_session() is None
    client.auth_settings.basic_auth.set_password(auth_case["secrets"][0])
    client.auth_settings.o_auth.set_client_secret(auth_case["secrets"][1])
    client.auth_settings.bearer_auth.set_token(auth_case["secrets"][2])
    try:
        client.initialize()
        assert http_server.requests == []
        assert client.get_auth_method() == auth_case["method"]
        for api in (client.shells, client.submodels, client.shell_registry, client.submodel_registry, client.experimental):
            assert api._session is client.get_session()  # noqa: SLF001 -- verify the existing shared transport
        assert client.get_root() == {"result": []}
        assert http_server.requests[-1]["authorization"] == auth_case["header"]
    finally:
        if client.get_session() is not None:
            client.get_session().close()


@pytest.mark.parametrize(("with_oauth", "expected"), [(True, AuthMethod.o_auth), (False, AuthMethod.basic_auth)])
def test_existing_native_auth_priority(http_server, with_oauth, expected):
    configuration = {
        "BaseUrl": http_server.base_url,
        "TrustEnv": False,
        "AuthenticationSettings": {
            "BasicAuth": {"Username": "synthetic-user"},
            "OAuth": {"ClientId": "synthetic-client", "TokenUrl": f"{http_server.base_url}/token"},
        },
    }
    client = aas_client.create_by_dict(configuration, "synthetic-password", "synthetic-secret" if with_oauth else "", "synthetic-bearer")
    try:
        assert client.get_auth_method() == expected
        expected_header = "Bearer synthetic-token-1" if with_oauth else "Basic " + base64.b64encode(b"synthetic-user:synthetic-password").decode()
        assert http_server.requests[-1]["authorization"] == expected_header
    finally:
        client.get_session().close()


@pytest.mark.parametrize("status", [401, 403, 404])
def test_legacy_repository_denials_remain_none_or_false(legacy_client, http_server, status):
    # This records legacy behavior, including the inability to distinguish auth
    # denials from absent objects. Custom Auth will have a separate contract.
    for method, path in [("GET", "/shells/id"), ("PUT", "/shells/id"), ("POST", "/shells"), ("DELETE", "/shells/id")]:
        http_server.responses[method, path] = (status, {"error": "synthetic-denial"}, {})
    http_server.requests.clear()
    assert legacy_client.shells.get_asset_administration_shell_by_id("id") is None
    assert legacy_client.shells.put_asset_administration_shell_by_id("id", {"id": "synthetic"}) is False
    assert legacy_client.shells.post_asset_administration_shell({"id": "synthetic"}) is None
    assert legacy_client.shells.delete_asset_administration_shell_by_id("id") is False
    assert [event["method"] for event in http_server.requests] == ["GET", "PUT", "POST", "DELETE"]


def test_legacy_repository_success_results(legacy_client, http_server, auth_case):
    body = {"id": "synthetic-shell"}
    http_server.responses["GET", "/shells/id"] = (200, body, {})
    http_server.responses["POST", "/shells"] = (201, body, {})
    http_server.responses["PUT", "/shells/id"] = (204, b"", {})
    http_server.responses["DELETE", "/shells/id"] = (204, b"", {})
    http_server.requests.clear()
    assert legacy_client.shells.get_asset_administration_shell_by_id("id") == body
    assert legacy_client.shells.post_asset_administration_shell(body) == body
    assert legacy_client.shells.put_asset_administration_shell_by_id("id", body) is True
    assert legacy_client.shells.delete_asset_administration_shell_by_id("id") is True
    assert [event["method"] for event in http_server.requests] == ["GET", "POST", "PUT", "DELETE"]
    assert [event["authorization"] for event in http_server.requests] == [auth_case["header"]] * 4
    assert json.loads(http_server.requests[1]["body"]) == body
    assert json.loads(http_server.requests[2]["body"]) == body


@pytest.mark.parametrize("status", [401, 403, 404])
def test_legacy_generic_endpoint_status_results(legacy_client, http_server, status):
    error_body = {"error": "synthetic-denial"}
    for method in ("GET", "PUT", "POST", "PATCH", "DELETE"):
        http_server.responses[method, "/endpoint"] = (status, error_body, {})
    http_server.requests.clear()
    url = f"{http_server.base_url}/endpoint"
    assert legacy_client.get_endpoint(url) is None
    # Generic write methods currently return decoded error bodies.
    assert legacy_client.put_endpoint(url, {}) == error_body
    assert legacy_client.post_endpoint(url, {}) == error_body
    assert legacy_client.patch_endpoint(url, {}) == error_body
    assert legacy_client.delete_endpoint(url) == error_body
    assert [event["method"] for event in http_server.requests] == ["GET", "PUT", "POST", "PATCH", "DELETE"]


def test_legacy_generic_endpoint_success_results(legacy_client, http_server):
    http_server.responses["POST", "/endpoint"] = (201, {}, {})
    http_server.responses["PATCH", "/endpoint"] = (204, b"", {})
    http_server.responses["DELETE", "/endpoint"] = (204, b"", {})
    url = f"{http_server.base_url}/endpoint"
    assert legacy_client.get_endpoint(url) == {"result": []}
    assert legacy_client.put_endpoint(url, {}) is None
    assert legacy_client.post_endpoint(url, {}) is None
    assert legacy_client.patch_endpoint(url, {}) is None
    assert legacy_client.delete_endpoint(url) is None


@pytest.mark.parametrize("status", [401, 403, 404])
def test_legacy_probe_reports_connection_error_after_four_routes(legacy_client, http_server, status):
    paths = ["/shells", "/submodels", "/shell-descriptors", "/submodel-descriptors"]
    for path in paths:
        http_server.responses["GET", path] = (status, {}, {})
    http_server.requests.clear()
    with pytest.raises(AASConnectionError) as error:
        legacy_client.get_root()
    assert error.value.status_code == status
    assert set(error.value.errors) == {status}
    assert [event["path"] for event in http_server.requests] == paths


@pytest.mark.parametrize("successful_route", ["/shells", "/submodels", "/shell-descriptors", "/submodel-descriptors"])
def test_factory_bootstrap_falls_back_to_available_api(http_server, successful_route):
    paths = ["/shells", "/submodels", "/shell-descriptors", "/submodel-descriptors"]
    for path in paths:
        http_server.responses["GET", path] = (200 if path == successful_route else 404, {"result": []}, {})
    client = aas_client.create_by_url(http_server.base_url, trust_env=False)
    try:
        assert [event["path"] for event in http_server.requests] == paths[: paths.index(successful_route) + 1]
    finally:
        client.get_session().close()


def test_native_auth_enum_values_stay_compatible():
    assert {name: AuthMethod[name].value for name in ("No", "basic_auth", "o_auth", "bearer")} == {"No": 1, "basic_auth": 2, "o_auth": 3, "bearer": 4}


@pytest.mark.parametrize("module", [aas_client, sdk_wrapper], ids=["client", "wrapper"])
def test_invalid_json_config_returns_none_without_requests(module, http_server, tmp_path):
    path = tmp_path / "invalid-config.json"
    path.write_text("{", encoding="utf-8")
    assert module.create_by_config(path) is None
    assert http_server.requests == []


def test_native_oauth_caches_and_replaces_tokens(http_server, monkeypatch):
    configuration = {
        "BaseUrl": http_server.base_url,
        "TrustEnv": False,
        "AuthenticationSettings": {"OAuth": {"ClientId": "synthetic-client", "TokenUrl": f"{http_server.base_url}/token"}},
    }
    client = aas_client.create_by_dict(configuration, "", "synthetic-secret")
    try:
        assert client.set_token() == "synthetic-token-1"
        assert client.shells.get_asset_administration_shell_by_id("id") == {"result": []}
        assert len([event for event in http_server.requests if event["path"] == "/token"]) == 1
        http_server.responses["POST", "/token"] = (200, {"access_token": "synthetic-token-2", "token_type": "Bearer", "expires_in": 14400}, {})
        # Advance only the client's clock; do not sleep or change server/log clocks.
        monkeypatch.setattr(aas_client, "time", SimpleNamespace(time=lambda: time.time() + 7200))
        assert client.shells.get_asset_administration_shell_by_id("id") == {"result": []}
        assert http_server.requests[-1]["authorization"] == "Bearer synthetic-token-2"
        assert client.set_token() == "synthetic-token-2"
        assert len([event for event in http_server.requests if event["path"] == "/token"]) == 2
    finally:
        client.get_session().close()


def test_native_oauth_failed_renewal_retains_old_header(http_server, monkeypatch):
    """Characterize an existing limitation; do not promise this for Custom Auth."""
    configuration = {
        "BaseUrl": http_server.base_url,
        "TrustEnv": False,
        "AuthenticationSettings": {"OAuth": {"ClientId": "synthetic-client", "TokenUrl": f"{http_server.base_url}/token"}},
    }
    client = aas_client.create_by_dict(configuration, "", "synthetic-secret")
    try:
        http_server.responses["POST", "/token"] = (400, {"error": "synthetic-token-failure"}, {})
        monkeypatch.setattr(aas_client, "time", SimpleNamespace(time=lambda: time.time() + 7200))
        http_server.requests.clear()
        assert client.shells.get_asset_administration_shell_by_id("id") == {"result": []}
        assert [event["path"] for event in http_server.requests] == ["/token", "/shells/id"]
        assert http_server.requests[-1]["authorization"] == "Bearer synthetic-token-1"
    finally:
        client.get_session().close()


def test_local_fixture_records_uploads_and_redirects(legacy_client, http_server):
    path = "/shells/id/asset-information/thumbnail"
    http_server.responses["PUT", path] = (204, b"", {})
    http_server.responses["GET", "/redirect"] = (302, b"", {"Location": "/destination"})
    http_server.requests.clear()
    assert legacy_client.shells.put_thumbnail_aas_repository_stream("id", "synthetic.png", b"synthetic-image", "image/png")
    upload = http_server.requests[0]
    assert upload["method"] == "PUT"
    assert upload["path"] == path + "?fileName=synthetic.png"
    assert upload["content_type"].startswith("multipart/form-data; boundary=")
    assert b'filename="synthetic.png"' in upload["body"]
    assert b"Content-Type: image/png" in upload["body"]
    assert b"synthetic-image" in upload["body"]
    assert legacy_client.get_endpoint(f"{http_server.base_url}/redirect") == {"result": []}
    assert [event["path"] for event in http_server.requests[1:]] == ["/redirect", "/destination"]


@pytest.mark.parametrize(
    "entry",
    [
        aas_client.create_by_url,
        aas_client.create_by_dict,
        aas_client.create_by_config,
        sdk_wrapper.create_by_url,
        sdk_wrapper.create_by_dict,
        sdk_wrapper.create_by_config,
        SdkWrapper,
        AasHttpClient.initialize,
    ],
)
def test_only_configured_authentication_is_public(entry):
    import inspect  # noqa: PLC0415 -- signature regression check

    assert "request_auth" not in inspect.signature(entry).parameters
    assert set(AuthMethod.__members__) == {"No", "basic_auth", "o_auth", "bearer", "entra"}
