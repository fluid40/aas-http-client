# 📝 Changelog

## [1.4.1] - 2026-12-10

* Add native `AuthenticationSettings.Entra` / `EntraConfig` through existing client/wrapper factories for Client Secret and Managed Identity, with separately supplied client secrets.
* Add the optional `[entra]` extra; native credentials are created and closed by the SDK.
* Remove `request_auth` and `AuthMethod.custom`; authentication is selected exclusively through `_handle_auth_method()` from configured built-in methods.
* Update authentication documentation, regression tests and CI for native Entra support.

## [1.4.0] - 2026-12-10

* Add keyword-only `request_auth` (`requests.auth.AuthBase`) across existing client/wrapper entry points for application-managed authentication, including Entra ID.
* Preserve legacy defaults; reject invalid Bool values and active native/custom conflicts.
* Export AASAuthenticationError for custom final 401/403 responses without write retries.
* Add close() and failure cleanup while retaining caller ownership of credentials.
* Add offline transport, lifecycle and verified TLS tests
* Add an optional Entra ID example for Client Secret and Managed Identity with HTTPS target binding, redirect refusal and separate credential cleanup; Azure Identity remains an optional application dependency.
* Reject conflicting Workload Identity environments before Managed Identity credential construction while preserving hosting endpoint priority and explicit identity selection.

## [1.3.7] - 2026-11-30

* 🐛Fix: Refactor is_base_64_encoded function to handle padding correctly during Base64 encoding validation

## [1.3.6] - 2026-11-12

* 🧹Chore: Update basyx-python-sdk version to 2.2.0.
* 🚀Improvement: Enhance get_concept_descriptions method with query parameters.
* 🐛Fix: Update response status code check to include STATUS_CODE_204 for thumbnail deletion.
* ✨Feat: Enhance model builder with new AAS creation functions:
  + `create_base_asset_information`: Add parameter for specific asset IDs.
  + `create_specific_asset_id`: Add function to create specific asset IDs.
  + `create_base_aas_with_asset_information`: Add function to create a base AAS with parameter for asset information.

## [1.3.3] - 2026-11-06

* 🚀Improvement: Update encode function to handle padding option

## [1.3.2] - 2026-11-04

* ✨Feat: Add function to check if a string is base 64 encoded.

## [1.3.0] - 2026-09-08

* 🚀Improvement: Add experimental file upload methods by octet stream.

## [1.2.20] - 2026-09-03

* 🧹Chore: Refactor wrapper pagination classes to use singular 'result' instead of plural 'results' for consistency with JSON.
* ✨Feat: Add create_embedded_data_specification function to model builder.
* 🚀Improvement: Update dependencies in pyproject.toml and requirements.txt for consistency and version upgrades.

## [1.2.8] - 2026-08-26

* 🚀Improvement: Add delete concept descriptions functions to experimental implementations.

## [1.2.4] - 2026-08-25

* ✨Feat: Add concept descriptions functions to experimental implementations.

## [1.2.3] - 2026-08-14

* 🧹Chore: Upgrade package versions in requirements.txt for improved compatibility and features.

## [1.2.1] - 2026-08-13

* ✨Feat: Add deep copy function for framework objects to SDK tools.

## [1.2.0] - 2026-07-08

* 🚀Improvement: Enhance create_base_aas and create_base_asset_information functions in model builder to include asset_kind parameter for improved asset handling

## [1.1.10] - 2026-06-26

* 🚀Improvement: Add AASConnectionError for better error handling

## [1.1.8] - 2026-06-25

* 🚀Improvement: Improved error handling if connection to server could not be established

## [1.1.6] - 2026-06-25

* 🚀Improvement: Improved configuration model validation in creation of the client and the wrapper and allow using alias and internal name

## [1.1.3] - 2026-06-11

* 🚀Improvement: Improved logging in client creation.

## [1.1.1] - 2026-06-09

* 🚀Improvement: Expose authentication method in client.

## [1.1.0] - 2026-05-28

* 🚀Improvement: Update external packages to newest versions.

## [1.0.14] - 2026-05-20

* ✨Feat: Add stream upload method for thumbnail to shell.

## [1.0.12] - 2026-05-15

* 🚀Improvement: Add SSL verification option to token retrieval methods

## [1.0.11] - 2026-05-08

* 🚀Improvement: Enhance submodel management with validation in add/remove functions and add return success status

## [1.0.9] - 2026-04-25

* 🚀Improvement: Enable model builder to get empty display names and empty descriptions.

## [1.0.8] - 2026-04-24

* ✨Feat: Harmonize create function names for consistency across client and wrapper modules: `create_by_url`,  `create_by_dict` and `create_by_config`.

## [1.0.4] - 2026-03-26

* 📝Doc: Add [GitHub Pages](https://fluid40.github.io/aas-http-client) for documentation.

## [1.0.0] - 2026-02-17

* ✨Feat: Implement all endpoints from BaSxy Java SDK 'aas-registry', 'submodel-registry' and 'aas-environment'.
* 🚀Improvement: Update all packages to latest versions.

## [0.9.7] - 2026-02-17

* 🚀Improvement: General code improvements.

## [0.9.6] - 2026-02-17

* 🚀Improvement: Use urlsafe base64 encoding/decoding.

## [0.9.5] - 2026-02-03

* 🚀Improvement: Reorder authentication method handling for improved logic flow.

## [0.9.4] - 2026-01-20

* ✨Feat: Update package dependencies.

## [0.9.2] - 2026-01-16

* ✨Feat: Add generic endpoint implementations (GET, PATCH, PUT, POST and DELETE) for handling individual endpoints (e.g. from descriptors) to the client.

## [0.9.1] - 2026-01-08

* 🐛Fix: Rename the client sub-modules ('client.shell' to 'client.shell--s--' and 'client.submodels' to 'client.submodel--s--') so that they conform to the naming convention for endpoints.

## [0.9.0] - 2026-01-08

* ✨Feat: Add endpoints for Submodel reference handling to wrapper and client ('client.shell')

## [0.8.5] - 2026-01-08

* ✨Feat: Add endpoints for AAS thumbnail handling to wrapper and client ('client.shell')

## [0.8.2] - 2026-01-07

* ✨Feat: Improve oAuth authentication handling and add oAuth Token caching.
* 🐛Fix: Fix handling of decoded / encoded IDs in registry implementations.

## [0.8.0] - 2026-01-06

* ✨Feat: Add missing endpoints for Submodel-Registry server communication ('client.submodel_registry'). Not available in wrapper.

## [0.7.5] - 2026-01-06

* ✨Feat: Add missing endpoints for AAS-Registry server communication ('client.shell_registry'). Not available in wrapper.

## [0.7.2] - 2026-01-05

* 📝Doc: Update documentation

## [0.7.1] - 2025-12-18

* 🐛Fix: Replace package 'python-magic' with package 'puremagic'.

## [0.7.0] - 2025-12-18

* ✨Feat: Add first endpoints for SM-Registry server communication ('client.submodel_registry'). Not available in wrapper.

## [0.6.2] - 2025-12-17

* ✨Feat: Add endpoints for './attachment' in submodel repository ('client.experimental', 'wrapper.experimental_...'). Experimental feature - may not be supported by all servers.

## [0.6.1] - 2025-12-10

* ✨Feat: Update 'basyx-python-sdk' package to version 2.0.0

## [0.6.0] - 2025-12-09

* ✨Feat: Add first endpoints for AAS-Registry server communication ('client.shell_registry'). Not available in wrapper.

## [0.5.6] - 2025-12-01

* 🐛Fix: Bugfix in parameter name 'EncodeIds'

## [0.5.5] - 2025-12-01

* ♻️Refactor: Move the specific endpoint implementations to sub-modules ('client.shell' and 'client.submodel')

## [0.5.4] - 2025-12-01

* ✨Feat: Add an 'encode' parameter to enable or disable the requirement for all IDs used in API requests to be Base64-encoded.

## [0.2.6] - 2025-08-18

* 🧹Chore: Automated release notes added to GitHub releases.

## [0.2.5] - 2025-08-18

* ♻️Refactor: The names of the functions have been adapted to correspond to the operation names in the specification.

* ✨Feat        - Feature
* 🐛Fix         - Bugfix
* 📝Doc         - Documentation
* ♻️Refactor    - Refactor
* 🧹Chore       - Chore
* 🚀Improvement - Improvement
