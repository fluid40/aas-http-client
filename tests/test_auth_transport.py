"""Provider-neutral Auth over actual SDK transports, policies and verified TLS."""

# ruff: noqa: S101
import json
from unittest.mock import Mock
from urllib.parse import unquote, urlsplit

import pytest
import requests
from basyx.aas import model
from requests.auth import AuthBase

from aas_http_client import AASAuthenticationError, AasHttpClient, aas_client, sdk_wrapper
from aas_http_client.utilities.encoder import encode_base_64
from aas_http_client.utilities.sdk_tools import convert_to_dict


class ChangingAuth(AuthBase):
    def __init__(self):
        self.token = "synthetic-first"  # noqa: S105 -- synthetic marker only
        self.failure = False
        self.calls = 0

    def __call__(self, request):
        self.calls += 1
        request.headers.pop("Authorization", None)
        if self.failure:
            raise AASAuthenticationError from None
        request.headers["Authorization"] = "Bearer " + self.token
        return request


class SignedAuth(ChangingAuth):
    def __call__(self, request):
        request = super().__call__(request)
        request.headers["Authorization"] = "Signature " + self.token
        request.headers["X-Synthetic-Signature"] = "signed-" + self.token
        return request


class TargetAuth(ChangingAuth):
    """Test-only caller policy: exact origin and decoded path space; no redirects."""

    def __init__(self, base_url):
        super().__init__()
        self.target = urlsplit(base_url)
        self.last_request = None

    def __call__(self, request):
        self.last_request = request
        target = urlsplit(request.url)
        path = unquote(target.path)
        base = self.target.path.rstrip("/")
        if (
            (target.scheme, target.hostname, target.port) != (self.target.scheme, self.target.hostname, self.target.port)
            or target.username
            or target.password
            or target.fragment
            or "\\" in path
            or "%" in path
            or any(part in {".", ".."} for part in path.split("/"))
            or not (path == base or path.startswith(base + "/"))
        ):
            raise AASAuthenticationError from None
        request = super().__call__(request)
        request.register_hook("response", self.check_redirect)
        return request

    def check_redirect(self, response, **_kwargs):
        if response.status_code in {301, 302, 303, 307, 308}:
            response.close()
            raise AASAuthenticationError from None
        return response


PAYLOAD = {"id": "synthetic-id"}
ATTACHMENT = "/submodels/id/submodel-elements/Document/attachment"
THUMBNAIL = "/shells/id/asset-information/thumbnail"
OPERATIONS = [
    ("shell-post", "POST", "/shells", 201, PAYLOAD, lambda c, _f: c.shells.post_asset_administration_shell(PAYLOAD)),
    ("shell-put", "PUT", "/shells/id", 204, True, lambda c, _f: c.shells.put_asset_administration_shell_by_id("id", PAYLOAD)),
    ("submodel-post", "POST", "/submodels", 201, PAYLOAD, lambda c, _f: c.submodels.post_submodel(PAYLOAD)),
    ("submodel-put", "PUT", "/submodels/id", 204, True, lambda c, _f: c.submodels.put_submodels_by_id("id", PAYLOAD)),
    (
        "shell-registry",
        "GET",
        "/shell-descriptors/id",
        200,
        PAYLOAD,
        lambda c, _f: c.shell_registry.get_asset_administration_shell_descriptor_by_id("id"),
    ),
    ("submodel-registry", "GET", "/submodel-descriptors/id", 200, PAYLOAD, lambda c, _f: c.submodel_registry.get_submodel_descriptor_by_id("id")),
    ("concept-get", "GET", "/concept-descriptions/id", 200, PAYLOAD, lambda c, _f: c.experimental.get_concept_description_by_id("id")),
    ("concept-post", "POST", "/concept-descriptions", 201, True, lambda c, _f: c.experimental.post_concept_description(PAYLOAD)),
    ("thumbnail-stream", "PUT", THUMBNAIL, 204, True, lambda c, f: c.shells.put_thumbnail_aas_repository_stream("id", f.name, f.read_bytes())),
    ("thumbnail-file", "PUT", THUMBNAIL, 204, True, lambda c, f: c.shells.put_thumbnail_aas_repository("id", f.name, f)),
    (
        "attachment-put-stream",
        "PUT",
        ATTACHMENT,
        204,
        True,
        lambda c, f: c.experimental.put_file_by_path_submodel_repo_stream("id", "Document", f.read_bytes()),
    ),
    ("attachment-put-file", "PUT", ATTACHMENT, 204, True, lambda c, f: c.experimental.put_file_by_path_submodel_repo("id", "Document", f)),
    (
        "attachment-post-stream",
        "POST",
        ATTACHMENT,
        204,
        True,
        lambda c, f: c.experimental.post_file_by_path_submodel_repo_stream("id", "Document", f.read_bytes()),
    ),
    ("attachment-post-file", "POST", ATTACHMENT, 204, True, lambda c, f: c.experimental.post_file_by_path_submodel_repo("id", "Document", f)),
    ("submodel-delete", "DELETE", "/submodels/id", 204, True, lambda c, _f: c.submodels.delete_submodel_by_id("id")),
    ("attachment-delete", "DELETE", ATTACHMENT, 200, True, lambda c, _f: c.experimental.delete_file_by_path_submodel_repo("id", "Document")),
    (
        "attachment-download",
        "GET",
        ATTACHMENT,
        200,
        b"synthetic-payload",
        lambda c, _f: c.experimental.get_file_by_path_submodel_repo("id", "Document"),
    ),
    ("thumbnail-download", "GET", THUMBNAIL, 200, b"synthetic-payload", lambda c, _f: c.shells.get_thumbnail_aas_repository("id")),
    ("generic-get", "GET", "/endpoint", 200, PAYLOAD, lambda c, _f: c.get_endpoint(c.base_url + "/endpoint")),
]


@pytest.mark.parametrize("auth_type", [ChangingAuth, SignedAuth], ids=["bearer", "signature"])
@pytest.mark.parametrize(("name", "method", "path", "status", "expected", "operation"), OPERATIONS, ids=[case[0] for case in OPERATIONS])
def test_each_transport_refreshes_and_aborts_before_send(http_server, tmp_path, auth_type, name, method, path, status, expected, operation):
    file = tmp_path / "synthetic.txt"
    file.write_bytes(b"synthetic-payload")
    auth = auth_type()
    client = aas_client.create_by_url(http_server.base_url, trust_env=False, request_auth=auth)
    body = expected if isinstance(expected, (dict, bytes)) else {}
    http_server.responses[method, path] = (status, body, {})
    try:
        assert http_server.requests[0]["authorization"].endswith("synthetic-first")
        http_server.requests.clear()
        for token in ("synthetic-first", "synthetic-second"):
            auth.token = token
            assert operation(client, file) == expected
            event = http_server.requests[-1]
            assert (event["method"], event["path"].split("?")[0]) == (method, path)
            schema = "Signature" if auth_type is SignedAuth else "Bearer"
            assert event["authorization"] == schema + " " + token
            if auth_type is SignedAuth:
                assert event["headers"]["X-Synthetic-Signature"] == "signed-" + token
            if "stream" in name or name.endswith("-file"):
                assert event["content_type"].startswith("multipart/form-data;")
                assert b"synthetic-payload" in event["body"]
            elif method in {"POST", "PUT"}:
                assert event["content_type"] == "application/json"
                assert json.loads(event["body"]) == PAYLOAD
        auth.failure = True
        with pytest.raises(AASAuthenticationError):
            operation(client, file)
        assert len(http_server.requests) == 2
        assert auth.calls == 4
    finally:
        client.close()


def test_engine_twelve_operations_use_actual_wrapper_and_client(http_server, tmp_path):
    auth = ChangingAuth()
    shell = model.AssetAdministrationShell(
        asset_information=model.AssetInformation(asset_kind=model.AssetKind.TYPE, global_asset_id="urn:synthetic:asset"), id_="urn:synthetic:shell"
    )
    submodel = model.Submodel(id_="urn:synthetic:submodel")
    sid, mid = encode_base_64(shell.id), encode_base_64(submodel.id)
    for route, obj in [("shells", shell), ("submodels", submodel)]:
        http_server.responses["POST", "/" + route] = (201, convert_to_dict(obj), {})
        http_server.responses["PUT", "/" + route + "/" + encode_base_64(obj.id)] = (204, b"", {})
    http_server.responses["POST", "/concept-descriptions"] = (201, {}, {})
    http_server.responses["DELETE", "/submodels/" + mid] = (204, b"", {})
    wrapper = sdk_wrapper.create_by_dict({"BaseUrl": http_server.base_url, "TrustEnv": False}, request_auth=auth)
    client = wrapper.get_client()
    file = tmp_path / "synthetic.txt"
    file.write_bytes(b"synthetic-payload")
    try:
        assert wrapper.post_asset_administration_shell(shell) is not None
        assert wrapper.put_asset_administration_shell_by_id(sid, shell)
        assert wrapper.post_submodel(submodel) is not None
        assert wrapper.put_submodels_by_id(mid, submodel)
        assert client.shell_registry.get_asset_administration_shell_descriptor_by_id(sid) is not None
        assert client.submodel_registry.get_submodel_descriptor_by_id(mid) is not None
        assert client.experimental.get_concept_description_by_id("concept") is not None
        assert client.experimental.post_concept_description({"id": "synthetic"})
        assert client.shells.put_thumbnail_aas_repository_stream(sid, file.name, file.read_bytes())
        assert wrapper.experimental_put_file_by_path_submodel_repo_stream(mid, "Document", file.read_bytes())
        assert wrapper.experimental_put_file_by_path_submodel_repo(mid, "Marking", file)
        assert wrapper.delete_submodel_by_id(mid)
        assert len(http_server.requests) == 13
        assert all(event["authorization"] == "Bearer synthetic-first" for event in http_server.requests)
        assert sum(event["content_type"].startswith("multipart/") for event in http_server.requests) == 3
    finally:
        wrapper.close()


def test_two_clients_keep_identities_separate(http_server):
    first, second = ChangingAuth(), SignedAuth()
    first.token, second.token = "synthetic-one", "synthetic-two"
    a = aas_client.create_by_url(http_server.base_url, trust_env=False, request_auth=first)
    b = aas_client.create_by_url(http_server.base_url, trust_env=False, request_auth=second)
    try:
        http_server.requests.clear()
        a.get_root()
        b.get_root()
        first.token = "synthetic-new"  # noqa: S105 -- synthetic marker only
        a.get_root()
        b.get_root()
        assert [event["authorization"] for event in http_server.requests] == [
            "Bearer synthetic-one",
            "Signature synthetic-two",
            "Bearer synthetic-new",
            "Signature synthetic-two",
        ]
        assert a.get_session() is not b.get_session()
    finally:
        a.close()
        b.close()


@pytest.mark.parametrize("foreign", ["http://localhost:1/api/endpoint", "/elsewhere", "/api2/endpoint", "/api/%2e%2e/outside", "/api/%255coutside"])
def test_caller_can_reject_target_before_credentials(http_server, foreign):
    base = http_server.base_url + "/api"
    auth = TargetAuth(base)
    client = aas_client.create_by_url(base, trust_env=False, request_auth=auth)
    try:
        http_server.requests.clear()
        target = foreign if foreign.startswith("http") else http_server.base_url + foreign
        with pytest.raises(AASAuthenticationError):
            client.get_endpoint(target)
        assert "Authorization" not in auth.last_request.headers
        assert auth.calls == 1
        assert http_server.requests == []
    finally:
        client.close()


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("location", ["/api/next", "http://localhost:1/foreign"])
def test_caller_redirect_hook_stops_before_following(http_server, status, location):
    base = http_server.base_url + "/api"
    auth = TargetAuth(base)
    http_server.responses["GET", "/api/redirect"] = (status, {}, {"Location": location})
    client = aas_client.create_by_url(base, trust_env=False, request_auth=auth)
    try:
        http_server.requests.clear()
        with pytest.raises(AASAuthenticationError):
            client.get_endpoint(base + "/redirect")
        assert [event["path"] for event in http_server.requests] == ["/api/redirect"]
    finally:
        client.close()


@pytest.mark.parametrize("encoded", [False, True])
def test_encoded_id_setting_is_preserved(http_server, encoded):
    client = aas_client.create_by_url(http_server.base_url, encoded_ids=encoded, trust_env=False, request_auth=ChangingAuth())
    try:
        assert client.submodels.get_submodel_by_id("urn:synthetic:submodel") is not None
        expected = "urn:synthetic:submodel" if encoded else encode_base_64("urn:synthetic:submodel")
        assert http_server.requests[-1]["path"] == "/submodels/" + expected
    finally:
        client.close()


@pytest.mark.parametrize("trust_env", [False, True])
def test_explicit_proxy_and_request_timeout_reach_transport(http_server, monkeypatch, trust_env):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    # The fixture acts as a real local forward proxy; its log records absolute URLs.
    client = aas_client.create_by_url(
        "http://synthetic.invalid/api",
        http_proxy=http_server.base_url,
        https_proxy=http_server.base_url,
        time_out=7,
        trust_env=trust_env,
        request_auth=ChangingAuth(),
    )
    try:
        session = client.get_session()
        assert session.trust_env is trust_env
        assert session.proxies == {"http": http_server.base_url, "https": http_server.base_url}
        send = Mock(wraps=session.send)
        monkeypatch.setattr(session, "send", send)
        assert client.submodels.get_submodel_by_id("id") is not None
        assert send.call_args.kwargs["timeout"] == 7
        assert send.call_args.kwargs["verify"] is True
        assert send.call_args.kwargs["proxies"]["http"] == http_server.base_url
        assert http_server.requests[0]["path"] == "http://synthetic.invalid/api/shells"
        assert http_server.requests[-1]["path"] == "http://synthetic.invalid/api/submodels/id"
        assert http_server.requests[-1]["authorization"] == "Bearer synthetic-first"
    finally:
        client.close()


@pytest.mark.parametrize("http_server", ["https"], indirect=True)
@pytest.mark.parametrize("trust_env", [False, True])
def test_local_https_requires_and_accepts_test_ca(http_server, monkeypatch, trust_env):
    base = http_server.base_url
    with requests.Session() as session:
        session.trust_env = False
        with pytest.raises(requests.exceptions.SSLError):
            session.get(base + "/untrusted", timeout=3)
    assert http_server.requests == []
    auth = TargetAuth(base)
    if trust_env:
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", http_server.ca_file)
        client = aas_client.create_by_url(base, trust_env=True, request_auth=auth)
    else:
        client = AasHttpClient(BaseUrl=base, TrustEnv=False)
        client.initialize(request_auth=auth)
        client.get_session().verify = http_server.ca_file
    try:
        assert client.get_root() == {"result": []}
        assert client.get_session().verify is not False
        assert all(event["authorization"] == "Bearer synthetic-first" for event in http_server.requests)
        assert client.submodels.get_submodel_by_id("id") is not None
    finally:
        client.close()


@pytest.mark.parametrize("trust_env", [False, True])
def test_environment_proxy_obeys_trust_env(http_server, monkeypatch, trust_env):
    monkeypatch.setenv("HTTP_PROXY", http_server.base_url)
    monkeypatch.setenv("http_proxy", http_server.base_url)
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("no_proxy", "")
    client = aas_client.create_by_url(http_server.base_url, trust_env=trust_env, request_auth=ChangingAuth())
    try:
        expected = http_server.base_url + "/shells" if trust_env else "/shells"
        assert http_server.requests[0]["path"] == expected
        assert http_server.requests[0]["authorization"] == "Bearer synthetic-first"
    finally:
        client.close()


@pytest.mark.parametrize("ssl_verify", [False, True])
def test_ssl_verify_option_reaches_shared_session_on_synthetic_http(http_server, ssl_verify):
    # HTTP only here; the separate HTTPS tests always verify the certificate.
    client = aas_client.create_by_url(http_server.base_url, ssl_verify=ssl_verify, trust_env=False, request_auth=ChangingAuth())
    try:
        assert client.get_session().verify is ssl_verify
        assert client.get_root() == {"result": []}
    finally:
        client.close()
