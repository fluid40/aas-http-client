"""Standalone application example; azure-identity is optional and imported by main."""

import os
import time
from urllib.parse import unquote, urlsplit

from requests.auth import AuthBase

from aas_http_client import AASAuthenticationError, aas_client


def _https_target(url):
    """Normalize one unambiguous HTTPS origin/path, rejecting embedded credentials."""
    target = urlsplit(url)
    path = unquote(target.path or "/")
    if (
        target.scheme != "https"
        or not target.hostname
        or target.username is not None
        or target.password is not None
        or target.query
        or target.fragment
        or "\\" in path
        or "%" in path
        or any(part in {".", ".."} for part in path.split("/"))
    ):
        raise ValueError("An unambiguous HTTPS API target is required")
    origin = (target.hostname.encode("idna").decode("ascii").lower(), target.port if target.port is not None else 443)
    return origin, path


class EntraAuth(AuthBase):
    """Application composition example: Azure Identity owns token caching/renewal.

    This class borrows its credential. The application closes the SDK client and
    credential separately after requests finish. It makes no concurrency promise.
    """

    def __init__(self, credential, scope: str, base_url: str):
        """Borrow the credential and bind this example to an explicit HTTPS API."""
        if not isinstance(scope, str) or not scope.strip():
            raise ValueError("The target API scope is required")
        try:
            self.origin, path = _https_target(base_url)
        except (ValueError, AttributeError, UnicodeError):
            raise ValueError("An unambiguous HTTPS API target is required") from None
        self.base_path = path.rstrip("/")
        self.credential = credential
        self.scope = scope

    def __call__(self, request):
        """Check the target before acquiring a token for this prepared request."""
        request.headers.pop("Authorization", None)
        try:
            # Query strings are valid for API paging/filtering, not for base URLs.
            target = urlsplit(request.url)
            origin, path = _https_target(target._replace(query="").geturl())
            if origin != self.origin or not (path == self.base_path or path.startswith(self.base_path + "/")):
                raise ValueError("Target outside the configured API")
        except (ValueError, AttributeError, UnicodeError):
            raise AASAuthenticationError from None
        try:
            token = self.credential.get_token(self.scope)
            if (
                not isinstance(token.token, str)
                or not token.token
                or any(ord(char) < 33 or ord(char) > 126 for char in token.token)
                or token.expires_on <= time.time() + 60
            ):
                raise ValueError("No sufficiently valid application token")
        except Exception:
            raise AASAuthenticationError from None
        request.headers["Authorization"] = "Bearer " + token.token
        request.register_hook("response", self.reject_redirect)
        return request

    def reject_redirect(self, response, **_kwargs):
        """Stop before Requests can forward this credential to another URL."""
        if response.status_code in {301, 302, 303, 307, 308}:
            try:
                response.close()
            finally:
                raise AASAuthenticationError from None
        return response


def main():
    """Choose one explicit noninteractive credential from application environment."""
    from azure.identity import ClientSecretCredential, ManagedIdentityCredential  # noqa: PLC0415 -- optional example dependency

    base_url = os.environ["AAS_BASE_URL"]
    scope = os.environ["AAS_SCOPE"]
    kind = os.environ["AAS_CREDENTIAL_TYPE"]
    if kind == "client_secret":
        credential = ClientSecretCredential(
            tenant_id=os.environ["AZURE_TENANT_ID"],
            client_id=os.environ["AZURE_CLIENT_ID"],
            client_secret=os.environ["AZURE_CLIENT_SECRET"],
        )
    elif kind == "managed_identity":
        # Azure Identity 1.27.0 selects Workload Identity from these variables,
        # independently of AZURE_CLIENT_ID, unless a hosting endpoint takes priority.
        workload_environment = all(os.environ.get(name) for name in ("AZURE_AUTHORITY_HOST", "AZURE_TENANT_ID", "AZURE_FEDERATED_TOKEN_FILE"))
        if workload_environment and not os.environ.get("IDENTITY_ENDPOINT") and not os.environ.get("MSI_ENDPOINT"):
            raise ValueError("Managed Identity was selected but the environment selects Workload Identity")
        credential = ManagedIdentityCredential(client_id=os.environ.get("AAS_MANAGED_IDENTITY_CLIENT_ID") or None)
    else:
        raise ValueError("Choose client_secret or managed_identity")
    try:
        auth = EntraAuth(credential, scope, base_url)
        client = aas_client.create_by_url(base_url, request_auth=auth)
        try:
            client.get_root()
        finally:
            client.close()
    finally:
        credential.close()


if __name__ == "__main__":
    main()
