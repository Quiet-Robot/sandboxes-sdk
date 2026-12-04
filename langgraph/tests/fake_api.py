"""A small stand-in for the Sandboxes API, for tests.

Each sandbox is a temporary folder and commands run in it with bash, so the
real Python SDK talks to it over HTTP. Commands matching HOLD wait for
approval until a test calls decide(). Snapshots copy the folder.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

HOME = "/home/sandbox"


class FakeApi:
    def __init__(self, hold: str = r"deploy"):
        self.hold = re.compile(hold)
        self.root = tempfile.mkdtemp(prefix="fake-qr-")
        self.sandboxes: Dict[str, Dict[str, Any]] = {}
        self.executions: Dict[str, Dict[str, Any]] = {}
        self.snapshots: Dict[str, Dict[str, Any]] = {}
        #: Graph runs by id, newest last. Managed runs stay queued until a test moves them on.
        self.runs: Dict[str, Dict[str, Any]] = {}
        #: Every command that actually ran, in order: (sandbox id, cmd).
        self.ran: List[tuple] = []
        self.calls: List[tuple] = []
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        api = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def _go(self, method: str) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                u = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                status, body = api.handle(method, u.path.removeprefix("/api/v1"), q, raw)
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/octet-stream" if isinstance(body, bytes) else "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self._go("GET")

            def do_POST(self) -> None:
                self._go("POST")

            def do_PUT(self) -> None:
                self._go("PUT")

            def do_DELETE(self) -> None:
                self._go("DELETE")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self) -> None:
        self.server.shutdown()
        shutil.rmtree(self.root, ignore_errors=True)

    # -- helpers for tests -----------------------------------------------

    def id(self, prefix: str) -> str:
        return f"{prefix}_{next(self._ids)}"

    def pending(self) -> List[Dict[str, Any]]:
        return [e for e in self.executions.values() if e["status"] == "pending_approval"]

    def decide(self, execution_id: str, approve: bool = True) -> None:
        e = self.executions[execution_id]
        assert e["status"] == "pending_approval"
        e["approval"] = {"reason": "matches deploy", "decidedBy": "person@example.com", "decidedAt": "now", "note": None if approve else "not today"}
        if approve:
            self._run(e)
        else:
            e["status"] = "denied"

    def live(self) -> List[Dict[str, Any]]:
        return [s for s in self.sandboxes.values() if s["status"] in ("running", "paused")]

    # -- the API ---------------------------------------------------------

    def dir(self, sid: str) -> str:
        return os.path.join(self.root, sid)

    def local(self, sid: str, path: Optional[str]) -> str:
        p = path or HOME
        if p.startswith(HOME):
            p = p[len(HOME):].lstrip("/")
        return os.path.join(self.dir(sid), p)

    def _run(self, e: Dict[str, Any]) -> None:
        sid = e["sandboxId"]
        self.ran.append((sid, e["cmd"]))
        cwd = self.local(sid, e.get("cwd"))
        r = subprocess.run(["bash", "-c", e["cmd"]], cwd=cwd, capture_output=True, text=True, env={**os.environ, "HOME": self.dir(sid)})
        e.update(status="completed", exitCode=r.returncode, stdout=r.stdout, stderr=r.stderr)

    def handle(self, method: str, path: str, q: Dict[str, str], raw: bytes) -> "tuple[int, Any]":
        self.calls.append((method, path))
        body = json.loads(raw) if raw and method in ("POST",) and raw[:1] == b"{" else {}
        parts = [p for p in path.split("/") if p]
        with self._lock:
            if parts == ["sandboxes"] and method == "POST":
                sid = self.id("sbx")
                os.makedirs(self.dir(sid))
                s = {"id": sid, "status": "running", "template": body.get("template"), "metadata": body.get("metadata") or {},
                     "timeoutSec": body.get("timeoutSec"), "autoPauseSec": body.get("autoPauseSec")}
                self.sandboxes[sid] = s
                return 201, s
            if parts == ["sandboxes"] and method == "GET":
                rows = [s for s in self.sandboxes.values() if not q.get("status") or s["status"] == q["status"]]
                return 200, {"sandboxes": rows}
            if parts[:1] == ["executions"] and method == "GET":
                return 200, self.executions[parts[1]]
            if parts[:1] == ["snapshots"] and method == "DELETE":
                snap = self.snapshots.pop(parts[1], None)
                if snap:
                    shutil.rmtree(snap["dir"], ignore_errors=True)
                return 200, {"deleted": True}
            if parts[:1] in (["graph-templates"], ["graphs"], ["runs"]):
                return self.graphs(method, parts, q, body)
            if parts[:1] != ["sandboxes"] or len(parts) < 2:
                return 404, {"error": {"code": "not_found", "message": path}}
            sid = parts[1]
            s = self.sandboxes.get(sid)
            if s is None:
                return 404, {"error": {"code": "not_found", "message": "No such sandbox"}}
            rest = parts[2:]
            if not rest and method == "GET":
                return 200, s
            if not rest and method == "DELETE":
                s["status"] = "destroyed"
                return 200, s
            if rest == ["pause"]:
                s["status"] = "paused"
                return 200, s
            if s["status"] == "destroyed":
                return 409, {"error": {"code": "not_running", "message": "Sandbox is destroyed"}}
            if rest == ["exec"]:
                e = {"id": self.id("exe"), "sandboxId": sid, "cmd": body["cmd"], "cwd": body.get("cwd"), "status": "running",
                     "exitCode": None, "stdout": "", "stderr": "", "approval": None}
                self.executions[e["id"]] = e
                s["status"] = "running"
                if self.hold.search(body["cmd"]):
                    e["status"] = "pending_approval"
                    e["approval"] = {"reason": "matches deploy", "decidedBy": None, "decidedAt": None, "note": None}
                    return 202, e
                self._run(e)
                return 200, e
            if rest == ["snapshots"]:
                snap_id = self.id("snp")
                d = os.path.join(self.root, snap_id)
                shutil.copytree(self.dir(sid), d)
                self.snapshots[snap_id] = {"id": snap_id, "dir": d, "sandbox": sid}
                return 200, {"id": snap_id, "status": "ready", "name": None}
            if rest == ["rewind"]:
                snap = self.snapshots[body["snapshotId"]]
                shutil.rmtree(self.dir(sid))
                shutil.copytree(snap["dir"], self.dir(sid))
                return 200, {"sandbox": s, "savedSnapshot": None}
            if rest == ["files"] and method == "GET":
                try:
                    with open(self.local(sid, q.get("path")), "rb") as f:
                        return 200, f.read()
                except FileNotFoundError:
                    return 404, {"error": {"code": "not_found", "message": "No such file"}}
            if rest == ["files"] and method == "PUT":
                p = self.local(sid, q.get("path"))
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as f:
                    f.write(raw)
                return 200, {"path": q.get("path"), "bytes": len(raw)}
            if rest == ["files", "list"]:
                d = self.local(sid, q.get("path"))
                entries = [{"type": "dir" if os.path.isdir(os.path.join(d, n)) else "file", "size": os.path.getsize(os.path.join(d, n)), "path": n}
                           for n in sorted(os.listdir(d))]
                return 200, {"entries": entries}
        return 404, {"error": {"code": "not_found", "message": path}}

    # -- loops and graphs ------------------------------------------------

    TEMPLATE = {
        "name": "Fix until tests pass",
        "start": "test",
        "nodes": [{"id": "test", "kind": "run", "cmd": "python3 test.py", "passRate": 0.4}, {"id": "fix", "kind": "run", "cmd": "./fix.sh"}],
        "edges": [{"from": "test", "to": "fix", "when": "fail"}, {"from": "fix", "to": "test", "when": "always"}],
    }
    GUARDS = {"maxLoops": 5, "timeSec": 300, "budgetUsd": 0.25}

    def forecast(self, graph: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "trials": 2000, "costUsd": {"p50": 0.0009, "p90": 0.0014, "max": 0.002, "mean": 0.001},
            "seconds": {"p50": 38, "p90": 55}, "loops": {"mean": 2.8, "p90": 4},
            "outcomes": {"done": 1800, "failed": 0, "guard": 200}, "guardHits": {"loops": 0.1, "time": 0, "budget": 0},
            "maxSandboxes": 1, "worstCaseUsd": 0.0031, "worstCaseWhy": "the time cap (300s) on up to 1 sandbox",
            "estimates": {n["id"]: {"sec": 5, "passRate": 0.9, "source": "default"} for n in graph.get("nodes", [])}, "hourlyUsd": 0.045,
        }

    def _source(self, body: Dict[str, Any]) -> "tuple[Optional[Dict[str, Any]], Optional[str]]":
        if body.get("template"):
            return (dict(self.TEMPLATE) if body["template"] == "fix-until-pass" else None), body["template"]
        g = body.get("graph")
        if not g or not g.get("nodes") or not g.get("start"):
            return None, None
        if any("id" not in n for n in g["nodes"]):
            return None, None
        return g, None

    def graphs(self, method: str, parts: List[str], q: Dict[str, str], body: Dict[str, Any]) -> "tuple[int, Any]":
        bad = (400, {"error": {"code": "bad_graph", "message": "Give a graph with a start and nodes, or a template id"}})
        if parts == ["graph-templates"]:
            return 200, {"templates": [{"id": "fix-until-pass", "name": self.TEMPLATE["name"], "description": "Test, fix, test again.",
                                        "graph": self.TEMPLATE, "guards": self.GUARDS}]}
        if parts == ["graphs", "simulate"] and method == "POST":
            g, t = self._source(body)
            if g is None:
                return bad
            return 200, {"graph": g, "template": t, "guards": {**self.GUARDS, **(body.get("guards") or {})},
                         "size": body.get("size") or {"cpuClass": "standard", "cpus": 1, "memoryMb": 2048}, "forecast": self.forecast(g)}
        if parts == ["runs"] and method == "POST":
            g, t = self._source(body)
            if g is None:
                return bad
            rid = self.id("run")
            run = {"id": rid, "name": g.get("name") or "Graph", "template": t, "mode": body.get("mode") or "managed",
                   "status": "running" if body.get("mode") == "external" else "queued",
                   "guards": {**self.GUARDS, **(body.get("guards") or {})}, "size": body.get("size"), "loops": 0, "costUsd": 0,
                   "elapsedSec": 0, "stopReason": None, "error": None, "sandboxes": {}, "graph": g, "forecast": self.forecast(g),
                   "metadata": body.get("metadata") or {}, "steps": [], "createdAt": "now", "startedAt": "now", "finishedAt": None}
            self.runs[rid] = run
            return 201, run
        if parts == ["runs"] and method == "GET":
            rows = list(reversed(list(self.runs.values())))[: int(q.get("limit") or 20)]
            return 200, {"runs": [{k: v for k, v in r.items() if k != "steps"} for r in rows]}
        run = self.runs.get(parts[1]) if len(parts) > 1 else None
        if run is None:
            return 404, {"error": {"code": "not_found", "message": "No such run"}}
        rest = parts[2:]
        if not rest and method == "GET":
            return 200, run
        if rest == ["cancel"]:
            if run["status"] in ("queued", "running"):
                run.update(status="cancelled", finishedAt="now")
            return 200, run
        if rest == ["finish"]:
            if run["mode"] != "external":
                return 409, {"error": {"code": "not_external", "message": "Only an external run is finished by its caller"}}
            if body.get("status") not in ("done", "failed"):
                return 400, {"error": {"code": "bad_status", "message": "status is done or failed"}}
            if run["status"] == "running":
                run.update(status=body["status"], error=body.get("error"), finishedAt="now")
            return 200, run
        if rest == ["steps"] and method == "POST":
            if run["mode"] != "external":
                return 409, {"error": {"code": "not_external", "message": "Steps are reported only for an external run"}}
            if run["status"] != "running":
                return 200, {"step": None, "stop": True, "reason": run.get("stopReason") or f"the run is {run['status']}"}
            fields = {k: body.get(k) for k in ("label", "sandboxId", "snapshotId", "message", "startedAt", "finishedAt") if body.get(k) is not None}
            steps = run["steps"]
            open_step = next((s for s in reversed(steps) if s["node"] == body["node"] and s["status"] in ("running", "waiting")), None)
            if open_step:
                open_step.update(status=body["status"], **fields)
                step = open_step
            else:
                if any(s["node"] == body["node"] for s in steps):
                    run["loops"] += 1
                step = {"id": self.id("stp"), "seq": len(steps) + 1, "node": body["node"], "status": body["status"], **fields}
                steps.append(step)
            if run["loops"] >= run["guards"]["maxLoops"]:
                reason = f"the loop guard ({run['guards']['maxLoops']} loops)"
                run.update(status="stopped", stopReason=reason, finishedAt="now")
                return 200, {"step": step, "stop": True, "reason": reason}
            return 200, {"step": step, "stop": False, "reason": None}
        return 404, {"error": {"code": "not_found", "message": "/".join(parts)}}

    def advance(self, run_id: str, steps: List[Dict[str, Any]], status: Optional[str] = None) -> None:
        """Moves a managed run on: appends steps and, given a status, ends it."""
        run = self.runs[run_id]
        for s in steps:
            run["steps"].append({"id": self.id("stp"), "seq": len(run["steps"]) + 1, **s})
        run["status"] = status or "running"
