"""Native Entra authentication errors over actual repository and registry requests."""

# ruff: noqa: S101
import pytest
import requests

from aas_http_client import AASAuthenticationError, AasHttpClient, EntraAuth, aas_client
from aas_http_client.classes.Configuration.config_classes import ClientConfiguration
from tests.test_native_entra import identity as identity  # noqa: PLC0414 -- share fake Azure fixture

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


@pytest.fixture
def native_client(identity, http_server, monkeypatch):
    _module, _credential = identity
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    client = aas_client.create_by_url(http_server.base_url, entra_auth=EntraAuth(credential_type="managed_identity", scope="scope"))
    try:
        yield client
    finally:
        client.close()


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
@pytest.mark.parametrize(("method", "path", "operation", "_legacy_result"), OPERATIONS)
@pytest.mark.parametrize("status", [401, 403])
def test_denials_escape_handlers_without_repeating_writes(native_client, http_server, caplog, method, path, operation, _legacy_result, status):
    caplog.set_level("DEBUG")
    http_server.responses[method, path] = (status, ERROR_BODY, {"X-Synthetic": MARKER})
    http_server.requests.clear()
    with pytest.raises(AASAuthenticationError) as caught:
        operation(native_client)
    assert caught.value.status_code == status
    assert vars(caught.value) == {"status_code": status}
    assert MARKER not in str(caught.value)
    assert MARKER not in caplog.text
    assert [(event["method"], event["path"].split("?")[0]) for event in http_server.requests] == [(method, path)]


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
@pytest.mark.parametrize(("method", "path", "operation", "legacy_result"), OPERATIONS)
def test_404_keeps_existing_result(native_client, http_server, method, path, operation, legacy_result):
    http_server.responses[method, path] = (404, ERROR_BODY, {})
    assert operation(native_client) == legacy_result


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
@pytest.mark.parametrize(("_method", "_path", "operation", "_legacy_result"), OPERATIONS)
def test_provider_error_prevents_send(native_client, identity, http_server, _method, _path, operation, _legacy_result):
    _module, credential = identity
    credential.get_token.side_effect = RuntimeError(MARKER)
    http_server.requests.clear()
    with pytest.raises(AASAuthenticationError) as caught:
        operation(native_client)
    assert caught.value.status_code is None
    assert MARKER not in str(caught.value)
    assert caught.value.__suppress_context__
    assert http_server.requests == []


def test_public_error_contract_and_legacy_hook_absence(http_server):
    assert issubclass(AASAuthenticationError, RuntimeError)
    assert not issubclass(AASAuthenticationError, requests.RequestException)
    client = AasHttpClient(ClientConfiguration.model_validate({"BaseUrl": http_server.base_url}))
    client.initialize()
    try:
        assert client.get_session().hooks["response"] == []
    finally:
        client.close()
