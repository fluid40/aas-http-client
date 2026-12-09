"""Custom-only auth errors across real SDK HTTP operations and caller hooks."""
# ruff: noqa: S101

import pytest
import requests
from requests.auth import AuthBase

from aas_http_client import AASAuthenticationError, AasHttpClient, aas_client

MARKER = "synthetic-sensitive-marker"
ERROR_BODY = {"error": MARKER}
OPERATIONS = [
    pytest.param("GET", "/shells/id", lambda c: c.shells.get_asset_administration_shell_by_id("id"), None, id="shell-read"),
    pytest.param("PUT", "/shells/id", lambda c: c.shells.put_asset_administration_shell_by_id("id", {}), False, id="shell-write"),
    pytest.param("POST", "/shells", lambda c: c.shells.post_asset_administration_shell({}), None, id="shell-post"),
    pytest.param("DELETE", "/shells/id", lambda c: c.shells.delete_asset_administration_shell_by_id("id"), False, id="shell-delete"),
    pytest.param("GET", "/submodels/id", lambda c: c.submodels.get_submodel_by_id("id"), None, id="submodel"),
    pytest.param(
        "GET", "/shell-descriptors/id", lambda c: c.shell_registry.get_asset_administration_shell_descriptor_by_id("id"), None, id="shell-registry"
    ),
    pytest.param("GET", "/submodel-descriptors/id", lambda c: c.submodel_registry.get_submodel_descriptor_by_id("id"), None, id="submodel-registry"),
    pytest.param("GET", "/concept-descriptions/id", lambda c: c.experimental.get_concept_description_by_id("id"), None, id="concept-read"),
    pytest.param("POST", "/concept-descriptions", lambda c: c.experimental.post_concept_description({}), False, id="concept-write"),
    pytest.param(
        "PUT",
        "/shells/id/asset-information/thumbnail",
        lambda c: c.shells.put_thumbnail_aas_repository_stream("id", "synthetic.png", b"image"),
        False,
        id="upload",
    ),
    pytest.param("GET", "/endpoint", lambda c: c.get_endpoint(c.base_url + "/endpoint"), None, id="generic-read"),
    pytest.param("PUT", "/endpoint", lambda c: c.put_endpoint(c.base_url + "/endpoint", {}), ERROR_BODY, id="generic-put"),
    pytest.param("POST", "/endpoint", lambda c: c.post_endpoint(c.base_url + "/endpoint", {}), ERROR_BODY, id="generic-post"),
    pytest.param("PATCH", "/endpoint", lambda c: c.patch_endpoint(c.base_url + "/endpoint", {}), ERROR_BODY, id="generic-patch"),
    pytest.param("DELETE", "/endpoint", lambda c: c.delete_endpoint(c.base_url + "/endpoint"), ERROR_BODY, id="generic-delete"),
]


class CallerAuth(AuthBase):
    def __init__(self):
        self.failure = None
        self.hook = None

    def __call__(self, request):
        if self.failure is not None:
            raise self.failure
        request.headers["Authorization"] = MARKER
        if self.hook is not None:
            request.register_hook("response", self.hook)
        return request


@pytest.fixture
def custom_client(http_server):
    auth = CallerAuth()
    client = aas_client.create_by_url(http_server.base_url, trust_env=False, request_auth=auth)
    try:
        yield client, auth
    finally:
        client.get_session().close()


@pytest.mark.parametrize(("method", "path", "operation", "_legacy_result"), OPERATIONS)
@pytest.mark.parametrize("status", [401, 403])
def test_denials_escape_handlers_without_repeating_writes(custom_client, http_server, caplog, method, path, operation, _legacy_result, status):
    client, _auth = custom_client
    caplog.set_level("DEBUG")
    http_server.responses[method, path] = (status, ERROR_BODY, {"X-Synthetic": MARKER})
    http_server.requests.clear()
    with pytest.raises(AASAuthenticationError) as caught:
        operation(client)
    assert caught.value.status_code == status
    assert vars(caught.value) == {"status_code": status}
    assert MARKER not in str(caught.value)
    assert MARKER not in caplog.text
    assert [(event["method"], event["path"].split("?")[0]) for event in http_server.requests] == [(method, path)]


@pytest.mark.parametrize(("method", "path", "operation", "legacy_result"), OPERATIONS)
def test_404_keeps_existing_result(custom_client, http_server, method, path, operation, legacy_result):
    client, _auth = custom_client
    http_server.responses[method, path] = (404, ERROR_BODY, {})
    assert operation(client) == legacy_result


@pytest.mark.parametrize("status", [401, 403])
def test_constructor_stops_after_first_probe(http_server, monkeypatch, status):
    http_server.responses["GET", "/shells"] = (status, ERROR_BODY, {})
    # AP4 owns constructor session cleanup; keep this test's session managed here.
    with requests.Session() as session:
        monkeypatch.setattr(aas_client.requests, "Session", lambda: session)
        with pytest.raises(AASAuthenticationError) as caught:
            aas_client.create_by_url(http_server.base_url, trust_env=False, request_auth=CallerAuth())
    assert caught.value.status_code == status
    assert [event["path"] for event in http_server.requests] == ["/shells"]


@pytest.mark.parametrize(("_method", "_path", "operation", "_legacy_result"), OPERATIONS)
def test_provider_error_before_send_preserves_identity(custom_client, http_server, _method, _path, operation, _legacy_result):
    client, auth = custom_client
    error = AASAuthenticationError()
    auth.failure = error
    http_server.requests.clear()
    with pytest.raises(AASAuthenticationError) as caught:
        operation(client)
    assert caught.value is error
    assert error.status_code is None
    assert http_server.requests == []


@pytest.mark.parametrize("at_response", [False, True])
def test_foreign_hook_error_propagates_unchanged(custom_client, http_server, at_response):
    client, auth = custom_client
    error = LookupError("synthetic-caller-error")

    def fail(_response, **_kwargs):
        raise error

    if at_response:
        auth.hook = fail
    else:
        auth.failure = error
    http_server.requests.clear()
    with pytest.raises(LookupError) as caught:
        client.get_root()
    assert caught.value is error
    assert len(http_server.requests) == (1 if at_response else 0)


@pytest.mark.parametrize("at_response", [False, True])
def test_foreign_request_exception_keeps_legacy_handler_limit(custom_client, http_server, at_response):
    client, auth = custom_client

    def fail(_response, **_kwargs):
        raise requests.RequestException("synthetic-provider-error")

    if at_response:
        auth.hook = fail
    else:
        auth.failure = requests.RequestException("synthetic-provider-error")
    http_server.requests.clear()
    assert client.shells.get_asset_administration_shell_by_id("id") is None
    assert client.shells.put_asset_administration_shell_by_id("id", {}) is False
    assert len(http_server.requests) == (2 if at_response else 0)


@pytest.mark.parametrize("close_fails", [False, True])
@pytest.mark.parametrize("status", [401, 403])
def test_denied_response_is_closed_after_caller_hook(custom_client, http_server, close_fails, status):
    client, auth = custom_client
    close_calls = []

    def observe(response, **_kwargs):
        real_close = response.close

        def close():
            close_calls.append(response.status_code)
            real_close()
            if close_fails:
                raise RuntimeError(MARKER)

        response.close = close
        return response

    auth.hook = observe
    http_server.responses["GET", "/endpoint"] = (status, ERROR_BODY, {})
    with pytest.raises(AASAuthenticationError) as caught:
        client.get_endpoint(http_server.base_url + "/endpoint")
    assert close_calls == [status]
    assert caught.value.status_code == status
    assert caught.value.__context__ is None


@pytest.mark.parametrize("final_status", [200, 401, 403])
def test_challenge_hook_runs_before_sdk_status_check(custom_client, http_server, final_status):
    client, auth = custom_client
    http_server.responses["GET", "/challenge"] = (401, {}, {})
    http_server.responses["GET", "/recovered"] = (final_status, {"result": []}, {})

    def recover(response, **kwargs):
        assert response.status_code == 401
        retry = response.request.copy()
        retry.url = http_server.base_url + "/recovered"
        response.close()
        return response.connection.send(retry, **kwargs)

    auth.hook = recover
    http_server.requests.clear()
    if final_status == 200:
        assert client.get_endpoint(http_server.base_url + "/challenge") == {"result": []}
    else:
        with pytest.raises(AASAuthenticationError) as caught:
            client.get_endpoint(http_server.base_url + "/challenge")
        assert caught.value.status_code == final_status
    assert [event["path"] for event in http_server.requests] == ["/challenge", "/recovered"]


def test_public_error_contract_and_native_hook_absence(http_server):
    assert issubclass(AASAuthenticationError, RuntimeError)
    assert not issubclass(AASAuthenticationError, requests.RequestException)
    assert not issubclass(AASAuthenticationError, requests.ConnectionError)
    client = AasHttpClient(BaseUrl=http_server.base_url)
    client.initialize()
    try:
        assert client.get_session().hooks["response"] == []
    finally:
        client.get_session().close()


def test_provider_error_stops_factory_before_bootstrap(http_server, monkeypatch):
    auth = CallerAuth()
    error = AASAuthenticationError()
    auth.failure = error
    with requests.Session() as session:
        monkeypatch.setattr(aas_client.requests, "Session", lambda: session)
        with pytest.raises(AASAuthenticationError) as caught:
            aas_client.create_by_url(http_server.base_url, trust_env=False, request_auth=auth)
    assert caught.value is error
    assert http_server.requests == []
