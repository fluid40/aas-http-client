"""Concrete Entra policy and lazy credential construction; no token cache in the SDK."""

import os
import time
from importlib import import_module
from urllib.parse import unquote, urlsplit

from requests.auth import AuthBase

from aas_http_client.classes.client.aas_client import AASAuthenticationError
from aas_http_client.classes.Configuration.config_classes import EntraAuth as EntraSettings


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
    """Entra request policy: Azure Identity owns token caching/renewal.

    The client owns the credential and its lifecycle. No concurrency promise is made.
    """

    def __init__(self, credential, scope: str, base_url: str):
        """Bind the credential to an explicit HTTPS API."""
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


def validate_managed_identity_environment() -> None:
    """Preserve Azure 1.27 hosting priority while refusing implicit Workload Identity."""
    workload = all(os.environ.get(name) for name in ("AZURE_AUTHORITY_HOST", "AZURE_TENANT_ID", "AZURE_FEDERATED_TOKEN_FILE"))
    if workload and not os.environ.get("IDENTITY_ENDPOINT") and not os.environ.get("MSI_ENDPOINT"):
        raise ValueError("Managed Identity was selected but the environment selects Workload Identity")


def _azure_identity():
    """Import the optional dependency only for explicitly selected native Entra."""
    try:
        return import_module("azure.identity")
    except ImportError:
        raise ImportError("Entra authentication requires: pip install aas-http-client[entra]") from None


def validate_entra_configuration(settings: EntraSettings, base_url: str, *, ssl_verify: bool) -> None:
    """Reject invalid native settings before changing or allocating client resources."""
    settings.validate_identity()
    settings.validate_credentials()
    try:
        _https_target(base_url)
    except (ValueError, AttributeError, UnicodeError):
        raise ValueError("Entra authentication requires an unambiguous HTTPS API base URL") from None
    if not ssl_verify:
        raise ValueError("Entra authentication requires TLS certificate verification")
    if settings.credential_type == "managed_identity":
        validate_managed_identity_environment()
    _azure_identity()


def create_credential(settings: EntraSettings, *, trust_env: bool, time_out: int, proxies: dict):
    """Construct exactly the chosen credential; its transport is owned by Azure Identity."""
    identity = _azure_identity()
    options = {
        "use_env_settings": trust_env,
        "connection_verify": True,
        "connection_timeout": time_out,
        "read_timeout": time_out,
        "proxies": proxies,
        "logging_enable": False,
    }
    try:
        if settings.credential_type == "client_secret":
            return identity.ClientSecretCredential(
                tenant_id=settings.tenant_id, client_id=settings.client_id, client_secret=settings.get_client_secret(), **options
            )
        return identity.ManagedIdentityCredential(client_id=settings.managed_identity_client_id, **options)
    except Exception:
        raise AASAuthenticationError from None
