"""Private networks in the Python SDK and the qr CLI, against a small in-process
stand-in for the API (standard library only).

    pip install -e python pytest && pytest python/tests/test_private_network.py
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from quietrobot_sandboxes import Sandboxes
from quietrobot_sandboxes.cli import main

IN = {"name": "shop", "host": "db", "ports": [5432], "address": "db.internal"}


@pytest.fixture
def api(monkeypatch):
    calls = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _handle(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n)) if n else None
            calls.append((self.command, self.path.split("/api/v1")[1], body))
            if self.path.endswith("/private-networks"):
                out = {"networks": [{"name": "shop", "sandboxes": [{"id": "sbx_a", "name": None, "status": "running", "host": "db", "address": "db.internal", "ports": [5432]}]}]}
            else:
                left = self.command == "DELETE"
                out = {"id": "sbx_a", "status": "running", "privateNetwork": None if left else IN}
            raw = json.dumps(out).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_PUT = do_DELETE = _handle

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("QR_API_KEY", "qr_live_test")
    monkeypatch.setenv("QR_BASE_URL", f"http://127.0.0.1:{srv.server_port}/api")
    yield calls
    srv.shutdown()
    srv.server_close()


def test_create_change_and_leave(api):
    qr = Sandboxes()
    s = qr.create(private_network={"name": "shop", "host": "db", "ports": [5432]})
    assert api[-1][2]["privateNetwork"] == {"name": "shop", "host": "db", "ports": [5432]}
    assert s.info["privateNetwork"]["address"] == "db.internal"
    s.set_private_network(ports=[])
    assert api[-1] == ("PUT", "/sandboxes/sbx_a/private-network", {"ports": []})
    s.leave_private_network()
    assert api[-1][:2] == ("DELETE", "/sandboxes/sbx_a/private-network")
    assert s.info["privateNetwork"] is None
    assert qr.private_networks()[0]["name"] == "shop"
    qr.create()
    assert "privateNetwork" not in api[-1][2]


def test_cli(api, capsys):
    assert main(["create", "--private-network", "shop", "--private-host", "db", "--private-port", "5432", "--private-port", "6379"]) == 0
    assert next(c for c in api if c[0] == "POST")[2]["privateNetwork"] == {"name": "shop", "host": "db", "ports": [5432, 6379]}
    capsys.readouterr()
    assert main(["private-networks"]) == 0
    assert "db.internal  5432  sbx_a running" in capsys.readouterr().out
    assert main(["private-network", "sbx_a"]) == 0
    assert "db.internal in shop, open ports: 5432" in capsys.readouterr().out
    assert not [c for c in api if c[0] == "PUT"], "showing it changes nothing"
    assert main(["private-network", "sbx_a", "--no-ports"]) == 0
    assert api[-1][2] == {"ports": []}
    assert main(["private-network", "sbx_a", "--leave"]) == 0
    assert "in no private network" in capsys.readouterr().out


def test_cli_needs_the_network_for_a_name_or_a_port(api):
    with pytest.raises(SystemExit):
        main(["create", "--private-port", "5432"])
    assert api == []
