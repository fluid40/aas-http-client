"""Azure-free identity-selection matrix for the standalone application example."""

# ruff: noqa: S101
import os
import sys
from itertools import product
from types import ModuleType
from unittest.mock import Mock

import pytest
import requests

from tests.test_entra_example import example as example  # noqa: PLC0414 -- share the pytest fixture

WORKLOAD_KEYS = ("AZURE_AUTHORITY_HOST", "AZURE_TENANT_ID", "AZURE_FEDERATED_TOKEN_FILE")
MARKER = "synthetic-sensitive-value"
SELECTORS = (
    *WORKLOAD_KEYS,
    "AZURE_CLIENT_ID",
    "AAS_MANAGED_IDENTITY_CLIENT_ID",
    "IDENTITY_ENDPOINT",
    "MSI_ENDPOINT",
    "IDENTITY_HEADER",
    "MSI_SECRET",
    "IMDS_ENDPOINT",
    "IDENTITY_SERVER_THUMBPRINT",
)


@pytest.fixture
def selection(example, monkeypatch):

    for key in SELECTORS:
        monkeypatch.delenv(key, raising=False)
    for key, value in {
        "AAS_CREDENTIAL_TYPE": "managed_identity",
        "AAS_BASE_URL": "https://aas.synthetic/api",
        "AAS_SCOPE": "api://synthetic/.default",
    }.items():
        monkeypatch.setenv(key, value)
    credential = Mock()
    identity = ModuleType("azure.identity")
    identity.ManagedIdentityCredential = Mock(return_value=credential)
    identity.ClientSecretCredential = Mock(return_value=credential)
    azure = ModuleType("azure")
    azure.identity = identity
    monkeypatch.setitem(sys.modules, "azure", azure)
    monkeypatch.setitem(sys.modules, "azure.identity", identity)
    client = Mock()
    api = Mock(return_value=client)
    monkeypatch.setattr(example.aas_client, "create_by_url", api)
    session = Mock(side_effect=AssertionError("Unexpected HTTP session"))
    monkeypatch.setattr(requests, "Session", session)
    return identity, credential, client, api, session


@pytest.mark.parametrize("values", list(product([None, "", MARKER], repeat=3)))
def test_all_workload_variable_combinations(example, selection, monkeypatch, caplog, values):
    identity, credential, client, api, session = selection
    for key, value in zip(WORKLOAD_KEYS, values, strict=True):
        if value is not None:
            monkeypatch.setenv(key, value)
    before = dict(os.environ)
    if all(values):
        with pytest.raises(ValueError, match="Managed Identity") as caught:
            example.main()
        assert MARKER not in str(caught.value)
        assert MARKER not in caplog.text
        identity.ManagedIdentityCredential.assert_not_called()
        credential.close.assert_not_called()
        client.close.assert_not_called()
        api.assert_not_called()
    else:
        example.main()
        identity.ManagedIdentityCredential.assert_called_once_with(client_id=None)
        credential.close.assert_called_once_with()
        client.close.assert_called_once_with()
    assert dict(os.environ) == before
    identity.ClientSecretCredential.assert_not_called()
    credential.get_token.assert_not_called()
    session.assert_not_called()


@pytest.mark.parametrize(("environment_id", "explicit_id"), [(MARKER, None), (None, "synthetic-explicit"), (None, None)])
@pytest.mark.parametrize(("identity_endpoint", "msi_endpoint"), [(None, None), ("", ""), (None, ""), ("", None)])
def test_complete_workload_rejected_independent_of_client_id(
    example, selection, monkeypatch, caplog, environment_id, explicit_id, identity_endpoint, msi_endpoint
):
    identity, credential, client, api, session = selection
    for key in WORKLOAD_KEYS:
        monkeypatch.setenv(key, MARKER)
    for key, value in {
        "AZURE_CLIENT_ID": environment_id,
        "AAS_MANAGED_IDENTITY_CLIENT_ID": explicit_id,
        "IDENTITY_ENDPOINT": identity_endpoint,
        "MSI_ENDPOINT": msi_endpoint,
        "AZURE_CLIENT_SECRET": MARKER,
    }.items():
        if value is not None:
            monkeypatch.setenv(key, value)
    caplog.set_level("DEBUG")
    with pytest.raises(ValueError, match="Managed Identity") as caught:
        example.main()
    assert MARKER not in str(caught.value)
    assert MARKER not in caplog.text
    identity.ManagedIdentityCredential.assert_not_called()
    identity.ClientSecretCredential.assert_not_called()
    credential.get_token.assert_not_called()
    credential.close.assert_not_called()
    client.close.assert_not_called()
    api.assert_not_called()
    session.assert_not_called()


@pytest.mark.parametrize("endpoint", ["IDENTITY_ENDPOINT", "MSI_ENDPOINT"])
@pytest.mark.parametrize("explicit_id", [None, "synthetic-explicit"])
def test_hosting_endpoint_retains_priority(example, selection, monkeypatch, endpoint, explicit_id):
    identity, credential, _client, _api, _session = selection
    for key in WORKLOAD_KEYS:
        monkeypatch.setenv(key, MARKER)
    monkeypatch.setenv(endpoint, "http://identity.synthetic/token")
    monkeypatch.setenv("IDENTITY_HEADER", "synthetic-header")
    if explicit_id:
        monkeypatch.setenv("AAS_MANAGED_IDENTITY_CLIENT_ID", explicit_id)
    example.main()
    identity.ManagedIdentityCredential.assert_called_once_with(client_id=explicit_id)
    identity.ClientSecretCredential.assert_not_called()
    credential.close.assert_called_once_with()


def test_old_incorrect_workload_pattern_is_not_rejected(example, selection, monkeypatch):
    identity, _credential, _client, _api, _session = selection
    for key in ("AZURE_TENANT_ID", "AZURE_CLIENT_ID", "AZURE_FEDERATED_TOKEN_FILE"):
        monkeypatch.setenv(key, MARKER)
    example.main()
    identity.ManagedIdentityCredential.assert_called_once_with(client_id=None)


def test_explicit_user_assigned_id_is_forwarded(example, selection, monkeypatch):
    identity, _credential, _client, _api, _session = selection
    monkeypatch.setenv("AAS_MANAGED_IDENTITY_CLIENT_ID", "synthetic-explicit")
    example.main()
    identity.ManagedIdentityCredential.assert_called_once_with(client_id="synthetic-explicit")


def test_client_secret_is_unchanged_in_workload_environment(example, selection, monkeypatch):
    identity, credential, _client, _api, _session = selection
    for key in WORKLOAD_KEYS:
        monkeypatch.setenv(key, MARKER)
    monkeypatch.setenv("AAS_CREDENTIAL_TYPE", "client_secret")
    monkeypatch.setenv("AZURE_CLIENT_ID", "synthetic-client")
    monkeypatch.setenv("AZURE_CLIENT_SECRET", MARKER)
    example.main()
    identity.ClientSecretCredential.assert_called_once_with(tenant_id=MARKER, client_id="synthetic-client", client_secret=MARKER)
    identity.ManagedIdentityCredential.assert_not_called()
    credential.close.assert_called_once_with()
