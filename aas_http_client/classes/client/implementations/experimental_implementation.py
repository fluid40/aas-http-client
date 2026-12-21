"""Experimental implementation of Asset Administration Shell Registry related API calls."""

import json
import logging
import mimetypes
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aas_http_client.utilities.constants import LogIntensity

if TYPE_CHECKING:
    from aas_http_client.classes.client.aas_client import AasHttpClient

import requests
from pydantic import BaseModel

from aas_http_client.utilities.encoder import encode_base_64
from aas_http_client.utilities.http_helper import (
    STATUS_CODE_200,
    STATUS_CODE_201,
    STATUS_CODE_204,
    STATUS_CODE_404,
    log_response,
)

_logger = logging.getLogger(__name__)


class ExperimentalImplementation(BaseModel):
    """Implementation of Asset Administration Shell Registry related API calls."""

    def __init__(self, client: "AasHttpClient"):
        """Initializes the ExperimentalImplementation with the given client."""
        self._client = client
        self._session: requests.Session = client.get_session()

    # GET /concept-descriptions
    def get_concept_descriptions(
        self, id_short: str = "", is_case_of: str = "", data_specification_ref: str = "", limit: int = 100, cursor: str = ""
    ):
        """Retrieves concept descriptions. Experimental feature - may not be supported by all servers.

        :param id_short: Filter by idShort
        :param is_case_of: Filter by isCaseOf
        :param data_specification_ref: Filter by dataSpecificationRef
        :param limit: Maximum number of results to return
        :param cursor: Cursor for pagination
        :return: List of concept descriptions as dictionaries or None if an error occurs
        """
        url = f"{self._client.base_url}/concept-descriptions"

        # Build query parameters

        params: dict[str, Any] = {}
        if id_short:
            params["idShort"] = id_short
        if is_case_of:
            params["isCaseOf"] = is_case_of
        if data_specification_ref:
            params["dataSpecificationRef"] = data_specification_ref
        if limit:
            params["limit"] = str(limit)
        if cursor:
            params["cursor"] = cursor

        self._client.set_token()  # ensures Authorization header is set

        try:
            response = self._session.get(url, timeout=self._client.time_out, params=params)
            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code != STATUS_CODE_200:
                log_response(response)
                return None

        except requests.exceptions.RequestException as e:
            _logger.error(f"Error call REST API: {e}")
            return None

        content = response.content.decode("utf-8")
        return json.loads(content)

    # GET /concept-descriptions/{conceptDescriptionIdentifier}
    def get_concept_description_by_id(self, concept_description_identifier: str):
        """Retrieves a specific concept description by its identifier. Experimental feature - may not be supported by all servers.

        :param concept_description_identifier: The unique identifier of the concept description
        :return: Concept description data as a dictionary or None if not found
        """
        url = f"{self._client.base_url}/concept-descriptions/{concept_description_identifier}"

        self._client.set_token()  # ensures Authorization header is set

        try:
            response = self._session.get(url, timeout=self._client.time_out)
            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code == STATUS_CODE_404:
                if self._client.get_log_intensity() == LogIntensity.HIGH:
                    _logger.warning(f"Concept description with id '{concept_description_identifier}' not found.")
                elif self._client.get_log_intensity() == LogIntensity.STANDARD:
                    _logger.debug(f"Concept description with id '{concept_description_identifier}' not found.")

                return None

            if response.status_code != STATUS_CODE_200:
                log_response(response)
                return None

        except requests.exceptions.RequestException as e:
            _logger.error(f"Error calling REST API: {e}")
            return None

        return response.json()

    # POST /concept-descriptions
    def post_concept_description(self, concept_description: dict) -> bool:
        """Creates a new concept description. Experimental feature - may not be supported by all servers.

        :param concept_description: Concept description data as a dictionary
        :return: True if creation was successful, False otherwise
        """
        url = f"{self._client.base_url}/concept-descriptions"

        self._client.set_token()  # ensures Authorization header is set

        try:
            response = self._session.post(url, json=concept_description, timeout=self._client.time_out)
            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code == STATUS_CODE_404:
                if self._client.get_log_intensity() == LogIntensity.HIGH:
                    _logger.warning("Concept descriptions endpoint not found.")
                elif self._client.get_log_intensity() == LogIntensity.STANDARD:
                    _logger.debug("Concept descriptions endpoint not found.")

                return False

            if response.status_code != STATUS_CODE_201:
                log_response(response)
                return False

        except requests.exceptions.RequestException as e:
            _logger.error(f"Error calling REST API: {e}")
            return False

        return True

    # DELETE /concept-descriptions/{conceptDescriptionIdentifier}
    def delete_concept_description_by_id(self, concept_description_identifier: str) -> bool:
        """Deletes a specific concept description by its identifier. Experimental feature - may not be supported by all servers.

        :param concept_description_identifier: The unique identifier of the concept description
        :return: True if deletion was successful, False otherwise
        """
        url = f"{self._client.base_url}/concept-descriptions/{concept_description_identifier}"

        self._client.set_token()  # ensures Authorization header is set

        try:
            response = self._session.delete(url, timeout=self._client.time_out)
            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code == STATUS_CODE_404:
                if self._client.get_log_intensity() == LogIntensity.HIGH:
                    _logger.warning(f"Concept description with id '{concept_description_identifier}' not found.")
                elif self._client.get_log_intensity() == LogIntensity.STANDARD:
                    _logger.debug(f"Concept description with id '{concept_description_identifier}' not found.")

                return False

            if response.status_code != STATUS_CODE_204:
                log_response(response)
                return False

        except requests.exceptions.RequestException as e:
            _logger.error(f"Error calling REST API: {e}")
            return False

        return True

    # GET /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/attachment
    def get_file_by_path_submodel_repo(self, submodel_identifier: str, id_short_path: str) -> bytes | None:
        """Downloads file content from a specific submodel element from the Submodel at a specified path. Experimental feature - may not be supported by all servers.

        :param submodel_identifier: The Submodels unique id
        :param id_short_path: IdShort path to the submodel element (dot-separated)
        :return: Attachment file data as bytes (octet-stream) or None if an error occurred
        """
        if not self._client.encoded_ids:
            submodel_identifier = encode_base_64(submodel_identifier)

        url = f"{self._client.base_url}/submodels/{submodel_identifier}/submodel-elements/{id_short_path}/attachment"

        self._client.set_token()  # ensures Authorization header is set

        try:
            response = self._session.get(url, timeout=self._client.time_out)
            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code == STATUS_CODE_404:
                if self._client.get_log_intensity() == LogIntensity.HIGH:
                    _logger.warning(
                        f"Submodel with id '{submodel_identifier}' or Submodel element with IDShort path '{id_short_path}' or file content not found."
                    )
                elif self._client.get_log_intensity() == LogIntensity.STANDARD:
                    _logger.debug(
                        f"Submodel with id '{submodel_identifier}' or Submodel element with IDShort path '{id_short_path}' or file content not found."
                    )

                return None

            if response.status_code != STATUS_CODE_200:
                log_response(response)
                return None

        except requests.exceptions.RequestException as e:
            _logger.error(f"Error calling REST API: {e}")
            return None

        return response.content

    # POST /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/attachment
    def post_file_by_path_submodel_repo(self, submodel_identifier: str, id_short_path: str, file: Path) -> bool:
        """Uploads file content to an existing submodel element at a specified path within submodel elements hierarchy. Experimental feature - may not be supported by all servers.

        :param submodel_identifier: The Submodels unique id
        :param id_short_path: IdShort path to the submodel element (dot-separated)
        :param file: Path to the file to upload as attachment
        :return: Attachment data as bytes or None if an error occurred
        """
        if file.exists() is False or not file.is_file():
            _logger.error(f"Attachment file '{file}' does not exist.")
            return False

        if not self._client.encoded_ids:
            submodel_identifier = encode_base_64(submodel_identifier)

        url = f"{self._client.base_url}/submodels/{submodel_identifier}/submodel-elements/{id_short_path}/attachment"

        self._client.set_token()

        try:
            mime_type, _ = mimetypes.guess_type(file)

            with file.open("rb") as f:
                files = {"file": (file.name, f, mime_type or "application/octet-stream")}
                response = self._session.post(url, files=files, timeout=self._client.time_out)

            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code == STATUS_CODE_404:
                if self._client.get_log_intensity() == LogIntensity.HIGH:
                    _logger.warning(f"Submodel with id '{submodel_identifier}' or Submodel element with IDShort path '{id_short_path}' not found.")
                elif self._client.get_log_intensity() == LogIntensity.STANDARD:
                    _logger.debug(f"Submodel with id '{submodel_identifier}' or Submodel element with IDShort path '{id_short_path}' not found.")

                return False

            # original dotnet server delivers 200 instead of 204
            if response.status_code not in (STATUS_CODE_200, STATUS_CODE_204):
                log_response(response)
                return False

        except requests.exceptions.RequestException as e:
            _logger.error(f"Error call REST API: {e}")
            return False

        return True

    # POST /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/attachment
    def post_file_by_path_submodel_repo_stream(
        self,
        submodel_identifier: str,
        id_short_path: str,
        file_octet_stream: Any,
        mime_type: str = "application/octet-stream",
        file_name: str = "attachment",
    ) -> bool:
        """Uploads file content to an existing submodel element at a specified path within submodel elements hierarchy. Experimental feature - may not be supported by all servers.

        :param submodel_identifier: The Submodels unique id
        :param id_short_path: IdShort path to the submodel element (dot-separated)
        :param file_octet_stream: File content as a byte stream
        :param mime_type: MIME type of the file
        :param file_name: Name of the file
        :return: True if the file was successfully uploaded, False otherwise
        """
        if file_octet_stream is None:
            _logger.error("Attachment file stream is None.")
            return False

        if not self._client.encoded_ids:
            submodel_identifier = encode_base_64(submodel_identifier)

        url = f"{self._client.base_url}/submodels/{submodel_identifier}/submodel-elements/{id_short_path}/attachment"

        self._client.set_token()

        try:
            files = {"file": (file_name, file_octet_stream, mime_type or "application/octet-stream")}
            response = self._session.post(url, files=files, timeout=self._client.time_out)

            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code == STATUS_CODE_404:
                if self._client.get_log_intensity() == LogIntensity.HIGH:
                    _logger.warning(f"Submodel with id '{submodel_identifier}' or Submodel element with IDShort path '{id_short_path}' not found.")
                elif self._client.get_log_intensity() == LogIntensity.STANDARD:
                    _logger.debug(f"Submodel with id '{submodel_identifier}' or Submodel element with IDShort path '{id_short_path}' not found.")

                return False

            # original dotnet server delivers 200 instead of 204
            if response.status_code not in (STATUS_CODE_200, STATUS_CODE_204):
                log_response(response)
                return False

        except requests.exceptions.RequestException as e:
            _logger.error(f"Error call REST API: {e}")
            return False

        return True

    # PUT /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/attachment
    def put_file_by_path_submodel_repo(self, submodel_identifier: str, id_short_path: str, file: Path) -> bool:
        """Uploads file content to an existing submodel element at a specified path within submodel elements hierarchy. Experimental feature - may not be supported by all servers.

        :param submodel_identifier: The Submodels unique id
        :param id_short_path: IdShort path to the submodel element (dot-separated)
        :param file: Path to the file to upload as attachment
        :return: Attachment data as bytes or None if an error occurred
        """
        if file.exists() is False or not file.is_file():
            _logger.error(f"Attachment file '{file}' does not exist.")
            return False

        if not self._client.encoded_ids:
            submodel_identifier = encode_base_64(submodel_identifier)

        url = f"{self._client.base_url}/submodels/{submodel_identifier}/submodel-elements/{id_short_path}/attachment"

        self._client.set_token()

        try:
            mime_type, _ = mimetypes.guess_type(file)

            with file.open("rb") as f:
                files = {"file": (file.name, f, mime_type or "application/octet-stream")}
                response = self._session.put(url, files=files, timeout=self._client.time_out)

            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code == STATUS_CODE_404:
                if self._client.get_log_intensity() == LogIntensity.HIGH:
                    _logger.warning(f"Submodel with id '{submodel_identifier}' or Submodel element with IDShort path '{id_short_path}' not found.")
                elif self._client.get_log_intensity() == LogIntensity.STANDARD:
                    _logger.debug(f"Submodel with id '{submodel_identifier}' or Submodel element with IDShort path '{id_short_path}' not found.")

                return False

            # original dotnet server delivers 200 instead of 204
            if response.status_code not in (STATUS_CODE_200, STATUS_CODE_204):
                log_response(response)
                return False

        except requests.exceptions.RequestException as e:
            _logger.error(f"Error call REST API: {e}")
            return False

        return True

    # PUT /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/attachment
    def put_file_by_path_submodel_repo_stream(
        self,
        submodel_identifier: str,
        id_short_path: str,
        file_octet_stream: Any,
        mime_type: str = "application/octet-stream",
        file_name: str = "attachment",
    ) -> bool:
        """Uploads file content to an existing submodel element at a specified path within submodel elements hierarchy. Experimental feature - may not be supported by all servers.

        :param submodel_identifier: The Submodels unique id
        :param id_short_path: IdShort path to the submodel element (dot-separated)
        :param file_octet_stream: File content as a byte stream
        :param mime_type: MIME type of the file
        :param file_name: Name of the file
        :return: Attachment data as bytes or None if an error occurred
        """
        if file_octet_stream is None:
            _logger.error("Attachment file stream is None.")
            return False

        if not self._client.encoded_ids:
            submodel_identifier = encode_base_64(submodel_identifier)

        url = f"{self._client.base_url}/submodels/{submodel_identifier}/submodel-elements/{id_short_path}/attachment"

        self._client.set_token()

        try:
            files = {"file": (file_name, file_octet_stream, mime_type or "application/octet-stream")}
            response = self._session.put(url, files=files, timeout=self._client.time_out)

            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code == STATUS_CODE_404:
                if self._client.get_log_intensity() == LogIntensity.HIGH:
                    _logger.warning(f"Submodel with id '{submodel_identifier}' or Submodel element with IDShort path '{id_short_path}' not found.")
                elif self._client.get_log_intensity() == LogIntensity.STANDARD:
                    _logger.debug(f"Submodel with id '{submodel_identifier}' or Submodel element with IDShort path '{id_short_path}' not found.")

                return False

            # original dotnet server delivers 200 instead of 204
            if response.status_code not in (STATUS_CODE_200, STATUS_CODE_204):
                log_response(response)
                return False

        except requests.exceptions.RequestException as e:
            _logger.error(f"Error call REST API: {e}")
            return False

        return True

    # DELETE /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/attachment
    def delete_file_by_path_submodel_repo(self, submodel_identifier: str, id_short_path: str) -> bool:
        """Deletes file content of an existing submodel element at a specified path within submodel elements hierarchy. Experimental feature - may not be supported by all servers.

        :param submodel_identifier: The Submodels unique id
        :param id_short_path: IdShort path to the submodel element (dot-separated)
        :return: True if deletion was successful, False otherwise
        """
        if not self._client.encoded_ids:
            submodel_identifier = encode_base_64(submodel_identifier)

        url = f"{self._client.base_url}/submodels/{submodel_identifier}/submodel-elements/{id_short_path}/attachment"

        self._client.set_token()

        try:
            response = self._session.delete(url, timeout=self._client.time_out)
            _logger.debug(f"Call REST API url '{response.url}'")

            if response.status_code == 404:
                if self._client.get_log_intensity() == LogIntensity.HIGH:
                    _logger.warning(f"Submodel with id '{submodel_identifier}' or Submodel element with IDShort path '{id_short_path}' not found.")
                elif self._client.get_log_intensity() == LogIntensity.STANDARD:
                    _logger.debug(f"Submodel with id '{submodel_identifier}' or Submodel element with IDShort path '{id_short_path}' not found.")

                return False

            if response.status_code != STATUS_CODE_200:
                log_response(response)
                return False

        except requests.exceptions.RequestException as e:
            _logger.error(f"Error calling REST API: {e}")
            return False

        return True

    def __post_multipart(self, url, files) -> requests.Response:
        headers = dict(self._session.headers)
        headers.pop("Content-Type", None)
        return self._session.post(url, headers=headers, files=files)
