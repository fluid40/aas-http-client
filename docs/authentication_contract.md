# Authentication contract and implementation progress

This document records the compatibility baseline and the agreed future contract
from `UMSETZUNGSPLAN_AAS_HTTP_CLIENT_ENTRA.md`. Future behavior below is **not yet
implemented** by CLIENT-AP1. No production code, package version, Engine files or
release workflow is changed in this work package.

## CLIENT-AP1 baseline

Checked on 2026-12-09 against commit `938ad83`, package version `1.3.7`, Python
requirement `>=3.13`. At the start, tracked files were clean; the user's plan was
an untracked file. No applicable local or ancestor `AGENTS.md` was found. The
coding rules in section 8 of the plan apply.

### Existing public entry points

Both `aas_http_client.aas_client` and `aas_http_client.sdk_wrapper` expose these
signatures; the client module returns `AasHttpClient | None`, the wrapper module
returns `SdkWrapper | None`:

```python
create_by_url(
    base_url,
    basic_auth_username="", basic_auth_password="",
    o_auth_client_id="", o_auth_client_secret="", o_auth_token_url="",
    bearer_auth_token="", http_proxy="", https_proxy="",
    time_out=200, connection_time_out=60,
    ssl_verify=True, trust_env=True, encoded_ids=True,
)
create_by_dict(configuration, basic_auth_password="", o_auth_client_secret="", bearer_auth_token="")
create_by_config(config_file, basic_auth_password="", o_auth_client_secret="", bearer_auth_token="")
```

`SdkWrapper(configuration, basic_auth_password="", o_auth_client_secret="",
bearer_auth_token="")` invokes the same internal `_create_client()` path.
`AasHttpClient` is a Pydantic model: direct construction does not create a session
or contact a server. `initialize()` creates the session and API implementations,
but makes no HTTP request. Model/configuration defaults are `TimeOut=200`,
`ConnectionTimeOut=100`, `SslVerify=True`, `TrustEnv=True`, `EncodedIds=True`.
The URL factories instead default `connection_time_out` to **60**.

`request_auth`, `AuthMethod.custom`, `AASAuthenticationError` and public `close()`
methods do not exist at this baseline. Tests preserve old argument positions
without asserting that future additive keyword-only parameters must be absent.

### Existing transport and error behavior

- `_create_client()` validates configuration, supplies the separate secrets,
  calls `initialize()`, then probes connectivity before returning the client.
- `initialize()` creates one `requests.Session`. Shell/submodel repositories,
  both registries, experimental APIs, uploads and generic endpoint methods use
  that session. Native OAuth token requests use a separate `requests.post()`.
- Native selection priority is OAuth, Basic, Bearer, No Auth. Selection uses
  `is_active()`: OAuth needs client ID, secret and token URL; Basic needs username
  and password; Bearer needs a nonempty token. Empty/default sections are inert.
- Existing enum values are `No=1`, `basic_auth=2`, `o_auth=3`, `bearer=4`.
- `get_root()` tries `/shells`, `/submodels`, `/shell-descriptors`, then
  `/submodel-descriptors`, returning decoded JSON on the first `200`. The factory
  requires a truthy result. Each probe uses a fixed timeout of 10 seconds.
- If all probes fail, `get_root()` raises `AASConnectionError`. It derives from
  Python's `ConnectionError`, not Requests' `ConnectionError`, and is therefore
  not caught by the factory retry handler. This existing distinction is retained.
- Repository reads/POSTs return `None` and PUTs/DELETEs return `False` on
  `401/403/404`. A denied operation normally sends one request; probe failures
  may continue to other routes. This is a legacy limitation, not an auth guarantee.
- Generic GET returns `None` for those statuses; generic write methods return
  the decoded JSON error body. Successful generic writes return `None`.
- Many methods catch `requests.exceptions.RequestException` and return
  `None`/`False`; generic writes likewise return `None` on a caught request error.
- Requests' redirect defaults remain active. The local fixture verifies a
  same-origin redirect; no general cross-origin or credential-safety claim follows.
- Failed construction and repeated initialization currently lack reliable
  session cleanup. Tests close successful clients' sessions explicitly; public
  lifecycle behavior will be added in AP4.

### Known native OAuth limitations

These are existing source findings and/or local characterizations, not new
security promises and not fixes within AP1:

- The `client_credentials` token request sends `grant_type` and HTTP Basic
  client credentials. It does not send an Entra scope. `HeaderName` is modeled
  but the client installs the resulting token as `Authorization: Bearer ...`.
- The client caches a token until `now + expires_in - 60`. Local tests verify
  reuse and replacement against a synthetic token endpoint without real waiting.
- A failed renewal returns no new token but leaves the previous Authorization
  header in place; repository requests can still send that old header. A named
  regression characterization makes this limitation explicit. Custom Auth must
  have the separate early-failure contract below.
- Generic endpoint methods do not call `set_token()` themselves, so they do not
  independently trigger native OAuth renewal.
- Native token acquisition is outside the shared SDK session; its timeout,
  proxy/environment handling and transport settings are not automatically those
  of that session. Only `ssl_verify` is explicitly forwarded from the client.
- The `password` grant follows its existing client-ID/secret parameter mapping.
  An unsupported grant can leave the local `token` variable unassigned. These
  paths were inspected, not tested against an identity service or redesigned.

## Agreed contract for AP2–AP6

The following requirements restate section 4 of the plan, including its updated
Bool-validation decision. They are implementation targets, not AP1 capabilities.

### API, selection and ownership

- Add `*, request_auth: requests.auth.AuthBase | None = None` to the six existing
  factories, `SdkWrapper.__init__()` and `AasHttpClient.initialize()`. Keep every
  existing positional parameter/default and return contract. Pass the object
  through the existing internal creation path, never through JSON/Pydantic data.
- Missing/`None` preserves native behavior and priority. A supplied object must
  be an `AuthBase` instance (`TypeError` otherwise). Then validate its Bool value:
  false or raising `__bool__()`/`__len__()` produces a sanitized `ValueError` with
  no sensitive cause. Auth authors must keep that value stably true throughout
  use; later transitions to false are unsupported.
- Check type, Bool value and conflicts centrally for factories and direct
  initialization. Check native activity after applying separate secrets. Reject
  active native/custom combinations with `ValueError`; allow inactive sections.
  Reject invalid new parameters before allocating a session, doing network I/O,
  calling Auth, or replacing/closing an existing session. No implicit fallback.
- Install the original object before the first probe and preserve
  `session.auth is request_auth`. Add `AuthMethod.custom = 5`. `set_token()` is
  inert in that mode. The SDK performs no custom token acquisition or caching.
- Keep one existing Requests transport and its TLS/proxy/timeout/TrustEnv/ID
  settings. No new Session subclass, Bool proxy, monkeypatch or per-endpoint
  authentication wrapper. Azure Identity remains optional caller/example code;
  no mandatory Azure, Entra, FastAPI or Engine import or import-time credentials.
- The SDK owns the session; the caller owns Auth and its credentials. Add
  idempotent client/wrapper `close()` methods that never close caller credentials.
  Clean up sessions on failed initialization/construction while preserving the
  original exception even if cleanup fails. Valid reinitialization closes the old
  session and rebuilds all API references without stale hooks. No concurrent
  reinitialization, context manager or automatic reopening is required.

### Errors, hooks and caller policies

- Export `AASAuthenticationError(RuntimeError)` at package root, beside the
  connection error. It has a constant safe message and optional `status_code`
  (`401`, `403`, or `None` for a provider failure), without raw request/response
  objects, headers, credentials, response bodies or sensitive exception causes.
- It must not derive from RequestException or another retry-caught exception.
  In custom mode only, one shared response hook raises it on final `401/403`
  and reliably closes the rejected response. Cleanup failures must not replace
  the auth error. Other statuses, notably `404`, retain their old contracts.
- Preserve Auth's response hooks and Requests ordering, including a challenge
  handled before the SDK examines the remaining response. Caller/Engine hook
  exceptions propagate unchanged. Abort a failed auth probe immediately, without
  trying more routes or adding SDK retries for writes.
- Providers should translate acquisition failures to the public auth error
  without sensitive causes. Arbitrary foreign RequestExceptions can still be
  consumed by legacy handlers; no general exception-remapping guarantee is made.
- Target binding and redirect restrictions remain the caller/Auth object's
  responsibility. The Entra example must constrain credentials to a configured
  HTTPS target and refuse redirects before following them. Generic endpoint URLs
  and native redirect behavior are not globally restricted.
- AAS-side Entra configuration, incoming Engine authentication, publication and
  Engine migration remain separate tasks. No new thread-safety promise is made.

## Tests and local verification

`tests/conftest.py` loads the real update-check module and temporarily replaces
only `check_for_update()` while importing the package, before test collection.
The package and its real HTTP code are used; Requests' GET/POST/send functions
are not stubbed. Utility tests benefit from the same import isolation.

The function-scoped `http_server` fixture binds `127.0.0.1` on an ephemeral port.
It records method, full path/query, Authorization, headers, body and upload
Content-Type. `responses[(method, path)] = (status, JSON_or_bytes, headers)` can
change replies, tokens and redirect Location headers between calls. It supplies
only synthetic tokens, isolates loopback requests from ambient proxies/netrc,
and shuts down its server/thread after each test. The handler is the standard
library HTTP-server extension point, not another client/provider abstraction.

`tests/test_auth_compatibility.py` exercises all six factories, the direct wrapper
constructor and direct client initialization with all four native modes. It
checks positional arguments, defaults, bootstrap authentication, priority,
session sharing, legacy successes and `401/403/404` results, probe fallback,
enum compatibility, invalid JSON configuration, OAuth caching/renewal and the
old-header limitation. Real SDK uploads and a redirect exercise the fixture too.
AP5 will extend coverage across all required transports and verified local HTTPS.

### Environment and commands actually run

An isolated `.venv` was created for this client. The first dependency-install
attempt was blocked by sandbox network restrictions; the same installation
succeeded with network permission. No Engine environment was reused. The
editable install used this checkout and its unchanged `pyproject.toml`.

Resolved versions: Python `3.13.5`, aas-http-client `1.3.7` (editable), Requests
`2.34.2`, Pydantic `2.14.4`, basyx-python-sdk `2.2.0`, puremagic `2.2.0`, pytest
`9.2.0`, Ruff `0.17.6`. `pip list --format=freeze` was used to inspect the installed
environment. Version ranges were not changed or pinned in project metadata.

Run the following PowerShell commands from the client root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e . pytest ruff
.\.venv\Scripts\python.exe -m pytest -q tests/test_auth_compatibility.py tests/test_utils.py tests/test_sdk_tools.py
.\.venv\Scripts\python.exe -m ruff check --no-cache tests/conftest.py tests/test_auth_compatibility.py
.\.venv\Scripts\python.exe -m ruff format --check --no-cache tests/conftest.py tests/test_auth_compatibility.py
.\.venv\Scripts\python.exe -m ruff check --show-files --no-cache tests/conftest.py tests/test_auth_compatibility.py
.\.venv\Scripts\python.exe -m pip check
```

Final results:

- Pytest: **119 passed** (98 new compatibility cases and 21 existing utility
  cases), no skips or failures. A separate `--collect-only -q
  tests/test_auth_compatibility.py` confirmed the 98 new cases.
- Ruff check: **All checks passed**. Format check: **2 files already formatted**.
  `--show-files` explicitly listed both new Python files, despite the repository's
  directory-level exclusion of `tests`. No global lint configuration was changed.
  Local suppressions cover test assertions, required HTTP handler names, the
  deliberate positional booleans and the shared-session identity assertion.
- `pip check`: **No broken requirements found**.
- `git status --short` and `git diff --exit-code -- aas_http_client pyproject.toml
  requirements.txt .github tests/test_utils.py tests/test_sdk_tools.py` confirmed
  production code, package/dependency metadata, workflows and old utility tests
  are unchanged. Only the three new AP1 files and the pre-existing untracked plan
  appear in the worktree.

### Explicitly unverified prerequisites

`docker info --format '{{.ServerVersion}}'` and `docker ps --format
'{{.Names}} {{.Ports}}'` failed in this task environment: the Docker Engine named
pipe was missing; access to the user's Docker configuration was also denied.
The Docker CLI and the repository's Compose/config files are present, but no
usable daemon/server infrastructure was established. Therefore
`tests/test_client.py`, `tests/test_wrapper.py` and `tests/test_client_reg.py` were
**not run**. No unprepared full pytest run or calls to configured AAS servers were
made. Their Docker-backed execution remains an external verification item and
does not invalidate the passing local compatibility baseline.

Azure/live BaSyx and Engine tests were not run and are not AP1 prerequisites. No
distributable package candidate, sdist, release or Engine migration was created.
The editable installation during setup is not the AP6 package-candidate check.

## Progress and next dependency

| Work package | Status | Result / next dependency |
| --- | --- | --- |
| CLIENT-AP1 | LOKAL GEPRÜFT | Baseline, fixture and contract complete; 119 local tests pass, lint/format clean. Docker-backed verification remains open as described above. |
| CLIENT-AP2 | OFFEN | Depends on the AP1 baseline; adds optional Auth and centralized validation. |
| CLIENT-AP3 | OFFEN | Depends on AP2; adds the public auth error and response hook. |
| CLIENT-AP4 | OFFEN | Depends on AP2/AP3; adds session cleanup and ownership tests. |
| CLIENT-AP5 | OFFEN | Depends on AP2–AP4; completes transport/policy/TLS coverage. |
| CLIENT-AP6 | OFFEN | Depends on AP1–AP5; documentation, CI and an installed package candidate. |
| CLIENT-AP7 | OFFEN | Depends on AP6; review and release/Engine handover, without publication. |

Docker integration tests, live Azure/BaSyx checks, package-candidate build,
publication and Engine migration are not reported as passed by local unit tests.
The next implementation dependency is CLIENT-AP2; it can start from this passing
baseline. No unresolved technical question blocks AP2 after the Bool-contract
clarification in the plan.
