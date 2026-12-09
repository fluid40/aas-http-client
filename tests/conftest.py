"""Offline import setup and a shared loopback HTTP server for transport tests."""

import importlib
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec, module_from_spec, spec_from_file_location
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest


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
def http_server(monkeypatch, tmp_path):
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
    state.base_url = f"http://127.0.0.1:{server.server_port}"
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
