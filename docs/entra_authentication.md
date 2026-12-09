# Entra authentication example (unreleased)

This is application composition for the unpublished custom-Auth candidate, not an
Azure provider built into the SDK. No live tenant, app registration or server is
needed to run its fake-credential tests. The code is standalone in
[`examples/entra_auth.py`](../examples/entra_auth.py), with no Engine imports.

## Installation and explicit identity selection

From this checkout, install the candidate and then the optional application-only
Azure dependency:

```text
python -m pip install -e .
python -m pip install azure-identity
```

Alternatively install the supplied unpublished wheel instead of the editable
checkout. Keep the example script alongside your application; it is deliberately
outside the library package. A plain PyPI install of the existing 1.3.7 release
is not proof that the new API is present.

Configure the application environment (or adapt main to your secret store):

| Variable | Meaning |
| --- | --- |
| AAS_BASE_URL | Direct HTTPS API base URL, e.g. https://aas.example.invalid/api. No embedded credentials, query or fragment. |
| AAS_SCOPE | Scope exposed by the target API, typically api://TARGET-API-APPLICATION-ID/.default. It is not the caller's client ID or a Microsoft Graph scope. |
| AAS_CREDENTIAL_TYPE | Exactly client_secret or managed_identity. |
| AZURE_TENANT_ID | Tenant for the client_secret option. |
| AZURE_CLIENT_ID | Calling application ID for client_secret. |
| AZURE_CLIENT_SECRET | Calling application secret for client_secret; supply from the application environment/secret store, never SDK JSON. |
| AAS_MANAGED_IDENTITY_CLIENT_ID | Optional user-assigned Managed Identity ID; omit for system-assigned identity. No client secret is needed for this option. |

Run `python examples/entra_auth.py` after configuring your intended API. Its main
function chooses exactly ClientSecretCredential or ManagedIdentityCredential;
there is no interactive login or DefaultAzureCredential/developer fallback.
Use Managed Identity on a host that provides the selected identity's endpoint.
The target API's scopes, tenant/audience acceptance and application roles must
already be configured by its operator; this example does not provision them.

## Behavior and ownership

EntraAuth validates scheme, normalized host, effective port and decoded API path
before token acquisition or attaching Authorization. It refuses ambiguous paths,
userinfo, foreign targets and redirects. Query parameters for API paging/filtering
remain allowed. Azure Identity's get_token(scope) is called for each prepared
request and owns token caching/renewal. The example adds no second cache. Provider
failures and unusable/near-expiry tokens become a constant AASAuthenticationError
with sensitive causes suppressed; no stale-token or anonymous replacement is sent.

The Auth response hook closes and rejects all API redirects before Requests can
follow them. Configure the direct API URL. Final 401/403 is handled by the SDK's
central custom-Auth hook and carries its HTTP status_code. No automatic SDK write
retry is added. Generic endpoint URLs and legacy redirect defaults elsewhere in
the SDK are unchanged.

The example borrows its credential. main closes the client first and the
credential in a separate outer finally block, including construction failures.
A caller sharing a credential/Auth between clients must manage that lifetime
itself and close only after all users have finished. No new concurrency guarantee
is made. TLS certificate verification remains enabled; use the existing
REQUESTS_CA_BUNDLE/TrustEnv or session verify configuration for a private CA.
Do not disable verification to use this example.

## Local verification and limitations

`python -m pytest -q tests/test_entra_example.py` tests the real example with
fake credentials and verified local HTTPS. Azure Identity need not be installed.
Tests cover credential selection, current-token use, provider failures, invalid
URLs/tokens, refused redirects, and cleanup order on success and denial. They do
not claim a live Entra token exchange or verify deployment-specific role grants.
The generic offline SDK tests likewise run without Azure, Docker or the Engine.
