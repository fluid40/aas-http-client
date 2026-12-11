"""Native Entra configuration through existing factories, without requiring Azure."""

# ruff: noqa: S101
import importlib
import json
import sys
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from aas_http_client import AASAuthenticationError, AasHttpClient, AuthMethod, EntraAuth, SdkWrapper, aas_client, sdk_wrapper
from aas_http_client.classes.Configuration.config_classes import ClientConfiguration

FACTORIES = ["client-url", "client-dict", "client-config", "wrapper-url", "wrapper-dict", "wrapper-config", "wrapper-constructor", "initialize"]
SCOPE = "api://synthetic/.default"
SECRET = "synthetic-private-value"  # noqa: S105 -- synthetic test input
SELECTORS = ("AZURE_AUTHORITY_HOST", "AZURE_TENANT_ID", "AZURE_FEDERATED_TOKEN_FILE", "IDENTITY_ENDPOINT", "MSI_ENDPOINT")


@pytest.fixture
def identity(monkeypatch):
    for key in SELECTORS:
        monkeypatch.delenv(key, raising=False)
    credential = Mock(get_token=Mock(return_value=SimpleNamespace(token="synthetic-native", expires_on=time.time() + 3600)))  # noqa: S106
    module = ModuleType("azure.identity")
    module.ClientSecretCredential = Mock(return_value=credential)
    module.ManagedIdentityCredential = Mock(return_value=credential)
    azure = ModuleType("azure")
    azure.identity = module
    monkeypatch.setitem(sys.modules, "azure", azure)
    monkeypatch.setitem(sys.modules, "azure.identity", module)
    return module, credential


@pytest.fixture(params=FACTORIES)
def construct(request, http_server, monkeypatch, tmp_path):
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)

    def build(settings, secret="", **options):
        config = {"BaseUrl": http_server.base_url, "AuthenticationSettings": {"Entra": settings.model_dump(by_alias=True)}} | options
        module = sdk_wrapper if request.param.startswith("wrapper") else aas_client
        kind = request.param.split("-")[-1]
        if kind == "url":
            return module.create_by_url(http_server.base_url, entra_auth=settings, entra_client_secret=secret)
        if kind == "dict":
            return module.create_by_dict(config, entra_client_secret=secret)
        if kind == "config":
            path = tmp_path / "native.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            return module.create_by_config(path, entra_client_secret=secret)
        if kind == "constructor":
            return SdkWrapper(config, entra_client_secret=secret)
        client = AasHttpClient(ClientConfiguration.model_validate(config))
        client.auth_settings.entra.set_client_secret(secret)
        client.initialize()
        return client

    return build


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
@pytest.mark.parametrize("mode", ["client_secret", "managed_identity"])
def test_native_entra_works_at_all_entry_points(identity, construct, http_server, mode):
    module, credential = identity
    settings = EntraAuth(
        credential_type=mode,
        scope=SCOPE,
        **(
            {"tenant_id": "synthetic-tenant", "client_id": "synthetic-client"}
            if mode == "client_secret"
            else {"managed_identity_client_id": "synthetic-mi"}
        ),
    )
    result = construct(settings, SECRET if mode == "client_secret" else "")
    client = result.get_client() if isinstance(result, SdkWrapper) else result
    try:
        assert client.get_auth_method() == AuthMethod.entra
        assert client.set_token() is None
        assert client.get_root() == {"result": []}
        assert client.submodels.get_submodel_by_id("id") is not None
        credential.get_token.return_value.token = "synthetic-renewed"  # noqa: S105
        assert client.shell_registry.get_asset_administration_shell_descriptor_by_id("id") is not None
        assert http_server.requests[0]["authorization"] == "Bearer synthetic-native"
        assert http_server.requests[-1]["authorization"] == "Bearer synthetic-renewed"
        assert all(event["authorization"] for event in http_server.requests)
        assert credential.get_token.call_args.args == (SCOPE,)
        data = client.auth_settings.model_dump_json()
        assert SECRET not in data
        assert SECRET not in repr(client)
        if mode == "client_secret":
            assert module.ClientSecretCredential.call_args.kwargs["client_secret"] == SECRET
            module.ManagedIdentityCredential.assert_not_called()
        else:
            assert module.ManagedIdentityCredential.call_args.kwargs["client_id"] == "synthetic-mi"
            module.ClientSecretCredential.assert_not_called()
    finally:
        result.close()
        result.close()
    credential.close.assert_called_once_with()


def test_configuration_has_no_secret_field():
    settings = EntraAuth(CredentialType="client_secret", TenantId="tenant", ClientId="client", Scope=SCOPE)
    settings.set_client_secret(SECRET)
    assert SECRET not in settings.model_dump_json()
    assert SECRET not in repr(settings)
    assert AuthMethod.entra.value == 6
    with pytest.raises(ValidationError):
        EntraAuth(CredentialType="client_secret", TenantId="tenant", ClientId="client", Scope=SCOPE, ClientSecret=SECRET)


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"credential_type": "other", "scope": SCOPE},
        {"credential_type": "client_secret", "scope": SCOPE},
        {"credential_type": "managed_identity", "scope": " "},
        {"credential_type": "managed_identity", "scope": SCOPE, "client_id": "wrong-id"},
    ],
)
def test_invalid_models_never_become_no_auth(fields):
    with pytest.raises(ValidationError):
        EntraAuth(**fields)


@pytest.mark.parametrize("failure", ["missing-secret", "unexpected-secret", "basic", "oauth", "bearer", "http", "tls-off", "workload"])
def test_invalid_selection_precedes_session_allocation(identity, monkeypatch, failure):
    module, credential = identity
    mode = "client_secret" if failure == "missing-secret" else "managed_identity"
    settings = EntraAuth(credential_type=mode, scope=SCOPE, **({"tenant_id": "tenant", "client_id": "client"} if mode == "client_secret" else {}))
    client = AasHttpClient(
        ClientConfiguration.model_validate(
            {
                "BaseUrl": "http://aas.invalid" if failure == "http" else "https://aas.invalid",
                "SslVerify": failure != "tls-off",
            }
        )
    )
    client.auth_settings.entra = settings
    if failure == "unexpected-secret":
        settings.set_client_secret(SECRET)
    if failure == "basic":
        client.auth_settings.basic_auth.username = "user"
        client.auth_settings.basic_auth.set_password(SECRET)
    if failure == "oauth":
        client.auth_settings.o_auth.client_id = "client"
        client.auth_settings.o_auth.token_url = "https://identity.invalid"  # noqa: S105 -- synthetic endpoint
        client.auth_settings.o_auth.set_client_secret(SECRET)
    if failure == "bearer":
        client.auth_settings.bearer_auth.set_token(SECRET)
    if failure == "workload":
        for key in SELECTORS[:3]:
            monkeypatch.setenv(key, "synthetic-marker")
    session = Mock(side_effect=AssertionError("No Session should be allocated"))
    monkeypatch.setattr(aas_client.requests, "Session", session)
    with pytest.raises(ValueError, match=r"requires|mutually exclusive|Workload Identity|not valid"):
        client.initialize()
    session.assert_not_called()
    module.ClientSecretCredential.assert_not_called()
    module.ManagedIdentityCredential.assert_not_called()
    credential.get_token.assert_not_called()
    credential.close.assert_not_called()


@pytest.mark.parametrize("invalid", ["scope", "secret-json", "mode"])
def test_factory_config_validation_is_sanitized(invalid):
    settings = {"CredentialType": "managed_identity", "Scope": SCOPE}
    settings[{"scope": "Scope", "secret-json": "ClientSecret", "mode": "CredentialType"}[invalid]] = SECRET if invalid != "scope" else ""
    with pytest.raises(ValueError, match="Invalid AAS server configuration") as error:
        aas_client.create_by_dict({"BaseUrl": "https://aas.invalid", "AuthenticationSettings": {"Entra": settings}})
    assert SECRET not in str(error.value)
    assert error.value.__suppress_context__


def test_missing_extra_is_clear_and_preserves_old_session(monkeypatch):
    impl = importlib.import_module("aas_http_client.classes.client.implementations.entra_auth")
    client = AasHttpClient(ClientConfiguration.model_validate({"BaseUrl": "https://aas.invalid"}))
    client.initialize()
    session = client.get_session()
    close = Mock(wraps=session.close)
    session.close = close
    client.auth_settings.entra = EntraAuth(credential_type="managed_identity", scope=SCOPE)
    monkeypatch.setattr(impl, "import_module", Mock(side_effect=ImportError("synthetic-missing-extra")))
    try:
        with pytest.raises(ImportError, match="aas-http-client") as error:
            client.initialize()
        assert "synthetic-missing-extra" not in str(error.value)
        assert client.get_session() is session
        close.assert_not_called()
    finally:
        client.close()


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
@pytest.mark.parametrize("failure", ["401", "403", "provider", "constructor", "api-build"])
@pytest.mark.parametrize("close_fails", [False, True])
def test_native_failure_closes_owned_resources(identity, http_server, monkeypatch, failure, close_fails):
    module, credential = identity
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    settings = EntraAuth(credential_type="managed_identity", scope=SCOPE)
    if close_fails:
        credential.close.side_effect = RuntimeError("synthetic-cleanup")
    if failure in {"401", "403"}:
        http_server.responses["GET", "/shells"] = (int(failure), {}, {})
    if failure == "provider":
        credential.get_token.side_effect = RuntimeError(SECRET)
    if failure == "constructor":
        module.ManagedIdentityCredential.side_effect = RuntimeError(SECRET)
    if failure == "api-build":
        monkeypatch.setattr(aas_client, "ExperimentalImplementation", Mock(side_effect=LookupError("synthetic-build")))
    error_type = LookupError if failure == "api-build" else AASAuthenticationError
    with pytest.raises(error_type) as caught:
        aas_client.create_by_url(http_server.base_url, entra_auth=settings)
    assert SECRET not in str(caught.value)
    assert credential.close.call_count == (0 if failure == "constructor" else 1)


def test_native_credential_transport_options_are_forwarded(identity):
    module, credential = identity
    client = AasHttpClient(
        ClientConfiguration.model_validate(
            {
                "BaseUrl": "https://aas.invalid",
                "TrustEnv": False,
                "TimeOut": 17,
                "HttpProxy": "http://proxy.invalid",
                "HttpsProxy": "http://secure-proxy.invalid",
            }
        )
    )
    client.auth_settings.entra = EntraAuth(credential_type="managed_identity", scope=SCOPE)
    try:
        client.initialize()
        options = module.ManagedIdentityCredential.call_args.kwargs
        assert options["use_env_settings"] is False
        assert options["connection_verify"] is True
        assert options["connection_timeout"] == options["read_timeout"] == 17
        assert options["proxies"] == {"http": "http://proxy.invalid", "https": "http://secure-proxy.invalid"}
    finally:
        client.close()
    credential.close.assert_called_once_with()


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
def test_native_reinitialization_creates_fresh_owned_credential(identity, http_server, monkeypatch):
    module, first = identity
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    client = aas_client.create_by_url(http_server.base_url, entra_auth=EntraAuth(credential_type="managed_identity", scope=SCOPE))
    second = Mock(get_token=Mock(return_value=SimpleNamespace(token="synthetic-second", expires_on=time.time() + 3600)))  # noqa: S106
    module.ManagedIdentityCredential.return_value = second
    try:
        client.initialize()
        first.close.assert_called_once_with()
        assert client.get_session().auth.credential is second
        assert len(client.get_session().hooks["response"]) == 1
        client.get_root()
        assert http_server.requests[-1]["authorization"] == "Bearer synthetic-second"
    finally:
        client.close()
    second.close.assert_called_once_with()


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
def test_both_close_failures_preserve_first_and_attempt_credential(identity, http_server, monkeypatch):
    _module, credential = identity
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    client = aas_client.create_by_url(http_server.base_url, entra_auth=EntraAuth(credential_type="managed_identity", scope=SCOPE))
    session = client.get_session()
    real_close = session.close
    first_error = RuntimeError("synthetic-session-close")

    def fail():
        real_close()
        raise first_error

    session.close = Mock(side_effect=fail)
    credential.close.side_effect = LookupError("synthetic-credential-close")
    with pytest.raises(RuntimeError, match="synthetic-session-close") as error:
        client.close()
    assert error.value is first_error
    credential.close.assert_called_once_with()
    client.close()


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_native_redirects_are_refused(identity, http_server, monkeypatch, status):
    _module, credential = identity
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    client = aas_client.create_by_url(http_server.base_url, entra_auth=EntraAuth(credential_type="managed_identity", scope=SCOPE))
    try:
        http_server.responses["GET", "/redirect"] = (status, {}, {"Location": "https://foreign.invalid/stolen"})
        http_server.requests.clear()
        with pytest.raises(AASAuthenticationError):
            client.get_endpoint(http_server.base_url + "/redirect")
        assert [r["path"] for r in http_server.requests] == ["/redirect"]
    finally:
        client.close()
    credential.close.assert_called_once_with()


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
def test_native_foreign_target_is_rejected_before_token(identity, http_server, monkeypatch):
    _module, credential = identity
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    client = aas_client.create_by_url(http_server.base_url, entra_auth=EntraAuth(credential_type="managed_identity", scope=SCOPE))
    try:
        credential.get_token.reset_mock()
        with pytest.raises(AASAuthenticationError):
            client.get_endpoint("https://foreign.invalid/endpoint")
        credential.get_token.assert_not_called()
    finally:
        client.close()


def test_invalid_target_does_not_log_embedded_credentials(identity, caplog):
    module, _credential = identity
    module.ManagedIdentityCredential.assert_not_called()
    caplog.set_level("DEBUG")
    with pytest.raises(ValueError, match="HTTPS API base URL"):
        aas_client.create_by_url("https://user:" + SECRET + "@aas.invalid/api", entra_auth=EntraAuth(credential_type="managed_identity", scope=SCOPE))
    assert SECRET not in caplog.text


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
def test_native_to_basic_closes_owned_identity_and_removes_policy(identity, http_server, monkeypatch):
    _module, credential = identity
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    client = aas_client.create_by_url(http_server.base_url, entra_auth=EntraAuth(credential_type="managed_identity", scope=SCOPE))
    try:
        client.auth_settings.entra = None
        client.auth_settings.basic_auth.username = "synthetic-user"
        client.auth_settings.basic_auth.set_password(SECRET)
        client.initialize()
        credential.close.assert_called_once_with()
        assert client.get_auth_method() == AuthMethod.basic_auth
        assert client.get_session().hooks["response"] == []
        client.get_root()
        assert http_server.requests[-1]["authorization"].startswith("Basic ")
    finally:
        client.close()
    credential.close.assert_called_once_with()


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
def test_bad_native_reinitialization_keeps_live_owned_credential(identity, http_server, monkeypatch):
    _module, credential = identity
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    settings = EntraAuth(credential_type="client_secret", scope=SCOPE, tenant_id="tenant", client_id="client")
    client = aas_client.create_by_url(http_server.base_url, entra_auth=settings, entra_client_secret=SECRET)
    session = client.get_session()
    try:
        client.auth_settings.entra.set_client_secret("")
        with pytest.raises(ValueError, match="requires"):
            client.initialize()
        assert client.get_session() is session
        credential.close.assert_not_called()
        assert client.get_root() == {"result": []}
    finally:
        client.close()
    credential.close.assert_called_once_with()


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
def test_explicit_credential_close_failure_is_not_repeated(identity, http_server, monkeypatch):
    _module, credential = identity
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
    client = aas_client.create_by_url(http_server.base_url, entra_auth=EntraAuth(credential_type="managed_identity", scope=SCOPE))
    credential.close.side_effect = LookupError("synthetic-credential-close")
    with pytest.raises(LookupError, match="synthetic-credential-close"):
        client.close()
    assert client.get_session() is None
    client.close()
    credential.close.assert_called_once_with()
