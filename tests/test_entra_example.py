"""Exercise the standalone Entra example without installing Azure Identity."""

# ruff: noqa: S101
import importlib.util
import sys
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
from requests import Request

from aas_http_client import AASAuthenticationError, AasHttpClient, aas_client


@pytest.fixture
def example():
    path = Path(__file__).resolve().parents[1] / "examples" / "entra_auth.py"
    spec = importlib.util.spec_from_file_location("standalone_entra_example", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def credential():
    return Mock(get_token=Mock(return_value=SimpleNamespace(token="synthetic-example", expires_on=time.time() + 3600)))  # noqa: S106 -- synthetic token


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
def test_example_uses_real_https_and_current_credential_token(example, credential, http_server, monkeypatch):
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    base = http_server.base_url + "/api"
    auth = example.EntraAuth(credential, "api://synthetic/.default", base)
    client = aas_client.create_by_url(base, request_auth=auth)
    try:
        credential.get_token.return_value.token = "synthetic-next"  # noqa: S105 -- synthetic token
        assert client.get_endpoint(base + "/submodels?limit=1") == {"result": []}
        assert [event["authorization"] for event in http_server.requests] == ["Bearer synthetic-example", "Bearer synthetic-next"]
        credential.get_token.side_effect = RuntimeError("synthetic-sensitive-error")
        with pytest.raises(AASAuthenticationError) as caught:
            client.get_root()
        assert "synthetic-sensitive-error" not in str(caught.value)
        assert caught.value.__suppress_context__
        assert len(http_server.requests) == 2
        assert credential.get_token.call_args.args == ("api://synthetic/.default",)
    finally:
        client.close()
    credential.close.assert_not_called()


@pytest.mark.parametrize(
    "url",
    [
        "http://example.invalid/api",
        "https://user:password@example.invalid/api",
        "https://example.invalid/api?x=1",
        "https://example.invalid/api#fragment",
        "https://example.invalid/%252e",
        "https://example.invalid/api/../other",
    ],
)
def test_example_rejects_bad_base_targets(example, credential, url):
    with pytest.raises(ValueError, match="HTTPS API target"):
        example.EntraAuth(credential, "api://synthetic/.default", url)
    credential.get_token.assert_not_called()


@pytest.mark.parametrize(
    "url",
    [
        "http://example.invalid/api/x",
        "https://other.invalid/api/x",
        "https://example.invalid:444/api/x",
        "https://example.invalid/api2/x",
        "https://example.invalid/api/%2e%2e/x",
        "https://example.invalid/api/%255cx",
        "https://user@example.invalid/api/x",
    ],
)
def test_example_refuses_foreign_target_before_token_and_header(example, credential, url):
    auth = example.EntraAuth(credential, "api://synthetic/.default", "https://example.invalid/api")
    request = Request("GET", url, headers={"Authorization": "synthetic-stale"}).prepare()
    with pytest.raises(AASAuthenticationError):
        auth(request)
    assert "Authorization" not in request.headers
    credential.get_token.assert_not_called()


@pytest.mark.parametrize("token", ["", "contains space", "line\nbreak", "nonascii-\u00e4", None])
def test_example_rejects_unusable_tokens(example, credential, token):
    credential.get_token.return_value.token = token
    auth = example.EntraAuth(credential, "scope", "https://example.invalid/api")
    with pytest.raises(AASAuthenticationError):
        auth(Request("GET", "https://example.invalid/api/x").prepare())


def test_example_rejects_expiring_token(example, credential):
    credential.get_token.return_value.expires_on = time.time() + 5
    auth = example.EntraAuth(credential, "scope", "https://example.invalid/api")
    with pytest.raises(AASAuthenticationError):
        auth(Request("GET", "https://example.invalid/api/x").prepare())


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_example_refuses_real_https_redirects(example, credential, http_server, monkeypatch, status):
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    auth = example.EntraAuth(credential, "scope", http_server.base_url)
    http_server.responses["GET", "/redirect"] = (status, {}, {"Location": "https://other.invalid/stolen"})
    client = aas_client.create_by_url(http_server.base_url, request_auth=auth)
    try:
        http_server.requests.clear()
        with pytest.raises(AASAuthenticationError):
            client.get_endpoint(http_server.base_url + "/redirect")
        assert [event["path"] for event in http_server.requests] == ["/redirect"]
    finally:
        client.close()


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
@pytest.mark.parametrize("kind", ["client_secret", "managed_identity"])
@pytest.mark.parametrize("denied", [False, True])
def test_main_selects_one_credential_and_closes_after_client(example, credential, http_server, monkeypatch, kind, denied):
    # Do not let a developer/hosting environment select an unintended identity.
    for key in ("AZURE_AUTHORITY_HOST", "AZURE_FEDERATED_TOKEN_FILE", "IDENTITY_ENDPOINT", "MSI_ENDPOINT"):
        monkeypatch.delenv(key, raising=False)
    azure = ModuleType("azure")
    identity = ModuleType("azure.identity")
    identity.ClientSecretCredential = Mock(return_value=credential)
    identity.ManagedIdentityCredential = Mock(return_value=credential)
    azure.identity = identity
    monkeypatch.setitem(sys.modules, "azure", azure)
    monkeypatch.setitem(sys.modules, "azure.identity", identity)
    for key, value in {
        "AAS_BASE_URL": http_server.base_url,
        "AAS_SCOPE": "api://synthetic/.default",
        "AAS_CREDENTIAL_TYPE": kind,
        "AZURE_TENANT_ID": "synthetic-tenant",
        "AZURE_CLIENT_ID": "synthetic-client",
        "AZURE_CLIENT_SECRET": "synthetic-secret",
        "AAS_MANAGED_IDENTITY_CLIENT_ID": "synthetic-mi",
        "REQUESTS_CA_BUNDLE": http_server.ca_file,
    }.items():
        monkeypatch.setenv(key, value)
    events = []
    close = AasHttpClient.close

    def close_client(client):
        if client.get_session() is not None:
            events.append("client")
        close(client)

    monkeypatch.setattr(AasHttpClient, "close", close_client)
    credential.close.side_effect = lambda: events.append("credential")
    if denied:
        http_server.responses["GET", "/shells"] = (403, {}, {})
        with pytest.raises(AASAuthenticationError):
            example.main()
    else:
        example.main()
    assert events == ["client", "credential"]
    if kind == "client_secret":
        identity.ClientSecretCredential.assert_called_once_with(
            tenant_id="synthetic-tenant",
            client_id="synthetic-client",
            client_secret="synthetic-secret",  # noqa: S106 -- synthetic test secret
        )
        identity.ManagedIdentityCredential.assert_not_called()
    else:
        identity.ManagedIdentityCredential.assert_called_once_with(client_id="synthetic-mi")
        identity.ClientSecretCredential.assert_not_called()
    credential.close.assert_called_once_with()
