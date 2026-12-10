"""Explicit Azure 1.27.0 regression run; missing Azure is an error, never a skip.

Run separately from the Azure-free generic suite. Only public token/HTTP
boundaries are simulated; ManagedIdentityCredential selection is real.
"""

# ruff: noqa: S101
import importlib.metadata
import io
import json
import socket
import time
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from azure.core.credentials import AccessToken
from azure.identity import AzureCliCredential, ClientSecretCredential, DefaultAzureCredential, ManagedIdentityCredential, WorkloadIdentityCredential

from aas_http_client import AASAuthenticationError
from tests.test_entra_example import example as example  # noqa: PLC0414 -- share the pytest fixture

SELECTORS = (
    "AZURE_AUTHORITY_HOST",
    "AZURE_TENANT_ID",
    "AZURE_FEDERATED_TOKEN_FILE",
    "AZURE_CLIENT_ID",
    "AAS_MANAGED_IDENTITY_CLIENT_ID",
    "IDENTITY_ENDPOINT",
    "IDENTITY_HEADER",
    "IDENTITY_SERVER_THUMBPRINT",
    "IMDS_ENDPOINT",
    "MSI_ENDPOINT",
    "MSI_SECRET",
    "AZURE_POD_IDENTITY_AUTHORITY_HOST",
)
WORKLOAD = {
    "AZURE_AUTHORITY_HOST": "https://login.microsoftonline.com",
    "AZURE_TENANT_ID": "synthetic-tenant",
    "AZURE_FEDERATED_TOKEN_FILE": "/synthetic-sensitive-token-file",
}
SCOPE = "api://synthetic/.default"


@pytest.fixture
def isolated_identity(monkeypatch):
    assert importlib.metadata.version("azure-identity") == "1.27.0"
    for key in SELECTORS:
        monkeypatch.delenv(key, raising=False)
    for key, value in {"AAS_CREDENTIAL_TYPE": "managed_identity", "AAS_BASE_URL": "https://aas.synthetic/api", "AAS_SCOPE": SCOPE}.items():
        monkeypatch.setenv(key, value)
    workload = Mock(return_value=AccessToken("synthetic-workload", int(time.time()) + 3600))
    monkeypatch.setattr(WorkloadIdentityCredential, "get_token", workload)
    forbidden = Mock(side_effect=AssertionError("Unexpected credential fallback"))
    for cls in (ClientSecretCredential, DefaultAzureCredential, AzureCliCredential):
        monkeypatch.setattr(cls, "get_token", forbidden)
    traffic, unexpected = [], []

    def no_socket(*_args, **_kwargs):
        unexpected.append("socket")
        raise AssertionError("Non-simulated network access")

    monkeypatch.setattr(socket.socket, "connect", no_socket)
    monkeypatch.setattr(socket, "getaddrinfo", no_socket)

    def send(_session, request, **_kwargs):
        target = urlsplit(request.url)
        if target.hostname not in {"aas.synthetic", "identity.synthetic", "msi.synthetic", "169.254.169.254"}:
            unexpected.append(request.url)
            raise AssertionError("Non-simulated HTTP request")
        traffic.append(request)
        body = (
            {"result": []}
            if target.hostname == "aas.synthetic"
            else {
                "access_token": "synthetic-managed",
                "token_type": "Bearer",
                "expires_in": 3600,
                "expires_on": str(int(time.time()) + 3600),
                "resource": "api://synthetic",
            }
        )
        response = requests.Response()
        response.status_code = 200
        response.headers["Content-Type"] = "application/json"
        response._content = json.dumps(body).encode()  # noqa: SLF001 -- HTTP boundary fixture
        response.raw = io.BytesIO(response.content)
        response._content_consumed = True  # noqa: SLF001 -- HTTP boundary fixture
        response.request = request
        response.url = request.url
        return response

    monkeypatch.setattr(requests.Session, "send", send)
    yield workload, traffic
    forbidden.assert_not_called()
    assert unexpected == []


def set_workload(monkeypatch):
    for key, value in WORKLOAD.items():
        monkeypatch.setenv(key, value)


@pytest.mark.parametrize("explicit_id", [None, "synthetic-explicit"])
def test_raw_sdk_reproduces_workload_selection(isolated_identity, monkeypatch, explicit_id):
    workload, traffic = isolated_identity
    set_workload(monkeypatch)
    if explicit_id is None:
        monkeypatch.setenv("AZURE_CLIENT_ID", "synthetic-environment-id")
    with ManagedIdentityCredential(client_id=explicit_id) as credential:
        assert credential.get_token(SCOPE).token == "synthetic-workload"  # noqa: S105 -- synthetic token
    workload.assert_called_once()
    assert traffic == []


@pytest.mark.parametrize(("environment_id", "explicit_id"), [("synthetic-environment-id", None), (None, "synthetic-explicit"), (None, None)])
def test_example_blocks_real_sdk_workload_selection(example, isolated_identity, monkeypatch, environment_id, explicit_id):
    workload, traffic = isolated_identity
    set_workload(monkeypatch)
    if environment_id:
        monkeypatch.setenv("AZURE_CLIENT_ID", environment_id)
    if explicit_id:
        monkeypatch.setenv("AAS_MANAGED_IDENTITY_CLIENT_ID", explicit_id)
    with pytest.raises(ValueError, match="Managed Identity"):
        example.main()
    workload.assert_not_called()
    assert traffic == []


@pytest.mark.parametrize("explicit_id", [None, "synthetic-explicit"])
@pytest.mark.parametrize("old_pattern", [False, True])
def test_real_imds_selection_is_simulated(example, isolated_identity, monkeypatch, explicit_id, old_pattern):
    workload, traffic = isolated_identity
    # An environment Client ID alone must not replace the explicit application choice.
    monkeypatch.setenv("AZURE_CLIENT_ID", "synthetic-unselected")
    if old_pattern:
        monkeypatch.setenv("AZURE_TENANT_ID", WORKLOAD["AZURE_TENANT_ID"])
        monkeypatch.setenv("AZURE_FEDERATED_TOKEN_FILE", WORKLOAD["AZURE_FEDERATED_TOKEN_FILE"])
    if explicit_id:
        monkeypatch.setenv("AAS_MANAGED_IDENTITY_CLIENT_ID", explicit_id)
    example.main()
    workload.assert_not_called()
    tokens = [r for r in traffic if urlsplit(r.url).hostname == "169.254.169.254"]
    assert tokens
    for request in tokens:
        params = parse_qs(urlsplit(request.url).query)
        assert params.get("client_id") == ([explicit_id] if explicit_id else None)
    assert len([r for r in traffic if urlsplit(r.url).hostname == "aas.synthetic"]) == 2


@pytest.mark.parametrize(
    ("endpoint", "explicit_id"),
    [("IDENTITY_ENDPOINT", None), ("IDENTITY_ENDPOINT", "synthetic-explicit"), ("MSI_ENDPOINT", None), ("MSI_ENDPOINT", "synthetic-explicit")],
)
def test_real_hosting_selection_precedes_workload(example, isolated_identity, monkeypatch, endpoint, explicit_id):
    workload, traffic = isolated_identity
    set_workload(monkeypatch)
    host = "identity.synthetic" if endpoint == "IDENTITY_ENDPOINT" else "msi.synthetic"
    monkeypatch.setenv(endpoint, "http://" + host + "/token")
    if endpoint == "IDENTITY_ENDPOINT":
        monkeypatch.setenv("IDENTITY_HEADER", "synthetic-hosting-header")
    if endpoint == "MSI_ENDPOINT" and explicit_id:
        monkeypatch.setenv("MSI_SECRET", "synthetic-ml-header")
    if explicit_id:
        monkeypatch.setenv("AAS_MANAGED_IDENTITY_CLIENT_ID", explicit_id)
    example.main()
    workload.assert_not_called()
    token_requests = [r for r in traffic if urlsplit(r.url).hostname == host]
    assert token_requests
    if explicit_id:
        # Azure ML uses the legacy clientid query key; App Service uses client_id.
        key = "clientid" if endpoint == "MSI_ENDPOINT" else "client_id"
        assert parse_qs(urlsplit(token_requests[0].url).query)[key] == [explicit_id]
    assert all(r.headers["Authorization"] == "Bearer synthetic-managed" for r in traffic if urlsplit(r.url).hostname == "aas.synthetic")


def test_incomplete_hosting_does_not_fall_back(example, isolated_identity, monkeypatch):
    workload, traffic = isolated_identity
    set_workload(monkeypatch)
    monkeypatch.setenv("IDENTITY_ENDPOINT", "http://identity.synthetic/token")
    with pytest.raises(AASAuthenticationError):
        example.main()
    workload.assert_not_called()
    assert traffic == []


@pytest.mark.parametrize("endpoint", ["IDENTITY_ENDPOINT", "MSI_ENDPOINT"])
def test_hosting_token_failure_never_changes_identity(example, isolated_identity, monkeypatch, endpoint):
    workload, traffic = isolated_identity
    set_workload(monkeypatch)
    host = "identity.synthetic" if endpoint == "IDENTITY_ENDPOINT" else "msi.synthetic"
    monkeypatch.setenv(endpoint, "http://" + host + "/token")
    monkeypatch.setenv("IDENTITY_HEADER", "synthetic-header")
    original_send = requests.Session.send

    def reject(session, request, **kwargs):
        response = original_send(session, request, **kwargs)
        response.status_code = 400
        response._content = b'{"error":"synthetic-hosting-failure"}'  # noqa: SLF001 -- HTTP boundary fixture
        return response

    monkeypatch.setattr(requests.Session, "send", reject)
    with pytest.raises(AASAuthenticationError):
        example.main()
    workload.assert_not_called()
    assert traffic
    assert all(urlsplit(request.url).hostname == host for request in traffic)
