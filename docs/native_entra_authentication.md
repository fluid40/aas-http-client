# Native Entra authentication (1.4.0, unpublished checkout)

Entra is selectable through the existing factory/configuration flow:
`create_by_* -> _create_client -> initialize -> _handle_auth_method` .
The SDK constructs, renews through Azure Identity, and closes its own credential.
Applications no longer need to construct AuthBase for this native mode.

## Install the optional dependency

```text
python -m pip install "aas-http-client[entra]"
```

This describes the new checkout/candidate, not a claim that 1.4.0 is published.
For this source tree, use `python -m pip install -e ".[entra]"` . The extra selects
Azure Identity 1.27.0, whose actual identity selection is tested. Installing the
base client does not install/import Azure Identity. Choosing native Entra without
the extra raises an explicit ImportError before replacing a live client session.

## Client Secret from JSON configuration

`aas.json` contains no secret:

```json
{
  "BaseUrl": "https://aas.example.invalid/api",
  "AuthenticationSettings": {
    "Entra": {
      "CredentialType": "client_secret",
      "TenantId": "your-tenant-id",
      "ClientId": "your-application-id",
      "Scope": "api://target-api-application-id/.default"
    }
  }
}
```

```python
import os
from pathlib import Path
from aas_http_client import aas_client

client = aas_client.create_by_config(
    Path("aas.json"),
    entra_client_secret=os.environ["AZURE_CLIENT_SECRET"],
)
try:
    data = client.get_root()
finally:
    client.close()
```

`create_by_dict()` accepts the same configuration dictionary and separate
`entra_client_secret` keyword. The secret is held as a private model attribute, 
excluded from repr/JSON. A ClientSecret property in the Entra JSON is rejected.
No Key Vault, file loading or default credential discovery is performed by the SDK.

## URL factory and wrapper

```python
import os
from aas_http_client import EntraAuth, sdk_wrapper

settings = EntraAuth(
    credential_type="client_secret",
    tenant_id="your-tenant-id",
    client_id="your-application-id",
    scope="api://target-api-application-id/.default",
)
wrapper = sdk_wrapper.create_by_url(
    "https://aas.example.invalid/api",
    entra_config=settings,
    entra_client_secret=os.environ["AZURE_CLIENT_SECRET"],
)
try:
    data = wrapper.get_client().get_root()
finally:
    wrapper.close()
```

Both URL factories accept EntraAuth via keyword-only `entra_config` and a
separate keyword-only `entra_client_secret` . Existing positional arguments remain
valid. Dictionary/file factories and SdkWrapper(...) read Entra from their
configuration and accept the same separate secret. EntraAuth is exported from
the package root. `get_auth_method()` returns AuthMethod.entra (6); all older values are unchanged; value 5 is reserved.

## Managed Identity

For system-assigned identity:

```json
{
  "CredentialType": "managed_identity",
  "Scope": "api://target-api-application-id/.default"
}
```

For user-assigned identity, add `ManagedIdentityClientId` . Do not supply TenantId, 
ClientId or a client secret for this mode. Omitted ManagedIdentityClientId means
system-assigned; a blank explicit value is rejected rather than silently choosing
another identity. An Entra section explicitly selects this mode; an incomplete
section is an error, never a fallback to No Auth. Disable native Entra by omitting
the section or setting Entra to null, as in the configuration template.

The AP8 guard checks the environment: full nonempty
AZURE_AUTHORITY_HOST + AZURE_TENANT_ID + AZURE_FEDERATED_TOKEN_FILE without a
nonempty IDENTITY_ENDPOINT or MSI_ENDPOINT raises a sanitized ValueError before
credential creation. This does not depend on AZURE_CLIENT_ID or the explicit MI
ID. Hosting endpoint priority stays with Azure Identity; failed/incomplete hosting
never falls back to Workload, Client Secret or developer credentials. Global
environment variables are not modified. No DefaultAzureCredential or login UI.

## Validation, transport and ownership

Native Entra is mutually exclusive with active Basic/OAuth/Bearer.
Inactive legacy defaults are allowed. Conflicts, missing secrets, 
invalid HTTPS targets, disabled TLS verification and contradictory MI environment
are rejected before session creation/replacement. EntraAuth validates required
mode-specific fields; factories report invalid configuration as sanitized ValueError.
This also corrects the former invalid Pydantic ValidationError-construction path.

Direct clients can set `client.auth_settings.entra = settings` , supply a secret
through `settings.set_client_secret(...)` , and call initialize(). Direct
initialization creates no request; factories authenticate their first probe.
Credentials are created only after validation, inside _handle_auth_method.

The shared Entra AuthBase policy constrains HTTPS origin, port and decoded base
path and rejects redirects before following. Azure Identity owns token caching; 
there is no second SDK cache. Provider/constructor failures are AASAuthenticationError
with suppressed causes; final HTTP 401/403 carries status_code, while 404 keeps
existing method results. No additional SDK write retry is added. Native set_token()
is inert. Both the API session and credential transport retain proxy/TrustEnv, 
timeout and TLS settings; the credential uses the configured TimeOut for connect
and read. TLS verification stays enabled. For private roots use the existing
REQUESTS_CA_BUNDLE mechanism with TrustEnv enabled.

**Native Entra:** the SDK owns its constructed credential. close(), constructor
failure and reinitialization close it as well as the SDK session, including when
session cleanup fails. Do not separately close SDK-owned credentials.

Closed clients must not be used. Reinitialization during active requests and
concurrent use of one session are not supported.
