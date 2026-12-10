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
python -m pip install azure-identity==1.27.0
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


## Strict Managed Identity selection (AP8)

The example's selection is verified with **Azure Identity 1.27.0**. That SDK's
ManagedIdentityCredential can internally select WorkloadIdentityCredential; its
class name alone does not ensure Managed Identity. Before constructing it, this
example rejects a contradictory workload environment with a constant ValueError:

- AZURE_AUTHORITY_HOST, AZURE_TENANT_ID and AZURE_FEDERATED_TOKEN_FILE are all
  nonempty, and
- IDENTITY_ENDPOINT and MSI_ENDPOINT are both absent or empty.

AZURE_CLIENT_ID is not a prerequisite for that branch: the SDK obtains the ID
later from the explicit client_id or the environment. Therefore the guard applies
with an environment client ID, an explicit AAS_MANAGED_IDENTITY_CLIENT_ID, or no
client ID at all. No credential, session, token or API request is created on this
rejection; the error contains no environment values or token-file path.

A nonempty IDENTITY_ENDPOINT or MSI_ENDPOINT retains its SDK hosting priority,
including when workload variables are also set. The SDK still selects the hosting
implementation; the example does not reproduce that selection. Incomplete or
failing hosting configurations fail rather than trying workload, client-secret or
developer identities. Partial workload environments, including empty values and
the old tenant/client-ID/token-file pattern without AZURE_AUTHORITY_HOST, do not
trigger this rejection. An omitted explicit ID continues to select system-assigned
Managed Identity on the normal IMDS path; an explicit ID is forwarded unchanged.
Client-secret selection is unaffected, including under full workload environment.
The example never changes/deletes environment variables or probes alternate
credentials. Intentionally using Workload Identity remains possible through an
application's own AuthBase/credential composition, outside this example's modes.

Azure upgrades should rerun the real-selection suite before relying on this guard.
The Azure-free matrix is explicitly selected with
`python -m pytest -q tests/test_entra_identity_selection.py`. The real SDK tests
are a separate mandatory CI release prerequisite:

```text
python -m pip install -e . pytest cryptography azure-identity==1.27.0
python -m pytest -q tests/test_entra_identity_azure.py
```

Run those commands in an isolated Azure test environment, not the generic
Azure-free test environment. Missing Azure causes an import/setup failure, not a
skipped success. Actual SDK selection executes with public WorkloadIdentityCredential
get_token monitored and synthetic responses at the Requests HTTP boundary. Socket
and non-simulated HTTP access fail the tests. No real token files, IMDS queries or
external services are used. Credential lifetime remains separate: close the SDK
client and the application-owned credential, including after token/API failure.
