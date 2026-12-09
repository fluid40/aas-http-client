"""Offline import setup and a shared loopback HTTP server for transport tests."""

import importlib
import ipaddress
import json
import ssl
import sys
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec, module_from_spec, spec_from_file_location
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def pytest_configure():
    """Disable only the package's import-time PyPI update check before collection."""
    package_spec = find_spec("aas_http_client")
    if package_spec is None or package_spec.origin is None:
        raise RuntimeError("Install aas-http-client before running its tests")

    name = "aas_http_client.utilities.version_check"
    spec = spec_from_file_location(name, Path(package_spec.origin).parent / "utilities" / "version_check.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load the package update-check module")

    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[name] = module
    with patch.object(module, "check_for_update"):
        importlib.import_module("aas_http_client")


@pytest.fixture
def tls_material(tmp_path):
    """Generate an ephemeral CA and a separately signed loopback server identity."""
    ca_key = ec.generate_private_key(ec.SECP256R1())
    server_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic test CA")])
    server_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(server_name)
        .issuer_name(ca_name)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1")), x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    ca_file, cert_file, key_file = (tmp_path / name for name in ("ca.pem", "server.pem", "server-key.pem"))
    ca_file.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(server_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return ca_file, cert_file, key_file


@pytest.fixture
def http_server(monkeypatch, tmp_path, request):
    """Record real requests and allow per-method/path status, body and redirects.

    responses[(method, path)] = (status_code, JSON-or-bytes body, headers).
    Routing ignores query strings; the recorded path includes them. All default
    token values are synthetic. Each test owns a fresh server and request log.
    """
    # Native OAuth uses requests.post(), independently of the SDK session settings.
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("NETRC", str(tmp_path / "absent.netrc"))
    state = SimpleNamespace(requests=[], responses={})

    class Handler(BaseHTTPRequestHandler):
        def handle_request(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            state.requests.append(
                {
                    "method": self.command,
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                    "headers": dict(self.headers),
                    "content_type": self.headers.get("Content-Type", ""),
                    "body": body,
                }
            )
            path = urlsplit(self.path).path
            default_body = {"result": []}
            if path == "/token":
                default_body = {"access_token": "synthetic-token-1", "token_type": "Bearer", "expires_in": 3600}
            status, response_body, headers = state.responses.get((self.command, path), (200, default_body, {}))
            content = response_body if isinstance(response_body, bytes) else json.dumps(response_body).encode("utf-8")
            if status in (204, 304):
                content = b""
            self.send_response(status)
            self.send_header("Content-Type", headers.get("Content-Type", "application/json"))
            self.send_header("Content-Length", str(len(content)))
            for name, value in headers.items():
                if name.lower() not in {"content-type", "content-length"}:
                    self.send_header(name, value)
            self.end_headers()
            self.wfile.write(content)

        # BaseHTTPRequestHandler dispatches to these exact method names.
        do_GET = handle_request  # noqa: N815
        do_POST = handle_request  # noqa: N815
        do_PUT = handle_request  # noqa: N815
        do_PATCH = handle_request  # noqa: N815
        do_DELETE = handle_request  # noqa: N815

        def log_message(self, _format, *_args):
            """Keep synthetic request data out of the default stderr access log."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    scheme = "http"
    if getattr(request, "param", None) == "https":
        ca_file, cert_file, key_file = request.getfixturevalue("tls_material")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert_file, key_file)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        state.ca_file = str(ca_file)
        scheme = "https"
    state.base_url = f"{scheme}://127.0.0.1:{server.server_port}"
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
