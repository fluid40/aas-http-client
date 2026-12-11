"""Client for HTTP API communication with AAS server."""

import json
import logging
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

import requests
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError
from requests import Session
from requests.auth import HTTPBasicAuth

from aas_http_client.classes.client.implementations import (
    AuthMethod,
    ExperimentalImplementation,
    ShellRegistryImplementation,
    ShellRepoImplementation,
    SubmodelRegistryImplementation,
    SubmodelRepoImplementation,
    TokenData,
    get_token,
)
from aas_http_client.classes.Configuration.config_classes import AuthenticationConfig, EntraConfig
from aas_http_client.utilities.constants import LogIntensity
from aas_http_client.utilities.http_helper import (
    STATUS_CODE_200,
    STATUS_CODE_201,
    STATUS_CODE_202,
    STATUS_CODE_204,
)

_logger = logging.getLogger(__name__)


class AASAuthenticationError(RuntimeError):
    """Authentication failed without exposing credentials or response data."""

    def __init__(self, status_code: int | None = None):
        """Record an optional HTTP denial status; provider failures have no status."""
        super().__init__("AAS authentication failed or access was denied.")
        self.status_code = status_code


def _check_auth_response(response: requests.Response, **_kwargs) -> requests.Response:
    """Reject native Entra authentication and permission denials."""
    if response.status_code in (401, 403):
        # Cleanup must not replace the authentication error or leak its cause.
        with suppress(Exception):
            response.close()
        raise AASAuthenticationError(response.status_code)
    return response


class AASConnectionError(ConnectionError):
    """Exception raised for errors in the AAS connection.

    :param message: Error message
    :param errors: Dictionary of error codes and their corresponding messages
    """

    def __init__(self, message: str, errors: dict[int, str]):
        """
        Initialize the AASConnectionError.

        :param message: Error message
        :param errors: Dictionary of error codes and their corresponding messages
        """
        super().__init__(message)
        self.errors = errors
        self.status_code = next(iter(errors), None)  # Get the first status code if available


class AasHttpClient(BaseModel):
    """Represents a AasHttpClient to communicate with a REST API."""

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
    _session: Session | None = PrivateAttr(default=None)
    _auth_method: AuthMethod = PrivateAttr(default=AuthMethod.basic_auth)
    encoded_ids: bool = Field(default=True, alias="EncodedIds", description="If enabled, all IDs used in API requests have to be base64-encoded.")
    shells: ShellRepoImplementation | None = Field(default=None)
    submodels: SubmodelRepoImplementation | None = Field(default=None)
    shell_registry: ShellRegistryImplementation | None = Field(default=None)
    experimental: ExperimentalImplementation | None = Field(default=None)
    submodel_registry: SubmodelRegistryImplementation | None = Field(default=None)
    _cached_token: TokenData | None = PrivateAttr(default=None)
    _entra_credential: Any = PrivateAttr(default=None)
    _log_intensity: LogIntensity = PrivateAttr(default=LogIntensity.HIGH)

    def initialize(self):
        """Initialize the shared transport and choose the configured authentication method.

        :raises ValueError: If explicit authentication settings are invalid or conflicting.
        """
        self._validate_auth_configuration()

        self.close()
        try:
            self.base_url = self.base_url.removesuffix("/")

            self._session = requests.Session()

            self._handle_auth_method()

            self._session.verify = self.ssl_verify
            self._session.trust_env = self.trust_env

            if self.https_proxy:
                self._session.proxies.update({"https": self.https_proxy})
            if self.http_proxy:
                self._session.proxies.update({"http": self.http_proxy})

            self._session.headers.update(
                {
                    "Accept": "*/*",
                    "User-Agent": "python-requests/2.32.5",
                    "Connection": "close",
                }
            )

            self.shells = ShellRepoImplementation(self)
            self.submodels = SubmodelRepoImplementation(self)
            self.shell_registry = ShellRegistryImplementation(self)
            self.submodel_registry = SubmodelRegistryImplementation(self)
            self.experimental = ExperimentalImplementation(self)
        except BaseException:
            # Preserve the initialization failure even if releasing the session fails.
            with suppress(BaseException):
                self.close()
            raise

    def _validate_auth_configuration(self) -> None:
        """Validate explicit selections before releasing any existing session."""
        if self.auth_settings.entra is not None:
            from aas_http_client.classes.client.implementations.entra_auth import validate_entra_configuration  # noqa: PLC0415 -- avoid public error import cycle

            # Reject conflicting credentials before replacing the session instead of silently choosing one method.
            if any((self.auth_settings.basic_auth.is_active(), self.auth_settings.o_auth.is_active(), self.auth_settings.bearer_auth.is_active())):
                raise ValueError("Entra and active Basic/OAuth/Bearer authentication are mutually exclusive")
            validate_entra_configuration(self.auth_settings.entra, self.base_url, ssl_verify=self.ssl_verify)

    def close(self) -> None:
        """Release the session and SDK-created Entra credentials once.

        Closed clients must not be used for further requests. Explicit close errors
        propagate; cleanup during a failed construction preserves the original error.
        """
        session = self._session
        credential = self._entra_credential
        self._session = None
        self._entra_credential = None
        self.shells = None
        self.submodels = None
        self.shell_registry = None
        self.submodel_registry = None
        self.experimental = None
        self._cached_token = None
        try:
            if session is not None:
                session.close()
        except BaseException:
            with suppress(BaseException):
                if credential is not None:
                    credential.close()
            raise
        if credential is not None:
            credential.close()

    def set_log_intensity(self, intensity: LogIntensity):
        """Set the log intensity level for the client.

        :param intensity: LogIntensity level to set (Standard or High)
        """
        self._log_intensity = intensity

    def get_log_intensity(self) -> LogIntensity:
        """Get the log intensity level for the client.

        :return: The current LogIntensity level (Standard or High)
        """
        return self._log_intensity

    def get_auth_method(self) -> AuthMethod:
        """Get the authentication method used by the client.

        :return: The authentication method used by the client
        """
        return self._auth_method

    def get_session(self) -> Session | None:
        """Get the HTTP session used by the client.

        :return: The requests.Session object used for HTTP communication
        """
        return self._session

    def _handle_auth_method(self):
        """Handles the authentication method based on the provided settings."""
        if self.auth_settings.entra is not None:
            from aas_http_client.classes.client.implementations.entra_auth import EntraAuth, create_credential  # noqa: PLC0415 -- avoid public error import cycle

            settings = self.auth_settings.entra
            proxies = {scheme: url for scheme, url in (("http", self.http_proxy), ("https", self.https_proxy)) if url}
            self._entra_credential = create_credential(settings, trust_env=self.trust_env, time_out=self.time_out, proxies=proxies)
            self._session.auth = EntraAuth(self._entra_credential, settings.scope, self.base_url)
            self._session.hooks["response"].append(_check_auth_response)
            self._auth_method = AuthMethod.entra

        elif self.auth_settings.o_auth.is_active():
            self._auth_method = AuthMethod.o_auth
            _logger.debug(
                f"Authentication method: OAuth | '{self.auth_settings.o_auth.client_id}' | '{self.auth_settings.o_auth.token_url}' | '{self.auth_settings.o_auth.grant_type}'"
            )

        elif self.auth_settings.basic_auth.is_active():
            self._auth_method = AuthMethod.basic_auth
            _logger.debug(f"Authentication method: Basic Auth | '{self.auth_settings.basic_auth.username}'")
            self._session.auth = HTTPBasicAuth(self.auth_settings.basic_auth.username, self.auth_settings.basic_auth.get_password())

        elif self.auth_settings.bearer_auth.is_active():
            self._auth_method = AuthMethod.bearer
            _logger.debug("Authentication method: Bearer Token")
            self._session.headers.update({"Authorization": f"Bearer {self.auth_settings.bearer_auth.get_token()}"})

        else:
            self._auth_method = AuthMethod.No
            _logger.debug("Authentication method: No Authentication")

    def get_root(self) -> dict | None:
        """Get the root endpoint of the AAS server API to test connectivity.

        This method calls the '/shells' endpoint to verify that the AAS server is accessible
        and responding. It automatically handles authentication token setup if service
        provider authentication is configured.

        :return: Response data as a dictionary containing shell information, or None if an error occurred
        """
        if not self._session:
            _logger.error("HTTP session is not initialized. Call 'initialize()' method before making API calls.")
            return None

        urls: list[str] = []
        urls.append(f"{self.base_url}/shells")
        urls.append(f"{self.base_url}/submodels")
        urls.append(f"{self.base_url}/shell-descriptors")
        urls.append(f"{self.base_url}/submodel-descriptors")

        self.set_token()

        error_messages: dict[int, str] = {}

        for url in urls:
            _logger.debug(f"Testing connectivity with URL: {url}")
            try:
                response = self._session.get(url, timeout=10)
                _logger.debug(f"Call REST API url '{response.url}'")

                if response.status_code == STATUS_CODE_200:
                    content = response.content.decode("utf-8")
                    return json.loads(content)

                if response.status_code not in (STATUS_CODE_200, STATUS_CODE_201, STATUS_CODE_204):
                    error_messages.update({response.status_code: response.reason})

            except requests.exceptions.RequestException as e:
                _logger.error(f"Error call REST API: {e}")

        raise AASConnectionError("Failed to connect to AAS server API", error_messages)

    def set_token(self) -> str | None:
        """Set authentication token in session headers based on configured authentication method.

        :return: The access token if set, otherwise None
        """
        if not self._session:
            _logger.error("HTTP session is not initialized. Call 'initialize()' method before making API calls.")
            return None

        if self._auth_method != AuthMethod.o_auth:
            return None

        now = time.time()
        # Check if cached token exists and is not expired
        if self._cached_token and self._cached_token.token_expiry > now:
            return self._cached_token.access_token

        # Obtain new token
        token_data = get_token(self.auth_settings.o_auth, self.ssl_verify)

        if token_data and token_data.access_token:
            # Cache the token data
            self._cached_token = token_data
            # Update session headers with the new token
            self._session.headers.update({"Authorization": f"Bearer {self._cached_token.access_token}"})
            return self._cached_token.access_token

        return None

    def get_endpoint(self, end_point_url: str) -> None | dict:
        """Generic GET request for endpoint.

        :param end_point_url: The endpoint URL to send the GET request to.
        :return: The base URL of the AAS server.
        """
        if not self._session:
            _logger.error("HTTP session is not initialized. Call 'initialize()' method before making API calls.")
            return None

        try:
            response = self._session.get(end_point_url, timeout=self.time_out)
            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code == STATUS_CODE_200:
                content = response.content.decode("utf-8")
                return json.loads(content)

        except requests.exceptions.RequestException as e:
            _logger.debug(f"Error call REST API: {e}")

        return None

    def put_endpoint(self, end_point_url: str, request_body: dict) -> None | dict:
        """Generic PUT request for endpoint.

        :param end_point_url: The endpoint URL to send the PUT request to.
        :param request_body: The request body to send with the PUT request.
        :return: The base URL of the AAS server.
        """
        if not self._session:
            _logger.error("HTTP session is not initialized. Call 'initialize()' method before making API calls.")
            return None

        try:
            response = self._session.put(end_point_url, json=request_body, timeout=self.time_out)
            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code not in (STATUS_CODE_200, STATUS_CODE_201, STATUS_CODE_204):
                content = response.content.decode("utf-8")
                return json.loads(content)

        except requests.exceptions.RequestException as e:
            _logger.debug(f"Error call REST API: {e}")

        return None

    def post_endpoint(self, end_point_url: str, request_body: dict) -> None | dict:
        """Generic POST request for endpoint.

        :param end_point_url: The endpoint URL to send the POST request to.
        :param request_body: The request body to send with the POST request.
        :return: The base URL of the AAS server.
        """
        if not self._session:
            _logger.error("HTTP session is not initialized. Call 'initialize()' method before making API calls.")
            return None

        try:
            response = self._session.post(end_point_url, json=request_body, timeout=self.time_out)
            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code not in (STATUS_CODE_201, STATUS_CODE_200, STATUS_CODE_202):
                content = response.content.decode("utf-8")
                return json.loads(content)

        except requests.exceptions.RequestException as e:
            _logger.debug(f"Error call REST API: {e}")

        return None

    def patch_endpoint(self, end_point_url: str, request_body: dict) -> None | dict:
        """Generic PATCH request for endpoint.

        :param end_point_url: The endpoint URL to send the PATCH request to.
        :param request_body: The request body to send with the PATCH request.
        :return: The base URL of the AAS server.
        """
        if not self._session:
            _logger.error("HTTP session is not initialized. Call 'initialize()' method before making API calls.")
            return None

        try:
            response = self._session.patch(end_point_url, json=request_body, timeout=self.time_out)
            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code not in (STATUS_CODE_200, STATUS_CODE_204):
                content = response.content.decode("utf-8")
                return json.loads(content)

        except requests.exceptions.RequestException as e:
            _logger.debug(f"Error call REST API: {e}")

        return None

    def delete_endpoint(self, end_point_url: str) -> None | dict:
        """Generic DELETE request for endpoint.

        :param end_point_url: The endpoint URL to send the DELETE request to.
        :return: The base URL of the AAS server.
        """
        if not self._session:
            _logger.error("HTTP session is not initialized. Call 'initialize()' method before making API calls.")
            return None

        try:
            response = self._session.delete(end_point_url, timeout=self.time_out)
            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code not in (STATUS_CODE_200, STATUS_CODE_204, STATUS_CODE_202):
                content = response.content.decode("utf-8")
                return json.loads(content)

        except requests.exceptions.RequestException as e:
            _logger.debug(f"Error call REST API: {e}")

        return None


def create_by_url(  # noqa: PLR0913
    base_url: str,
    basic_auth_username: str = "",
    basic_auth_password: str = "",
    o_auth_client_id: str = "",
    o_auth_client_secret: str = "",
    o_auth_token_url: str = "",
    bearer_auth_token: str = "",
    http_proxy: str = "",
    https_proxy: str = "",
    time_out: int = 200,
    connection_time_out: int = 60,
    ssl_verify: bool = True,  # noqa: FBT001, FBT002
    trust_env: bool = True,  # noqa: FBT001, FBT002
    encoded_ids: bool = True,  # noqa: FBT001, FBT002
    *,
    entra_client_secret: str = "",
    entra_config: EntraConfig | None = None,
) -> AasHttpClient | None:
    """Create a HTTP client for a AAS server connection from the given parameters.

    :param base_url: Base URL of the AAS server, e.g. "http://basyx_python_server:80/"
    :param basic_auth_username: Username for the AAS server basic authentication, defaults to ""
    :param basic_auth_password: Password for the AAS server basic authentication, defaults to ""
    :param o_auth_client_id: Client ID for OAuth authentication, defaults to ""
    :param o_auth_client_secret: Client secret for OAuth authentication, defaults to ""
    :param o_auth_token_url: Token URL for OAuth authentication, defaults to ""
    :param entra_config: Optional native Entra configuration, excluding secrets.
    :param entra_client_secret: Separately supplied native Entra client secret; never serialized.
    :param bearer_auth_token: Bearer token for authentication, defaults to ""
    :param http_proxy: HTTP proxy URL, defaults to ""
    :param https_proxy: HTTPS proxy URL, defaults to ""
    :param time_out: Timeout for the API calls, defaults to 200
    :param connection_time_out: Timeout for the connection to the API, defaults to 60
    :param ssl_verify: Whether to verify SSL certificates, defaults to True
    :param trust_env: Whether to trust environment variables for proxy settings, defaults to True
    :param encoded_ids: If enabled, all IDs used in API requests have to be base64-encoded
    :return: An instance of AasHttpClient initialized with the provided parameters or None if connection fails
    """
    # The unvalidated URL may contain credentials; log the target only after successful initialization.
    _logger.info("Create AAS server http client from URL.")
    config_dict: dict[str, Any] = {}
    config_dict["BaseUrl"] = base_url
    config_dict["HttpProxy"] = http_proxy
    config_dict["HttpsProxy"] = https_proxy
    config_dict["TimeOut"] = str(time_out)
    config_dict["ConnectionTimeOut"] = str(connection_time_out)
    config_dict["SslVerify"] = str(ssl_verify)
    config_dict["TrustEnv"] = str(trust_env)
    config_dict["EncodedIds"] = str(encoded_ids)

    config_dict["AuthenticationSettings"] = {
        "BasicAuth": {"Username": basic_auth_username},
        "OAuth": {
            "ClientId": o_auth_client_id,
            "TokenUrl": o_auth_token_url,
        },
    }

    if entra_config is not None:
        if not isinstance(entra_config, EntraConfig):
            raise TypeError("entra_config must be EntraConfig or None")
        config_dict["AuthenticationSettings"]["Entra"] = entra_config.model_dump(by_alias=True)

    return create_by_dict(config_dict, basic_auth_password, o_auth_client_secret, bearer_auth_token, entra_client_secret=entra_client_secret)


def create_by_dict(
    configuration: dict,
    basic_auth_password: str = "",
    o_auth_client_secret: str = "",
    bearer_auth_token: str = "",
    *,
    entra_client_secret: str = "",
) -> AasHttpClient | None:
    """Create a HTTP client for a AAS server connection from the given configuration.

    :param configuration: Dictionary containing the AAS server connection settings
    :param basic_auth_password: Password for the AAS server basic authentication, defaults to ""
    :param o_auth_client_secret: Client secret for OAuth authentication, defaults to ""
    :param entra_client_secret: Separately supplied native Entra client secret; never serialized.
    :param bearer_auth_token: Bearer token for authentication, defaults to ""
    :return: An instance of AasHttpClient initialized with the provided parameters or None if validation fails
    """
    _logger.info("Create AAS server http client from dictionary.")

    return _create_client(
        configuration,
        basic_auth_password,
        o_auth_client_secret,
        bearer_auth_token,
        entra_client_secret=entra_client_secret,
    )


def create_by_config(
    config_file: Path,
    basic_auth_password: str = "",
    o_auth_client_secret: str = "",
    bearer_auth_token: str = "",
    *,
    entra_client_secret: str = "",
) -> AasHttpClient | None:
    """Create a HTTP client for a AAS server connection from a given configuration file.

    :param config_file: Path to the configuration file containing the AAS server connection settings
    :param basic_auth_password: Password for the AAS server basic authentication, defaults to ""
    :param o_auth_client_secret: Client secret for OAuth authentication, defaults to ""
    :param entra_client_secret: Separately supplied native Entra client secret; never serialized.
    :param bearer_auth_token: Bearer token for authentication, defaults to ""
    :return: An instance of AasHttpClient initialized with the provided parameters or None if validation fails
    """
    config_file = config_file.resolve()
    _logger.info(f"Create AAS server http client from configuration file '{config_file}'.")
    if not config_file.exists():
        configuration = {}
        _logger.warning(f"Configuration file '{config_file}' not found. Using default configuration.")
    else:
        config_string = config_file.read_text(encoding="utf-8")
        try:
            configuration = json.loads(config_string)
        except json.JSONDecodeError as e:
            _logger.error(f"Configuration file '{config_file}' is not a valid JSON file: {e}")
            return None
        _logger.debug(f"Configuration  file '{config_file}' found.")

    return _create_client(
        configuration,
        basic_auth_password,
        o_auth_client_secret,
        bearer_auth_token,
        entra_client_secret=entra_client_secret,
    )


def _create_client(
    config_dict: dict,
    basic_auth_password: str,
    o_auth_client_secret: str,
    bearer_auth_token: str,
    *,
    entra_client_secret: str = "",
) -> AasHttpClient | None:
    """Create and initialize an AAS HTTP client from configuration dictionary.

    This internal method validates the configuration, sets authentication credentials,
    initializes the client, and tests the connection to the AAS server.

    :param config_dict: Dictionary containing AAS server settings
    :param basic_auth_password: Password for basic authentication, defaults to ""
    :param o_auth_client_secret: Client secret for OAuth authentication, defaults to ""
    :param entra_client_secret: Separately supplied native Entra client secret; never serialized.
    :param bearer_auth_token: Bearer token for authentication, defaults to ""
    :return: An initialized and connected AasHttpClient instance or None if connection fails
    :raises ValueError: If the configuration dictionary is invalid
    :raises TimeoutError: If connection to the server times out
    """
    try:
        client = AasHttpClient.model_validate(config_dict)
    except ValidationError:
        # Pydantic errors can include secret input values; suppress both their text and the chained traceback.
        raise ValueError("Invalid AAS server configuration") from None

    client.auth_settings.basic_auth.set_password(basic_auth_password)
    client.auth_settings.o_auth.set_client_secret(o_auth_client_secret)
    client.auth_settings.bearer_auth.set_token(bearer_auth_token)
    if client.auth_settings.entra is not None:
        client.auth_settings.entra.set_client_secret(entra_client_secret)
    elif entra_client_secret:
        raise ValueError("entra_client_secret requires Entra configuration")

    _logger.debug("Using server configuration:")
    _logger.debug(f"TimeOut: '{client.time_out}'")
    _logger.debug(f"HttpsProxy: '{client.https_proxy}'")
    _logger.debug(f"HttpProxy: '{client.http_proxy}'")
    _logger.debug(f"ConnectionTimeOut: '{client.connection_time_out}'.")
    _logger.debug(f"SSLVerify: '{client.ssl_verify}'.")
    _logger.debug(f"TrustEnv: '{client.trust_env}'.")
    _logger.debug(f"EncodedIds: '{client.encoded_ids}'.")

    try:
        client.initialize()
        _logger.debug(f"BaseUrl: '{client.base_url}'")
        connected = __connect_to_api(client)
    except BaseException:
        # Cleanup must not hide an Auth/hook/transport failure, including cancellation.
        with suppress(BaseException):
            client.close()
        raise

    if not connected:
        with suppress(Exception):
            client.close()
        return None

    return client


def __connect_to_api(client: AasHttpClient) -> bool:
    """Test the connection to the AAS server API with retry logic.

    This internal method attempts to establish a connection to the AAS server by calling
    the get_root() method. It retries the connection for the duration specified in the
    client's connection_time_out setting, sleeping 1 second between attempts.

    :param client: The AasHttpClient instance to test the connection for
    :return: True if connection is successful, False otherwise
    :raises TimeoutError: If connection attempts fail for the entire timeout duration
    """
    start_time = time.time()
    _logger.info(f"Try to connect to REST API '{client.base_url}' for {client.connection_time_out} seconds.")
    counter: int = 0
    while True:
        try:
            root = client.get_root()
            if root:
                _logger.info(f"Connected to server API at '{client.base_url}' successfully.")
                return True

            _logger.error(f"Connection attempt to '{client.base_url}' failed.")

        except requests.exceptions.ConnectionError:
            pass
        if time.time() - start_time > client.connection_time_out:
            raise TimeoutError(f"Connection to server API timed out after {client.connection_time_out} seconds.")

        counter += 1
        _logger.warning(f"Retrying connection (attempt: {counter}).")
        time.sleep(1)
