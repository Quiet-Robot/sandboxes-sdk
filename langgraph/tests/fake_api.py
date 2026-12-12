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
        #: Saved flows by id, each with its "versions" (newest first).
        self.flows: Dict[str, Dict[str, Any]] = {}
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

            def do_PATCH(self) -> None:
                self._go("PATCH")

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
        # The command's env, with sandbox paths in it pointed at the sandbox's folder.
        extra = {k: self.local(sid, v) if v.startswith(HOME) else v for k, v in (e.get("env") or {}).items()}
        r = subprocess.run(["bash", "-c", e["cmd"]], cwd=cwd, capture_output=True, text=True, env={**os.environ, **extra, "HOME": self.dir(sid)})
        e.update(status="completed", exitCode=r.returncode, stdout=r.stdout, stderr=r.stderr)

    def handle(self, method: str, path: str, q: Dict[str, str], raw: bytes) -> "tuple[int, Any]":
        self.calls.append((method, path))
        parts = [p for p in path.split("/") if p]
        as_json = method == "POST" or (method in ("PUT", "PATCH") and parts[:1] == ["flows"])
        body = json.loads(raw) if raw and as_json and raw[:1] == b"{" else {}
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
            if parts[:1] in (["recipes"], ["flows"], ["agents"]):
                return self.saved(method, parts, q, body)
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
                e = {"id": self.id("exe"), "sandboxId": sid, "cmd": body["cmd"], "cwd": body.get("cwd"), "env": body.get("env"), "status": "running",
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
        recipe = body.get("recipe") or body.get("template")
        if recipe:
            return (dict(self.TEMPLATE) if recipe == "fix-until-pass" else None), recipe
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
        flow = None
        if body.get("flow") and method == "POST":
            flow = self.flows.get(body["flow"])
            if flow is None:
                return 404, {"error": {"code": "not_found", "message": "No flow with that id"}}
            body = {**body, "graph": flow["graph"], "guards": body.get("guards") or flow["guards"]}
        if parts == ["graphs", "simulate"] and method == "POST":
            g, t = self._source(body)
            if g is None:
                return bad
            return 200, {"graph": g.get("name") or "Graph", "recipe": t, "template": t, "guards": {**self.GUARDS, **(body.get("guards") or {})},
                         "size": body.get("size") or {"cpuClass": "standard", "cpus": 1, "memoryMb": 2048}, "forecast": self.forecast(g)}
        if parts == ["runs"] and method == "POST":
            g, t = self._source(body)
            if g is None:
                return bad
            rid = self.id("run")
            run = {"id": rid, "name": g.get("name") or "Graph", "recipe": t, "template": t, "flowId": flow and flow["id"],
                   "flowVersion": flow and flow["versions"][0]["version"], "mode": body.get("mode") or "managed",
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
            fields = {k: body.get(k) for k in ("label", "sandboxId", "snapshotId", "message", "output", "startedAt", "finishedAt") if body.get(k) is not None}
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

    # -- recipes and saved flows -----------------------------------------

    RECIPE = {"id": "fix-until-pass", "name": TEMPLATE["name"], "shape": "a loop", "category": "Coding", "icon": "loop",
              "description": "Test, fix, test again.", "guards": GUARDS, "graph": TEMPLATE}
    BLANK = {"name": "Untitled flow", "template": "base", "start": "start",
             "nodes": [{"id": "start", "kind": "run", "label": "Start", "cmd": "echo 'Hello from a sandbox'"}], "edges": []}
    # The Library: one agent that is a recipe, one of its own with a graph.
    NOTES = {"name": "Note taker", "start": "notes", "memory": True,
             "nodes": [{"id": "notes", "kind": "agent", "label": "Take notes", "goal": "Write notes.md from {{setup.topic}}", "tools": ["Read", "Write"]},
                       {"id": "ok", "kind": "approval", "label": "Keep them?", "ask": "Keep the notes?"}],
             "edges": [{"from": "notes", "to": "ok"}]}
    LIBRARY = [
        {"id": "note-taker", "name": "Note taker", "purpose": "Writes notes on a topic and asks before keeping them.", "category": "Writing",
         "level": "starter", "recipe": None, "needsKey": True, "agents": 1, "skills": [], "helpers": [], "apps": [], "approvals": 1, "memory": True},
        {"id": "fix-until-pass", "name": "Test fixer", "purpose": "Fixes a failing test.", "category": "Coding",
         "level": "starter", "recipe": "fix-until-pass", "needsKey": False, "agents": 1, "skills": [], "helpers": ["reviewer"], "apps": ["GitHub"],
         "approvals": 0, "memory": False},
    ]

    def _agent_uses(self, g: Dict[str, Any]) -> Dict[str, Any]:
        nodes = g.get("nodes") or []
        return {"agents": sum(n.get("kind") == "agent" for n in nodes), "skills": [], "helpers": [], "apps": [],
                "approvals": sum(n.get("kind") == "approval" for n in nodes), "memory": bool(g.get("memory"))}

    def _flow(self, f: Dict[str, Any]) -> Dict[str, Any]:
        problem = None if f["graph"].get("nodes") else "Add a step before this flow can run"
        out = {k: v for k, v in f.items() if k != "versions"}
        return {**out, "starter": f["recipe"], "runnable": problem is None, "problem": problem}

    def _record(self, f: Dict[str, Any], note: Optional[str]) -> int:
        n = f["versions"][0]["version"] + 1 if f["versions"] else 1
        f["versions"].insert(0, {"version": n, "createdAt": "now", "createdBy": "key", "note": note, "steps": len(f["graph"].get("nodes") or []),
                                 "name": f["name"], "graph": f["graph"], "guards": f["guards"], "layout": f["layout"]})
        return n

    def saved(self, method: str, parts: List[str], q: Dict[str, str], body: Dict[str, Any]) -> "tuple[int, Any]":
        def missing(what: str) -> "tuple[int, Any]":
            return 404, {"error": {"code": "not_found", "message": f"No {what} with that id"}}

        def invalid(message: str) -> "tuple[int, Any]":
            return 400, {"error": {"code": "invalid_request", "message": message}}

        if parts == ["agents"]:
            rows = [self._flow(f) for f in reversed(list(self.flows.values())) if any(n.get("kind") == "agent" for n in f["graph"].get("nodes") or [])]
            return 200, {"agents": [{"id": f["id"], "name": f["name"], "recipe": f["recipe"], "runnable": f["runnable"], "problem": f["problem"],
                                     "purpose": "Write notes.md from", **self._agent_uses(f["graph"]), "memoryWaiting": 0, "lastRun": None,
                                     "createdAt": f["createdAt"], "updatedAt": f["updatedAt"]} for f in rows]}
        if parts == ["agents", "library"]:
            return 200, {"agents": self.LIBRARY}
        if parts[:2] == ["agents", "library"] and len(parts) == 3:
            a = next((x for x in self.LIBRARY if x["id"] == parts[2]), None)
            if not a:
                return 404, {"error": {"code": "not_found", "message": "No agent in the Library with that id"}}
            return 200, {**a, "graph": self.TEMPLATE if a["recipe"] else self.NOTES, "guards": {**self.GUARDS, "maxLoops": 1}}
        if parts == ["recipes"]:
            return 200, {"recipes": [self.RECIPE]}
        if parts[0] == "recipes":
            return (200, self.RECIPE) if parts[1:] == [self.RECIPE["id"]] else missing("recipe")
        if parts == ["flows"] and method == "GET":
            rows = [self._flow(f) for f in reversed(list(self.flows.values()))]
            return 200, {"flows": [{**{k: v for k, v in f.items() if k not in ("graph", "guards", "layout")}, "steps": len(f["graph"].get("nodes") or [])}
                                   for f in rows]}
        if parts == ["flows"] and method == "POST":
            recipe = body.get("recipe")
            if recipe and body.get("graph"):
                return invalid("Send graph or recipe, not both")
            if recipe and recipe != self.RECIPE["id"]:
                return invalid(f"No recipe called {recipe}")
            g = self.TEMPLATE if recipe else body.get("graph") or self.BLANK
            if not isinstance(g.get("nodes"), list):
                return invalid("graph.nodes must be a list")
            name = body.get("name") or g.get("name") or "Untitled flow"
            f = {"id": self.id("flw"), "name": name, "graph": {**g, "name": name}, "guards": {**self.GUARDS, **(body.get("guards") or {})},
                 "layout": body.get("layout") or {}, "recipe": recipe, "createdAt": "now", "updatedAt": "now", "versions": []}
            self._record(f, "Created")
            self.flows[f["id"]] = f
            return 201, self._flow(f)
        if parts == ["flows", "draft"]:
            if len(body.get("description") or "") < 8:
                return invalid("description must be 8 to 2,000 characters")
            g = {"name": "Weekly summary", "start": "fetch", "secrets": ["ANTHROPIC_API_KEY"],
                 "nodes": [{"id": "fetch", "kind": "run", "label": "Fetch", "cmd": "echo hi"},
                           {"id": "ok", "kind": "branch", "label": "Did it work?", "question": "Fetch passed", "from": "fetch"}],
                 "edges": [{"from": "fetch", "to": "ok", "when": "always"}]}
            d = {"name": g["name"], "summary": ["Fetches the issues.", "Checks the fetch worked."], "graph": g, "guards": self.GUARDS,
                 "key": body.get("key") or "ANTHROPIC_API_KEY", "costUsd": 0.04}
            if body.get("save"):
                f = {"id": self.id("flw"), "name": g["name"], "graph": g, "guards": self.GUARDS, "layout": {}, "recipe": None,
                     "createdAt": "now", "updatedAt": "now", "versions": []}
                self._record(f, "Created")
                self.flows[f["id"]] = f
                return 201, {**d, "flowId": f["id"]}
            return 200, d
        if parts == ["flows", "schema"]:
            return 200, {"$id": f"{self.url}/api/v1/flows/schema", "title": "Agent Playground flow"}
        if parts == ["flows", "validate"]:
            if body.get("flow") and body["flow"] not in self.flows:
                return missing("flow")
            g = self.flows[body["flow"]]["graph"] if body.get("flow") else self.TEMPLATE if body.get("recipe") else body.get("graph") or {}
            lanes = max([len(n.get("lanes") or []) for n in g.get("nodes") or [] if n.get("kind") == "fork"] or [0])
            problems = []
            if not g.get("nodes"):
                problems.append({"message": "graph.nodes must be a list of at least one step", "code": "invalid_flow", "path": "/graph/nodes"})
            if lanes + 1 > 3:
                problems.append({"message": f"Needs Pay as you go: runs {lanes + 1} sandboxes at once, and Free runs 3", "code": "plan_limit"})
            return 200, {"valid": not problems, "problems": problems, "sandboxes": {"atOnce": lanes + 1, "limit": 3, "plan": "free"}, "policy": {}}
        f = self.flows.get(parts[1])
        if f is None:
            return missing("flow")
        rest = parts[2:]
        if rest == ["export"]:
            doc = {"$schema": f"{self.url}/api/v1/flows/schema", "name": f["name"], "graph": f["graph"], "guards": f["guards"]}
            return 200, {**doc, **({"layout": f["layout"]} if f["layout"] else {})}
        if not rest and method == "GET":
            return 200, self._flow(f)
        if not rest and method == "PUT":
            f.update({k: body[k] for k in ("name", "graph", "guards", "layout") if k in body}, updatedAt="later")
            return 200, self._flow(f)
        if not rest and method == "DELETE":
            del self.flows[f["id"]]
            return 200, {"id": f["id"], "deleted": True}
        if rest == ["versions"] and method == "GET":
            return 200, {"versions": [{k: v[k] for k in ("version", "createdAt", "createdBy", "note", "steps")} for v in f["versions"]]}
        if rest == ["versions"] and method == "POST":
            return 201, {"version": self._record(f, body.get("note"))}
        if rest[:1] == ["versions"] or rest == ["restore"]:
            want = body.get("version") if rest == ["restore"] else rest[1]
            v = next((v for v in f["versions"] if str(v["version"]) == str(want)), None)
            if v is None:
                return 404, {"error": {"code": "not_found", "message": f"This flow has no version {want}. Only the newest 50 are kept."}}
            if rest != ["restore"]:
                return 200, v
            f.update(graph=v["graph"], guards=v["guards"], layout=v["layout"])
            self._record(f, f"Restored version {v['version']}")
            return 200, self._flow(f)
        if rest == ["runs"] and method == "POST":
            for k in ("flow", "graph", "recipe", "template", "mode"):
                if k in body:
                    return invalid(f"{k} isn't taken here: this runs the flow in the address")
            return self.graphs("POST", ["runs"], q, {**body, "flow": f["id"]})
        if rest == ["runs"]:
            rows = [r for r in reversed(list(self.runs.values())) if r.get("flowId") == f["id"]][: int(q.get("limit") or 20)]
            return 200, {"runs": [{k: v for k, v in r.items() if k != "steps"} for r in rows]}
        return 404, {"error": {"code": "not_found", "message": "/".join(parts)}}

    def advance(self, run_id: str, steps: List[Dict[str, Any]], status: Optional[str] = None) -> None:
        """Moves a managed run on: appends steps and, given a status, ends it."""
        run = self.runs[run_id]
        for s in steps:
            run["steps"].append({"id": self.id("stp"), "seq": len(run["steps"]) + 1, **s})
        run["status"] = status or "running"
