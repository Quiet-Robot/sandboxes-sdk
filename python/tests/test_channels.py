"""Channels in the Python SDK and the qr CLI, against a small in-process
stand-in for the API (standard library only): with an API key, and from
inside a sandbox through QR_CHANNELS_URL with no key.

    pip install -e python pytest && pytest python/tests/test_channels.py
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from quietrobot_sandboxes import Channels, Sandboxes, SandboxesError
from quietrobot_sandboxes.cli import main


class Store:
    def __init__(self):
        self.msgs = {}
        self.calls = []


def make_server(store):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _answer(self, status, body):
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _handle(self, method):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n)) if n else None
            store.calls.append((method, self.path, body, self.headers.get("Authorization")))
            path, _, query = self.path.partition("?")
            for prefix in ("/api/v1/channels", "/channels.qr/sbx_a"):
                if path.startswith(prefix):
                    rest = [p for p in path[len(prefix):].split("/") if p]
                    break
            else:
                return self._answer(404, {"error": {"code": "not_found", "message": path}})
            if not rest and method == "GET":
                return self._answer(200, {"channels": [{"name": k, "lastSeq": len(v), "messages": len(v), "waiting": sum(1 for m in v if not m.get("takenAt"))} for k, v in store.msgs.items()]})
            name = rest[0]
            if name == "nope":
                return self._answer(403, {"error": {"code": "forbidden", "message": "This sandbox may only use the channels it was started with: jobs"}})
            box = store.msgs.setdefault(name, [])
            if rest[1:] == ["messages"] and method == "POST":
                m = {"channel": name, "seq": len(box) + 1, "body": body["body"], "from": {"kind": "api_key", "id": "k", "label": "key test"}, "createdAt": "2030-01-01T00:00:00Z"}
                box.append(m)
                return self._answer(201, m)
            if rest[1:] == ["messages"]:
                q = dict(p.split("=") for p in query.split("&") if p)
                after = 0 if q.get("after", "0") == "latest" else int(q.get("after", 0))
                got = [m for m in box if m["seq"] > after]
                return self._answer(200, {"channel": name, "messages": got, "next": got[-1]["seq"] if got else after})
            if rest[1:] == ["take"]:
                free = [m for m in box if not m.get("takenAt")]
                if free:
                    free[0]["takenAt"] = "now"
                return self._answer(200, {"channel": name, "message": free[0] if free else None})
            if len(rest) == 4 and rest[3] == "ack":
                return self._answer(200, {**box[int(rest[2]) - 1], "doneAt": "now"})
            if method == "DELETE":
                store.msgs.pop(name, None)
                return self._answer(200, {"deleted": True})
            return self._answer(404, {"error": {"code": "not_found", "message": path}})

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_DELETE(self):
            self._handle("DELETE")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def api():
    store = Store()
    srv = make_server(store)
    yield store, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_sdk_with_a_key(api):
    store, url = api
    qr = Sandboxes(api_key="qr_live_x", base_url=url)
    m = qr.channels.send("jobs", {"task": 1})
    assert m["seq"] == 1
    qr.channels.send("jobs", "two")
    r = qr.channels.read("jobs", after=1, wait=3)
    assert [x["body"] for x in r["messages"]] == ["two"] and r["next"] == 2
    assert qr.channels.take("jobs", lease_sec=30)["seq"] == 1
    assert qr.channels.ack("jobs", 1)["doneAt"]
    assert qr.channels.list()[0]["name"] == "jobs"
    assert qr.channels.delete("jobs") == {"deleted": True}
    assert ("GET", "/api/v1/channels/jobs/messages?after=1&wait=3", None, "Bearer qr_live_x") in store.calls
    assert store.calls[0][2] == {"body": {"task": 1}}
    assert all(c[3] == "Bearer qr_live_x" for c in store.calls)


def test_in_sandbox_needs_no_key(api, monkeypatch):
    store, url = api
    monkeypatch.setenv("QR_CHANNELS_URL", f"{url}/channels.qr/sbx_a")
    here = Channels.in_sandbox()
    here.send("jobs", "hello")
    assert here.take("jobs")["body"] == "hello"
    assert here.take("jobs") is None
    with pytest.raises(SandboxesError) as e:
        here.send("nope", 1)
    assert e.value.status == 403 and e.value.code == "forbidden"
    with pytest.raises(SandboxesError):
        here.delete("jobs")
    assert all(c[3] is None for c in store.calls), "no key leaves the sandbox"
    monkeypatch.delenv("QR_CHANNELS_URL")
    with pytest.raises(RuntimeError):
        Channels.in_sandbox()


def test_cli_inside_a_sandbox(api, monkeypatch, capsys):
    store, url = api
    monkeypatch.delenv("QR_API_KEY", raising=False)
    monkeypatch.setenv("QR_CHANNELS_URL", f"{url}/channels.qr/sbx_a")
    assert main(["channels", "send", "jobs", '{"n": 1}', "--json-body"]) == 0
    assert main(["channels", "send", "jobs", "plain words"]) == 0
    assert main(["channels", "read", "jobs"]) == 0
    out = capsys.readouterr().out
    assert '{"n": 1}' in out and "plain words" in out
    assert main(["channels", "take", "jobs", "--lease", "30"]) == 0
    assert "qr channels ack jobs 1" in capsys.readouterr().out
    assert main(["channels", "take", "jobs"]) == 0
    assert main(["channels", "take", "jobs"]) == 3, "exit 3 when there's nothing to take"
    assert main(["channels", "send", "nope", "x"]) == 1
    assert "only use the channels it was started with" in capsys.readouterr().err
    assert store.calls[0][2] == {"body": {"n": 1}}
    assert all(c[3] is None for c in store.calls)
