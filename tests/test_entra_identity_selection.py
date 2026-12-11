"""Azure-free native Managed Identity selection matrix and environment guard."""

# ruff: noqa: S101
import os
from itertools import product

import pytest

from aas_http_client import AasHttpClient, EntraAuth
from aas_http_client.classes.Configuration.config_classes import ClientConfiguration
from tests.test_native_entra import identity as identity  # noqa: PLC0414 -- share fake Azure fixture

WORKLOAD_KEYS = ("AZURE_AUTHORITY_HOST", "AZURE_TENANT_ID", "AZURE_FEDERATED_TOKEN_FILE")
MARKER = "synthetic-sensitive-value"


def initialize_native():
    client = AasHttpClient(ClientConfiguration.model_validate({"BaseUrl": "https://aas.invalid"}))
    client.auth_settings.entra = EntraAuth(
        credential_type="managed_identity", scope="scope", managed_identity_client_id=os.environ.get("AAS_MANAGED_IDENTITY_CLIENT_ID") or None
    )
    try:
        client.initialize()
    finally:
        client.close()


@pytest.mark.parametrize("values", list(product([None, "", MARKER], repeat=3)))
def test_all_workload_variable_combinations(identity, monkeypatch, caplog, values):
    module, credential = identity
    monkeypatch.delenv("AAS_MANAGED_IDENTITY_CLIENT_ID", raising=False)
    for key, value in zip(WORKLOAD_KEYS, values, strict=True):
        if value is not None:
            monkeypatch.setenv(key, value)
    before = dict(os.environ)
    if all(values):
        with pytest.raises(ValueError, match="Managed Identity") as caught:
            initialize_native()
        assert MARKER not in str(caught.value)
        assert MARKER not in caplog.text
        module.ManagedIdentityCredential.assert_not_called()
        credential.close.assert_not_called()
    else:
        initialize_native()
        assert module.ManagedIdentityCredential.call_count == 1
        assert module.ManagedIdentityCredential.call_args.kwargs["client_id"] is None
        credential.close.assert_called_once_with()
    module.ClientSecretCredential.assert_not_called()
    credential.get_token.assert_not_called()
    assert dict(os.environ) == before


@pytest.mark.parametrize(("environment_id", "explicit_id"), [(MARKER, None), (None, "synthetic-explicit"), (None, None)])
@pytest.mark.parametrize(("identity_endpoint", "msi_endpoint"), [(None, None), ("", ""), (None, ""), ("", None)])
def test_complete_workload_rejected_independent_of_client_id(identity, monkeypatch, environment_id, explicit_id, identity_endpoint, msi_endpoint):
    module, credential = identity
    for key in WORKLOAD_KEYS:
        monkeypatch.setenv(key, MARKER)
    for key, value in {
        "AZURE_CLIENT_ID": environment_id,
        "AAS_MANAGED_IDENTITY_CLIENT_ID": explicit_id,
        "IDENTITY_ENDPOINT": identity_endpoint,
        "MSI_ENDPOINT": msi_endpoint,
    }.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match="Managed Identity"):
        initialize_native()
    module.ManagedIdentityCredential.assert_not_called()
    credential.get_token.assert_not_called()
    credential.close.assert_not_called()


@pytest.mark.parametrize("endpoint", ["IDENTITY_ENDPOINT", "MSI_ENDPOINT"])
@pytest.mark.parametrize("explicit_id", [None, "synthetic-explicit"])
def test_hosting_endpoint_retains_priority(identity, monkeypatch, endpoint, explicit_id):
    module, credential = identity
    for key in WORKLOAD_KEYS:
        monkeypatch.setenv(key, MARKER)
    monkeypatch.setenv(endpoint, "http://identity.synthetic/token")
    if explicit_id is None:
        monkeypatch.delenv("AAS_MANAGED_IDENTITY_CLIENT_ID", raising=False)
    else:
        monkeypatch.setenv("AAS_MANAGED_IDENTITY_CLIENT_ID", explicit_id)
    initialize_native()
    assert module.ManagedIdentityCredential.call_args.kwargs["client_id"] == explicit_id
    module.ClientSecretCredential.assert_not_called()
    credential.close.assert_called_once_with()


def test_client_secret_is_unchanged_in_workload_environment(identity, monkeypatch):
    module, credential = identity
    for key in WORKLOAD_KEYS:
        monkeypatch.setenv(key, MARKER)
    client = AasHttpClient(ClientConfiguration.model_validate({"BaseUrl": "https://aas.invalid"}))
    client.auth_settings.entra = EntraAuth(credential_type="client_secret", tenant_id="tenant", client_id="client", scope="scope")
    client.auth_settings.entra.set_client_secret(MARKER)
    try:
        client.initialize()
        assert module.ClientSecretCredential.call_args.kwargs["client_secret"] == MARKER
        module.ManagedIdentityCredential.assert_not_called()
    finally:
        client.close()
    credential.close.assert_called_once_with()
