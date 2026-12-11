"""Exercise native Entra request policy without installing Azure Identity."""

# ruff: noqa: S101
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from requests import Request

from aas_http_client import AASAuthenticationError, AasHttpClient, EntraAuth, aas_client
from aas_http_client.classes.client.implementations.entra_auth import EntraAuth as EntraRequestAuth
from tests.test_native_entra import identity as identity  # noqa: PLC0414 -- share fake Azure fixture


@pytest.fixture
def credential():
    return Mock(get_token=Mock(return_value=SimpleNamespace(token="synthetic-policy", expires_on=time.time() + 3600)))  # noqa: S106 -- synthetic token


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
def test_policy_uses_real_https_and_current_credential_token(identity, http_server, monkeypatch):
    _module, credential = identity
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    base = http_server.base_url + "/api"
    client = aas_client.create_by_url(base, entra_auth=EntraAuth(credential_type="managed_identity", scope="api://synthetic/.default"))
    try:
        credential.get_token.return_value.token = "synthetic-next"  # noqa: S105 -- synthetic token
        assert client.get_endpoint(base + "/submodels?limit=1") == {"result": []}
        assert [event["authorization"] for event in http_server.requests] == ["Bearer synthetic-native", "Bearer synthetic-next"]
        credential.get_token.side_effect = RuntimeError("synthetic-sensitive-error")
        with pytest.raises(AASAuthenticationError) as caught:
            client.get_root()
        assert "synthetic-sensitive-error" not in str(caught.value)
        assert caught.value.__suppress_context__
        assert len(http_server.requests) == 2
        assert credential.get_token.call_args.args == ("api://synthetic/.default",)
    finally:
        client.close()
    credential.close.assert_called_once_with()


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
def test_policy_rejects_bad_base_targets(credential, url):
    with pytest.raises(ValueError, match="HTTPS API target"):
        EntraRequestAuth(credential, "api://synthetic/.default", url)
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
def test_policy_refuses_foreign_target_before_token_and_header(credential, url):
    auth = EntraRequestAuth(credential, "api://synthetic/.default", "https://example.invalid/api")
    request = Request("GET", url, headers={"Authorization": "synthetic-stale"}).prepare()
    with pytest.raises(AASAuthenticationError):
        auth(request)
    assert "Authorization" not in request.headers
    credential.get_token.assert_not_called()


@pytest.mark.parametrize("token", ["", "contains space", "line\nbreak", "nonascii-\u00e4", None])
def test_policy_rejects_unusable_tokens(credential, token):
    credential.get_token.return_value.token = token
    auth = EntraRequestAuth(credential, "scope", "https://example.invalid/api")
    with pytest.raises(AASAuthenticationError):
        auth(Request("GET", "https://example.invalid/api/x").prepare())


def test_policy_rejects_expiring_token(credential):
    credential.get_token.return_value.expires_on = time.time() + 5
    auth = EntraRequestAuth(credential, "scope", "https://example.invalid/api")
    with pytest.raises(AASAuthenticationError):
        auth(Request("GET", "https://example.invalid/api/x").prepare())


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_policy_refuses_real_https_redirects(identity, http_server, monkeypatch, status):
    _module, _credential = identity
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    http_server.responses["GET", "/redirect"] = (status, {}, {"Location": "https://other.invalid/stolen"})
    client = aas_client.create_by_url(http_server.base_url, entra_auth=EntraAuth(credential_type="managed_identity", scope="scope"))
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
def test_native_factory_selects_one_credential_and_closes_after_client(identity, http_server, monkeypatch, kind, denied):
    module, credential = identity
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    settings = EntraAuth(
        credential_type=kind,
        scope="api://synthetic/.default",
        **(
            {"tenant_id": "synthetic-tenant", "client_id": "synthetic-client"}
            if kind == "client_secret"
            else {"managed_identity_client_id": "synthetic-mi"}
        ),
    )
    events = []
    close = AasHttpClient.close

    def close_client(client):
        if client.get_session() is not None:
            events.append("client")
        close(client)

    monkeypatch.setattr(AasHttpClient, "close", close_client)
    credential.close.side_effect = lambda: events.append("credential")

    def connect():
        client = aas_client.create_by_url(
            http_server.base_url,
            entra_auth=settings,
            entra_client_secret="synthetic-secret" if kind == "client_secret" else "",
        )
        try:
            client.get_root()
        finally:
            client.close()

    if denied:
        http_server.responses["GET", "/shells"] = (403, {}, {})
        with pytest.raises(AASAuthenticationError):
            connect()
    else:
        connect()
    assert events == ["client", "credential"]
    if kind == "client_secret":
        assert module.ClientSecretCredential.call_count == 1
        options = module.ClientSecretCredential.call_args.kwargs
        assert options["tenant_id"] == "synthetic-tenant"
        assert options["client_id"] == "synthetic-client"
        assert options["client_secret"] == "synthetic-secret"  # noqa: S105 -- synthetic test input
        module.ManagedIdentityCredential.assert_not_called()
    else:
        assert module.ManagedIdentityCredential.call_count == 1
        assert module.ManagedIdentityCredential.call_args.kwargs["client_id"] == "synthetic-mi"
        module.ClientSecretCredential.assert_not_called()
    credential.close.assert_called_once_with()
