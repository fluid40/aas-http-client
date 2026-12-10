"""Native factory integration using actual Azure selection and isolated HTTP."""

# ruff: noqa: S101
import time
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest
import requests
from azure.core.credentials import AccessToken
from azure.identity import ClientSecretCredential, ManagedIdentityCredential

from aas_http_client import AuthMethod, EntraConfig, aas_client
from tests.test_entra_identity_azure import isolated_identity as isolated_identity  # noqa: PLC0414 -- reuse the network-isolated SDK fixture

SCOPE = "api://synthetic/.default"


@pytest.mark.parametrize("hosting", ["imds", "app-service", "cloud-shell"])
@pytest.mark.parametrize("explicit_id", [None, "synthetic-explicit"])
def test_native_real_managed_identity(isolated_identity, monkeypatch, hosting, explicit_id):
    workload, traffic = isolated_identity
    if hosting == "cloud-shell" and explicit_id:
        monkeypatch.setenv("MSI_SECRET", "synthetic-ml-header")
    if hosting != "imds":
        for key, value in {
            "AZURE_AUTHORITY_HOST": "https://login.microsoftonline.com",
            "AZURE_TENANT_ID": "synthetic-tenant",
            "AZURE_FEDERATED_TOKEN_FILE": "/synthetic-unused-token",
        }.items():
            monkeypatch.setenv(key, value)
        key = "IDENTITY_ENDPOINT" if hosting == "app-service" else "MSI_ENDPOINT"
        host = "identity.synthetic" if hosting == "app-service" else "msi.synthetic"
        monkeypatch.setenv(key, "http://" + host + "/token")
        monkeypatch.setenv("IDENTITY_HEADER", "synthetic-header")
    settings = EntraConfig(credential_type="managed_identity", scope=SCOPE, managed_identity_client_id=explicit_id)
    client = aas_client.create_by_url("https://aas.synthetic/api", entra_config=settings, trust_env=False)
    credential = client.get_session().auth.credential
    close = Mock(wraps=credential.close)
    monkeypatch.setattr(credential, "close", close)
    try:
        assert client.get_auth_method() == AuthMethod.entra
        assert isinstance(credential, ManagedIdentityCredential)
        assert client.get_root() == {"result": []}
        workload.assert_not_called()
        assert all(r.headers["Authorization"] == "Bearer synthetic-managed" for r in traffic if urlsplit(r.url).hostname == "aas.synthetic")
    finally:
        client.close()
        client.close()
    close.assert_called_once_with()


def test_native_actual_client_secret_class_and_cleanup(isolated_identity, monkeypatch):
    workload, traffic = isolated_identity
    token = AccessToken("synthetic-secret-token", int(time.time()) + 3600)
    get_token = Mock(return_value=token)
    monkeypatch.setattr(ClientSecretCredential, "get_token", get_token)
    settings = EntraConfig(
        credential_type="client_secret",
        scope=SCOPE,
        tenant_id="00000000-0000-0000-0000-000000000001",
        client_id="00000000-0000-0000-0000-000000000002",
    )
    client = aas_client.create_by_url("https://aas.synthetic/api", entra_config=settings, entra_client_secret="synthetic-secret")  # noqa: S106
    credential = client.get_session().auth.credential
    close = Mock(wraps=credential.close)
    monkeypatch.setattr(credential, "close", close)
    try:
        assert isinstance(credential, ClientSecretCredential)
        assert client.get_root() == {"result": []}
        get_token.assert_called_with(SCOPE)
        workload.assert_not_called()
        assert all(r.headers["Authorization"] == "Bearer synthetic-secret-token" for r in traffic)
    finally:
        client.close()
    close.assert_called_once_with()


@pytest.mark.parametrize("explicit_id", [None, "synthetic-explicit"])
def test_native_workload_guard_precedes_real_constructor(isolated_identity, monkeypatch, explicit_id):
    workload, traffic = isolated_identity
    for key in ("AZURE_AUTHORITY_HOST", "AZURE_TENANT_ID", "AZURE_FEDERATED_TOKEN_FILE"):
        monkeypatch.setenv(key, "synthetic-value")
    settings = EntraConfig(credential_type="managed_identity", scope=SCOPE, managed_identity_client_id=explicit_id)
    with pytest.raises(ValueError, match="Workload Identity"):
        aas_client.create_by_url("https://aas.synthetic/api", entra_config=settings)
    workload.assert_not_called()
    assert traffic == []


def test_native_real_token_transport_settings(isolated_identity, monkeypatch):
    workload, _traffic = isolated_identity
    workload.assert_not_called()
    original_send = requests.Session.send
    seen = []

    def observe(session, request, **kwargs):
        seen.append((request.url, session.trust_env, kwargs))
        return original_send(session, request, **kwargs)

    monkeypatch.setattr(requests.Session, "send", observe)
    client = aas_client.create_by_url(
        "https://aas.synthetic/api",
        entra_config=EntraConfig(credential_type="managed_identity", scope=SCOPE),
        trust_env=False,
        time_out=17,
        http_proxy="http://proxy.synthetic",
        https_proxy="http://proxy.synthetic",
    )
    try:
        token_calls = [entry for entry in seen if urlsplit(entry[0]).hostname == "169.254.169.254"]
        assert token_calls
        for _url, trust_env, kwargs in token_calls:
            assert trust_env is False
            assert kwargs["verify"] is True
            assert kwargs["timeout"] == (17, 17)
            assert kwargs["proxies"]["http"] == "http://proxy.synthetic"
    finally:
        client.close()
