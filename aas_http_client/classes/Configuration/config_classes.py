"""Basic Authentication Configuration."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator


class BearerAuth(BaseModel):
    """Bearer Authentication Configuration.

    :param BaseModel: Pydantic BaseModel for data validation.
    """

    _token: str = PrivateAttr(default="")

    def set_token(self, token: str) -> None:
        """Set the bearer token for the authentication.

        :param token: Bearer token for the authentication.
        """
        self._token = token

    def get_token(self) -> str:
        """Get the bearer token for the authentication.

        :return: The bearer token.
        """
        return self._token

    def is_active(self) -> bool:
        """Check if the bearer authentication is active.

        :return: True if the token is not empty, False otherwise.
        """
        return bool(self._token)


class BasicAuth(BaseModel):
    """Basic Authentication Configuration.

    :param BaseModel: Pydantic BaseModel for data validation.
    """

    model_config = ConfigDict(populate_by_name=True, arbitrary_types_allowed=True)

    username: str = Field(default="", alias="Username", description="Username for the basic authentication.")
    _password: str = PrivateAttr(default="")

    def is_active(self) -> bool:
        """Check if the basic authentication is active.

        :return: True if the username is not empty, False otherwise.
        """
        return bool(self.username and self._password)

    def set_password(self, password: str) -> None:
        """Set the password for the basic authentication.

        :param password: Password for the basic authentication.
        """
        self._password = password

    def get_password(self) -> str:
        """Get the password for the basic authentication.

        :return: The password.
        """
        return self._password


class OAuth(BaseModel):
    """Open Authentication Configuration.

    :param BaseModel: Pydantic BaseModel for data validation.
    """

    model_config = ConfigDict(populate_by_name=True, arbitrary_types_allowed=True)

    token_url: str = Field(default="", alias="TokenUrl", description="Endpoint URL for the token request.")
    client_id: str = Field(default="", alias="ClientId", description="Client identifier for authentication.")
    grant_type: str = Field(default="client_credentials", alias="GrantType", description="Grant type for the authentication.")
    header_name: str = Field(default="Authorization", alias="HeaderName", description="Header name for the authentication.")
    _client_secret: str = PrivateAttr(default="")

    def is_active(self) -> bool:
        """Check if the service provider authentication is active.

        :return: True if the client ID is not empty, False otherwise.
        """
        return bool(self.client_id and self._client_secret and self.token_url)

    def set_client_secret(self, client_secret: str) -> None:
        """Set the client secret for the authentication.

        :param client_secret: Client secret for the authentication.
        """
        self._client_secret = client_secret

    def get_client_secret(self) -> str:
        """Get the client secret for the authentication.

        :return: The client secret.
        """
        if self._client_secret is None:
            return ""

        return self._client_secret


class EntraAuth(BaseModel):
    """Explicit native Entra selection; client secrets are never configuration data."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid", hide_input_in_errors=True, validate_assignment=True)

    credential_type: Literal["client_secret", "managed_identity"] = Field(alias="CredentialType")
    scope: str = Field(alias="Scope", min_length=1)
    tenant_id: str = Field(default="", alias="TenantId")
    client_id: str = Field(default="", alias="ClientId")
    managed_identity_client_id: str | None = Field(default=None, alias="ManagedIdentityClientId")
    _client_secret: str = PrivateAttr(default="")

    @model_validator(mode="after")
    def validate_identity(self):
        """Require mode-specific identity inputs instead of silently choosing another mode."""
        if not self.scope.strip():
            raise ValueError("An Entra target API scope is required")
        if self.credential_type == "client_secret":
            if not self.tenant_id.strip() or not self.client_id.strip():
                raise ValueError("Entra Client Secret requires TenantId and ClientId")
            if self.managed_identity_client_id is not None:
                raise ValueError("ManagedIdentityClientId is only valid for Managed Identity")
        elif self.tenant_id or self.client_id:
            raise ValueError("Use ManagedIdentityClientId for Managed Identity, without TenantId or ClientId")
        if self.managed_identity_client_id is not None and not self.managed_identity_client_id.strip():
            raise ValueError("ManagedIdentityClientId must not be blank")
        return self

    def set_client_secret(self, secret: str) -> None:
        """Set a separately supplied secret without serializing it or exposing its value."""
        if not isinstance(secret, str):
            raise TypeError("Entra client secret must be a string")
        self._client_secret = secret

    def get_client_secret(self) -> str:
        """Return the secret for credential construction only."""
        return self._client_secret

    def validate_credentials(self) -> None:
        """An explicitly selected but incomplete identity must never become No Auth."""
        if self.credential_type == "client_secret" and not self._client_secret.strip():
            raise ValueError("Entra Client Secret requires a separately supplied client secret")
        if self.credential_type == "managed_identity" and self._client_secret:
            raise ValueError("Client secrets are not valid for Managed Identity")


class AuthenticationConfig(BaseModel):
    """Authentication Configuration.

    param BaseModel: Pydantic BaseModel for data validation.
    """

    model_config = ConfigDict(populate_by_name=True, arbitrary_types_allowed=True)

    entra: EntraAuth | None = Field(default=None, alias="Entra", description="Explicit native Entra authentication.")
    basic_auth: BasicAuth = Field(default_factory=BasicAuth, alias="BasicAuth", description="Basic authentication configuration.")
    o_auth: OAuth = Field(
        default_factory=OAuth,
        alias="OAuth",
        description="Service provider authentication configuration.",
    )
    bearer_auth: BearerAuth = Field(default_factory=BearerAuth, alias="BearerAuth", description="Bearer authentication configuration.")


class ClientConfiguration(BaseModel):
    """Client Configuration.

    :param BaseModel: Pydantic BaseModel for data validation.
    """

    model_config = ConfigDict(populate_by_name=True, arbitrary_types_allowed=True)

    base_url: str = Field(..., alias="BaseUrl", description="Base URL of the AAS server.")
    auth_settings: AuthenticationConfig = Field(
        default_factory=AuthenticationConfig, alias="AuthenticationSettings", description="Authentication settings for the AAS server."
    )
    https_proxy: str | None = Field(default=None, alias="HttpsProxy", description="HTTPS proxy URL.")
    http_proxy: str | None = Field(default=None, alias="HttpProxy", description="HTTP proxy URL.")
    time_out: int = Field(default=200, alias="TimeOut", description="Timeout for HTTP requests.")
    connection_time_out: int = Field(default=100, alias="ConnectionTimeOut", description="Connection timeout for HTTP requests.")
    ssl_verify: bool = Field(default=True, alias="SslVerify", description="Enable SSL verification.")
    trust_env: bool = Field(default=True, alias="TrustEnv", description="Trust environment variables.")
    encoded_ids: bool = Field(default=True, alias="EncodedIds", description="If enabled, all IDs used in API requests have to be base64-encoded.")
