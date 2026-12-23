"""Many sandboxes in one call: create_many, destroy_many and destroy_matching,
`qr create --count` and `qr rm` with several ids or --meta.

    pip install -e python pytest && pytest python/tests
"""

import http.server
import json
import threading
from typing import Any, List, Tuple

import pytest

from quietrobot_sandboxes import Sandboxes, SandboxesError
from quietrobot_sandboxes import cli
from quietrobot_sandboxes.client import Sandbox


def client(answers: Any) -> Tuple[Sandboxes, List[Tuple[str, str, Any, Any]]]:
    """A client whose request() records each call and answers from answers(method, path, body, n)."""
    calls: List[Tuple[str, str, Any, Any]] = []
    qr = Sandboxes(api_key="qr_live_x", base_url="https://example.invalid")

    def request(method: str, path: str, body: Any = None, timeout: Any = None, **_: Any) -> Any:
        calls.append((method, path, body, timeout))
        return answers(method, path, body, len(calls))

    qr.request = request  # type: ignore[method-assign]
    return qr, calls


def test_create_many_sends_the_create_options() -> None:
    qr, calls = client(
        lambda *_: {
            "sandboxes": [{"id": "sbx_1", "name": "w-1", "status": "running"}, {"id": "sbx_2", "name": "w-2", "status": "running"}],
            "failed": [{"code": "capacity", "message": "No room"}],
        }
    )
    r = qr.create_many(3, name="w", template="base", cpu_class="performance", metadata={"batch": "b1"}, identity_hosts=["api.example.com"])
    assert [s.id for s in r["sandboxes"]] == ["sbx_1", "sbx_2"]
    assert isinstance(r["sandboxes"][0], Sandbox)
    assert r["failed"] == [{"code": "capacity", "message": "No room"}]
    method, path, body, timeout = calls[0]
    assert (method, path) == ("POST", "/sandboxes/batch")
    assert body == {
        "count": 3,
        "sandbox": {"name": "w", "template": "base", "cpuClass": "performance", "metadata": {"batch": "b1"}, "identity": {"hosts": ["api.example.com"]}},
    }
    # A batch can take three minutes: it waits longer than the client's default 120 s.
    assert timeout >= 300


def test_create_many_refuses_run_and_unknown_options() -> None:
    qr, calls = client(lambda *_: {})
    with pytest.raises(TypeError, match="run isn't taken"):
        qr.create_many(2, run="ls")
    with pytest.raises(TypeError, match="unknown option 'cpu'"):
        qr.create_many(2, cpu=2)
    assert calls == []


def test_create_still_sends_the_same_body() -> None:
    qr, calls = client(lambda *_: {"id": "sbx_1", "status": "running"})
    qr.create(name="a", run="echo hi", memory_mb=4096, browser_login="acme-crm")
    body = calls[0][2]
    assert {k: v for k, v in body.items() if v is not None} == {"name": "a", "run": {"cmd": "echo hi"}, "memoryMb": 4096, "browserLogin": "acme-crm"}
    assert calls[0][3] is None


def test_create_and_create_many_send_disk_gb() -> None:
    qr, calls = client(lambda method, path, *_: {"sandboxes": [], "failed": []} if path.endswith("/batch") else {"id": "sbx_1", "status": "running"})
    qr.create(disk_gb=16)
    qr.create_many(2, disk_gb=32)
    assert {k: v for k, v in calls[0][2].items() if v is not None} == {"diskGb": 16}
    assert calls[1][2] == {"count": 2, "sandbox": {"diskGb": 32}}


def test_destroy_many_never_sends_an_empty_request() -> None:
    qr, calls = client(lambda *_: {"destroyed": ["sbx_1"], "notFound": ["gone"], "failed": [], "more": False})
    assert qr.destroy_many(["sbx_1", "gone"]) == {"destroyed": ["sbx_1"], "notFound": ["gone"], "failed": [], "more": False}
    qr.destroy_many(["sbx_1"], metadata={"batch": "b1"})
    qr.destroy_many(metadata={"batch": "b1"})
    assert [c[2] for c in calls] == [{"ids": ["sbx_1", "gone"]}, {"ids": ["sbx_1"], "metadata": {"batch": "b1"}}, {"metadata": {"batch": "b1"}}]
    for bad in (lambda: qr.destroy_many(), lambda: qr.destroy_many([]), lambda: qr.destroy_many(metadata={}), lambda: qr.destroy_matching({})):
        with pytest.raises(ValueError):
            bad()
    with pytest.raises(TypeError):
        qr.destroy_many("sbx_1")  # type: ignore[arg-type]
    assert len(calls) == 3


def test_destroy_matching_calls_again_while_more_match() -> None:
    pages = [
        {"destroyed": ["sbx_1"], "notFound": [], "failed": [{"id": "sbx_2", "code": "internal", "message": "x"}], "more": True},
        {"destroyed": ["sbx_2", "sbx_3"], "notFound": [], "failed": [], "more": False},
    ]
    qr, calls = client(lambda m, p, b, n: pages[n - 1])
    r = qr.destroy_matching({"batch": "b1"})
    assert r == {"destroyed": ["sbx_1", "sbx_2", "sbx_3"], "notFound": [], "failed": [], "more": False}
    assert len(calls) == 2

    stuck = {"destroyed": [], "notFound": [], "failed": [{"id": "sbx_9", "code": "internal", "message": "x"}], "more": True}
    qr, calls = client(lambda *_: stuck)
    r = qr.destroy_matching({"batch": "b1"})
    assert len(calls) == 1 and r["more"] is True and [f["id"] for f in r["failed"]] == ["sbx_9"]


class _Api(http.server.BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        out = json.dumps({"error": {"code": "rate_limited", "message": "Too many creates"}}).encode()
        self.send_response(429)
        self.send_header("Content-Type", "application/json")
        self.send_header("Retry-After", "17")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *_: Any) -> None:
        pass


def test_a_refused_batch_raises_with_retry_after_and_keeps_the_client_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_PROXY", "*")
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Api)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        qr = Sandboxes(api_key="qr_live_x", base_url=f"http://127.0.0.1:{srv.server_port}", timeout=5)
        with pytest.raises(SandboxesError) as e:
            qr.create_many(50)
        assert (e.value.status, e.value.code, e.value.retry_after) == (429, "rate_limited", 17)
        conn = qr._local.conn
        assert conn is None or conn.timeout == 5
    finally:
        srv.shutdown()


class _FakeClient:
    calls: List[Tuple[str, Any, Any]] = []

    def __init__(self, **_: Any) -> None:
        pass

    def create_many(self, count: int, **options: Any) -> Any:
        self.calls.append(("create_many", count, options))
        return {"sandboxes": [Sandbox(self, {"id": "sbx_1", "status": "running"})], "failed": [{"code": "capacity", "message": "No room"}]}  # type: ignore[arg-type]

    def destroy_many(self, ids: Any = None, *, metadata: Any = None, **_: Any) -> Any:
        self.calls.append(("destroy_many", ids, metadata))
        return {"destroyed": list(ids), "notFound": [], "failed": [], "more": False}

    def destroy_matching(self, metadata: Any, **_: Any) -> Any:
        self.calls.append(("destroy_matching", None, metadata))
        return {"destroyed": ["sbx_1", "sbx_2"], "notFound": [], "failed": [], "more": False}


def test_cli_create_count_and_rm(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setattr(cli, "Sandboxes", _FakeClient)
    _FakeClient.calls = []
    assert cli.main(["create", "--count", "2", "--name", "w", "--template", "base", "--meta", "batch=b1"]) == 0
    out = capsys.readouterr()
    assert out.out.strip() == "sbx_1"
    assert "capacity" in out.err
    kind, count, options = _FakeClient.calls[0]
    assert (kind, count, options["name"], options["template"], options["metadata"]) == ("create_many", 2, "w", "base", {"batch": "b1"})
    _FakeClient.calls = []
    assert cli.main(["create", "--count", "2", "--disk-gb", "16"]) == 0
    capsys.readouterr()
    assert _FakeClient.calls[0][2]["disk_gb"] == 16
    _FakeClient.calls = []
    assert cli.main(["create", "--count", "2", "--idempotency-key", "k-1"]) == 0
    capsys.readouterr()
    assert _FakeClient.calls[0][2]["idempotency_key"] == "k-1"

    assert cli.main(["rm", "--meta", "batch=b1"]) == 0
    assert capsys.readouterr().out.split() == ["sbx_1", "sbx_2"]
    assert cli.main(["rm", "sbx_1", "sbx_2", "--meta", "batch=b1"]) == 0
    assert _FakeClient.calls[1:] == [("destroy_matching", None, {"batch": "b1"}), ("destroy_many", ["sbx_1", "sbx_2"], {"batch": "b1"})]

    # Never everything: no ids and no --meta is refused before any call.
    assert cli.main(["rm"]) == 2
    assert "never destroys everything" in capsys.readouterr().err
    assert len(_FakeClient.calls) == 3


def test_discard_volume_changes_is_sent_only_when_asked() -> None:
    qr, calls = client(lambda method, *_: {"id": "sbx_1", "status": "stopped"} if method == "DELETE" else {"destroyed": ["sbx_1"]})
    s = Sandbox(qr, {"id": "sbx_1", "status": "running"})
    s.destroy()
    s.destroy(discard_volume_changes=True)
    qr.destroy_many(["sbx_1"], discard_volume_changes=True)
    qr.destroy_matching({"a": "b"}, discard_volume_changes=True)
    assert [c[1:3] for c in calls] == [
        ("/sandboxes/sbx_1", None),
        ("/sandboxes/sbx_1?discardVolumeChanges=true", None),
        ("/sandboxes/destroy", {"ids": ["sbx_1"], "discardVolumeChanges": True}),
        ("/sandboxes/destroy", {"metadata": {"a": "b"}, "discardVolumeChanges": True}),
    ]
