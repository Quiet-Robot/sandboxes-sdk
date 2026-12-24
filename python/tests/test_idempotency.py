"""idempotency_key on create, create_many, exec and fork goes out as the Idempotency-Key header, never in the body.

    pip install -e python pytest && pytest python/tests
"""

import http.server
import json
import threading
from typing import Any, Dict, List, Tuple

import pytest

from quietrobot_sandboxes import Sandboxes

SEEN: List[Tuple[str, str, Any, Any]] = []


class _Api(http.server.BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
        SEEN.append((self.command, self.path, self.headers.get("Idempotency-Key"), body))
        if self.path.endswith("/exec"):
            out: Dict[str, Any] = {"id": "exe_1", "status": "completed", "exitCode": 0, "stdout": "", "stderr": ""}
        elif self.path.endswith("/batch"):
            out = {"sandboxes": [{"id": "sbx_1", "status": "running"}]}
        elif self.path.endswith("/fork"):
            out = {"snapshot": None, "sandboxes": [], "errors": []}
        else:
            out = {"id": "sbx_1", "status": "running"}
        data = json.dumps(out).encode()
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_: Any) -> None:
        pass


def test_the_key_travels_as_a_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_PROXY", "*")
    SEEN.clear()
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Api)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        qr = Sandboxes(api_key="qr_live_x", base_url=f"http://127.0.0.1:{srv.server_port}", timeout=5)
        s = qr.create(name="a", idempotency_key="k-create")
        qr.create_many(2, name="b", idempotency_key="k-batch")
        s.exec("echo hi", idempotency_key="k-exec")
        assert s.fork(2, idempotency_key="k-fork")["snapshot"] is None  # no snapshot_id was named
        qr.create(name="c")
    finally:
        srv.shutdown()
    assert [(p.split("/api/v1")[-1], k) for _, p, k, _ in SEEN] == [
        ("/sandboxes", "k-create"),
        ("/sandboxes/batch", "k-batch"),
        ("/sandboxes/sbx_1/exec", "k-exec"),
        ("/sandboxes/sbx_1/fork", "k-fork"),
        ("/sandboxes", None),
    ]
    assert SEEN[0][3] == {"name": "a"}
    assert SEEN[1][3] == {"count": 2, "sandbox": {"name": "b"}}
    assert SEEN[3][3] == {"count": 2}


def test_run_code_gives_the_second_run_its_own_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_PROXY", "*")
    SEEN.clear()
    execs = {"n": 0}

    class _Code(_Api):
        def do_POST(self) -> None:  # type: ignore[override]
            if not self.path.endswith("/exec"):
                return super().do_POST()
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
            SEEN.append((self.command, self.path, self.headers.get("Idempotency-Key"), body))
            execs["n"] += 1
            stdout = "QR_NO_KERNEL\n" if execs["n"] == 1 else "" if execs["n"] == 2 else '{"stdout":"","stderr":"","results":[],"error":null}\n'
            data = json.dumps({"id": "exe_1", "status": "completed", "exitCode": 0, "stdout": stdout, "stderr": ""}).encode()
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = http.server.HTTPServer(("127.0.0.1", 0), _Code)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        qr = Sandboxes(api_key="qr_live_x", base_url=f"http://127.0.0.1:{srv.server_port}", timeout=5)
        s = qr.create(name="a")
        s.run_code("1+1", idempotency_key="k-code")
    finally:
        srv.shutdown()
    assert [k for _, p, k, _ in SEEN if p.endswith("/exec")] == ["k-code", None, "k-code:cell-2"]


def test_exec_retry_reads_the_execution_when_the_answer_is_not_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_PROXY", "*")
    seen: List[str] = []

    class _Held(_Api):
        def _send(self, status: int, out: Dict[str, Any]) -> None:
            data = json.dumps(out).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            seen.append("GET " + self.path)
            self._send(200, {"id": "exe_7", "status": "completed", "exitCode": 0, "stdout": "hi\n", "stderr": ""})

        def do_POST(self) -> None:  # type: ignore[override]
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.path.endswith("/exec"):
                self._send(409, {"error": {"code": "idempotency_replay_not_stored", "message": "Read it at GET /v1/executions/exe_7.", "executionId": "exe_7"}})
            else:
                self._send(201, {"id": "sbx_1", "status": "running"})

    srv = http.server.HTTPServer(("127.0.0.1", 0), _Held)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        qr = Sandboxes(api_key="qr_live_x", base_url=f"http://127.0.0.1:{srv.server_port}", timeout=5)
        s = qr.create(name="a")
        e = s.exec("echo hi", idempotency_key="k")
    finally:
        srv.shutdown()
    assert e["stdout"] == "hi\n"
    assert any(x.endswith("/executions/exe_7") for x in seen)
