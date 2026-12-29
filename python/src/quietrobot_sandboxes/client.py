"""Quiet Robot Sandboxes: Python client.

    from quietrobot_sandboxes import Sandboxes

    qr = Sandboxes()  # reads QR_API_KEY
    sbx = qr.create(egress={"mode": "allowlist", "allow": ["pypi.org"]})
    run = sbx.exec("python3 -c 'print(42)'")
    print(run["stdout"])
    sbx.destroy()

Uses only the standard library.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import http.client
import inspect
import re
import json
import os
import shlex
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable, Dict, List, Optional, Union

from . import _credentials, _threads, _tls
from ._pack import pack

# The hosted service. Change it with scripts/set-sdk-base-url.sh so both SDKs
# stay in step.
DEFAULT_BASE_URL = "https://api.quietrobot.ai"

# Where preview URLs live until an API answer says otherwise.
DEFAULT_PREVIEW_DOMAIN = "quietrobot.dev"

_KERNEL = "~/.qr/kernel5.py"
_NO_KERNEL = "QR_NO_KERNEL"


def _context_name(name: Optional[str], before: str = "") -> str:
    """The name, safe to put in a command; empty when there is none."""
    if name is None:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
        raise SandboxesError(400, "invalid_request", "A context's name is 1 to 64 letters, digits, dashes or underscores")
    return before + name


# A kept-alive connection idle for longer than this is replaced rather than
# reused, so a request is not sent on a socket the server may already have
# closed.
_IDLE_SECONDS = 15.0
# How long create_many and destroy_many wait for their answer, in seconds: a
# batch starts sandboxes for up to 180 s and the server answers within 300.
_BATCH_TIMEOUT = 330.0

# Errors that mean a reused connection was already closed by the other end.
_STALE = (http.client.RemoteDisconnected, http.client.CannotSendRequest, BrokenPipeError, ConnectionResetError)

Json = Dict[str, Any]



HOME = "/home/sandbox"


def _home_path(p: Optional[str]) -> Optional[str]:
    """A cwd as the API needs it: absolute, with relative paths and ~ taken from the home folder."""
    if not p:
        return p
    if p == "~":
        return HOME
    if p.startswith("~/"):
        return HOME + "/" + p[2:]
    return p if p.startswith("/") else HOME + "/" + p


#: A file larger than this is written in parts this size. The proxy in front of the API holds a
#: request body of 10 MB or more for about three seconds before passing it on.
_FILE_PART_BYTES = 8 * 1024 * 1024


def _newest_build_ready(template: Json) -> bool:
    """Whether a template's newest build is done; raises when it failed. The template's own status
    stays "ready" on its older image while a rebuild runs."""
    build = (template.get("builds") or [template])[0]
    if build.get("status") in ("failed", "cancelled"):
        raise SandboxesError(422, "build_failed", build.get("error") or f"Template {template.get('name')} failed to build")
    return build.get("status") == "ready" and template.get("status") == "ready"


def _log_added(before: str, now: str) -> str:
    """What a build log gained since it was last read. The API keeps only a long log's end, so its start may be gone."""
    if now.startswith(before):
        return now[len(before) :]
    at = now.rfind(before[-500:])
    return now if at < 0 else now[at + len(before[-500:]) :]



class SandboxesError(Exception):
    """An error response from the API. `status` is the HTTP status and `code` the error code."""

    def __init__(self, status: int, code: str, message: str, retry_after: Optional[int] = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        #: Seconds to wait before retrying, set on 429 responses.
        self.retry_after = retry_after


class CommandDeniedError(SandboxesError):
    """Raised by Sandbox.exec() when a person denies the command."""

    def __init__(self, execution: Json):
        approval = execution.get("approval") or {}
        who = approval.get("decidedBy") or "an approver"
        note = approval.get("note")
        super().__init__(403, "denied", f"Command denied by {who}" + (f": {note}" if note else ""))
        self.execution = execution


def _sent(**params: Any) -> str:
    """The query string of a call, without what was left out."""
    sent = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    return f"?{sent}" if sent else ""


def _iso(t: Any) -> Any:
    """A datetime as an ISO time (naive ones taken as UTC); anything else as is."""
    import datetime as _dt

    if isinstance(t, _dt.datetime):
        if t.tzinfo is None:
            t = t.replace(tzinfo=_dt.timezone.utc)
        return t.isoformat()
    return t


def _q(path: str) -> str:
    return urllib.parse.quote(path, safe="")


#: A run is over in these states.
RUN_FINISHED = ("done", "failed", "stopped", "cancelled")
# Nothing more happens until someone continues it.
_RUN_AT_REST = (*RUN_FINISHED, "paused")


def _graph_body(
    graph: Optional[Json], template: Optional[str] = None, recipe: Optional[str] = None, flow: Optional[str] = None, **rest: Any
) -> Json:
    if sum(v is not None for v in (graph, template, recipe, flow)) != 1:
        raise ValueError("Give just one of a graph, a recipe id or a flow id")
    return {"graph": graph, "recipe": recipe, "flow": flow, "template": template, **rest}


class Wallet:
    """Wallets whose private keys never leave Quiet Robot. Inside a sandbox
    started with ``wallets=["NAME"]``, ``Wallet.in_sandbox()`` asks for one
    transaction to be signed at a time, with no key and no login. The wallet's
    rules sign it, hold it until a person approves it on the dashboard, or
    refuse it. Only transactions are signed, never raw messages or typed data.
    """

    def __init__(self, request: Callable[..., Any]) -> None:
        self._request = request

    @classmethod
    def in_sandbox(cls, url: Optional[str] = None, timeout: float = 60) -> "Wallet":
        """The wallets of this sandbox, through $QR_WALLET_URL (no key)."""
        base = (url if url is not None else os.environ.get("QR_WALLET_URL", "")).rstrip("/")
        if not base:
            raise RuntimeError('No QR_WALLET_URL: start this sandbox with wallets=["<NAME>"] to use a wallet from inside it')

        def request(method: str, path: str, body: Any = None) -> Any:
            _threads.check_cancelled()
            data = None if body is None else json.dumps(body).encode()
            req = urllib.request.Request(base + path, data=data, method=method)
            if data is not None:
                req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=timeout, context=_tls.context()) as r:
                    raw = r.read()
            except urllib.error.HTTPError as e:
                try:
                    err = json.loads(e.read()).get("error") or {}
                except (ValueError, AttributeError):
                    err = {}
                raise SandboxesError(e.code, err.get("code", "http_error"), err.get("message", f"HTTP {e.code}")) from None
            return json.loads(raw) if raw else None

        return cls(request)

    def list(self) -> List[Json]:
        """The wallets this sandbox was started with: name, address, chains."""
        return self._request("GET", "/wallets")["wallets"]

    def sign(self, name: str, tx: Json) -> Json:
        """Asks the wallet to sign one transaction (chainId, nonce, gas, to, value, data and
        maxFeePerGas or gasPrice). Check ``status``: only "signed" has ``rawTransaction``."""
        return self._request("POST", f"/{_q(name)}/sign", tx)

    def request(self, request_id: str) -> Json:
        """What became of a held request: held, denied, expired, or signed once a person approved it."""
        return self._request("GET", f"/requests/{_q(request_id)}")

    def sign_and_wait(self, name: str, tx: Json, timeout: float = 600, poll: float = 3) -> Json:
        """Signs, and when the transaction is held for a person, waits for the answer."""
        r = self.sign(name, tx)
        end = time.time() + timeout
        while r["status"] == "held" and time.time() < end:
            time.sleep(poll)
            r = self.request(r["requestId"])
        return r


class Channels:
    """Channels: messages between your sandboxes, and between them and your
    own code. Sending to a new name makes a channel. Every reader sees every
    message (read); take hands each message to one caller only, for work
    queues. Bodies are any JSON value, up to 64 KB.

    Outside a sandbox use ``Sandboxes().channels``. Inside a sandbox started
    with ``channels=[...]`` use ``Channels.in_sandbox()``: no API key, and only
    that sandbox can use it.
    """

    def __init__(self, request: Callable[..., Any], prefix: str = "/channels") -> None:
        self._request = request
        self._prefix = prefix

    @classmethod
    def in_sandbox(cls, url: Optional[str] = None, timeout: float = 60) -> "Channels":
        """Channels from inside a sandbox, through $QR_CHANNELS_URL (no key)."""
        base = (url if url is not None else os.environ.get("QR_CHANNELS_URL", "")).rstrip("/")
        if not base:
            raise RuntimeError('No QR_CHANNELS_URL: start this sandbox with channels=["<name>"] to use channels from inside it')

        def request(method: str, path: str, body: Any = None) -> Any:
            _threads.check_cancelled()
            data = None if body is None else json.dumps(body).encode()
            req = urllib.request.Request(base + path, data=data, method=method)
            if data is not None:
                req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=timeout, context=_tls.context()) as r:
                    raw = r.read()
            except urllib.error.HTTPError as e:
                try:
                    err = json.loads(e.read()).get("error") or {}
                except (ValueError, AttributeError):
                    err = {}
                raise SandboxesError(e.code, err.get("code", "http_error"), err.get("message", f"HTTP {e.code}")) from None
            return json.loads(raw) if raw else None

        return cls(request, prefix="")

    def _path(self, rest: str = "") -> str:
        return (self._prefix + rest) or "/"

    def list(self) -> List[Json]:
        """The channels you can use (inside a sandbox: the ones it was started with)."""
        return self._request("GET", self._path("" if self._prefix else "/"))["channels"]

    def get(self, name: str) -> Json:
        return self._request("GET", self._path(f"/{_q(name)}"))

    def send(self, name: str, body: Any) -> Json:
        """Sends any JSON value. Readers waiting on the channel get it at once."""
        return self._request("POST", self._path(f"/{_q(name)}/messages"), {"body": body})

    def read(self, name: str, after: Union[int, str] = 0, limit: Optional[int] = None, wait: Optional[int] = None) -> Json:
        """Messages after ``after`` (0 = the oldest kept, "latest" = only new ones), oldest
        first; wait (seconds, up to 25) waits for one. Pass the answer's "next" as after."""
        q = urllib.parse.urlencode({k: v for k, v in {"after": after, "limit": limit, "wait": wait}.items() if v is not None})
        return self._request("GET", self._path(f"/{_q(name)}/messages?{q}"))

    def listen(self, name: str, after: Union[int, str] = "latest"):
        """Yields every new message, in order, waiting as long as it takes."""
        while True:
            r = self.read(name, after=after, wait=25)
            for m in r["messages"]:
                yield m
            after = r["next"]

    def take(self, name: str, lease_sec: Optional[int] = None, wait: Optional[int] = None) -> Optional[Json]:
        """Takes the oldest message nobody has (one taker per message), or None when none
        came within wait seconds. With lease_sec it is offered again unless acked in time."""
        body = {k: v for k, v in {"leaseSec": lease_sec, "wait": wait}.items() if v is not None}
        return self._request("POST", self._path(f"/{_q(name)}/take"), body)["message"]

    def ack(self, name: str, seq: int) -> Json:
        """Marks a message you took with a lease as done."""
        return self._request("POST", self._path(f"/{_q(name)}/messages/{int(seq)}/ack"))

    def delete(self, name: str) -> Json:
        """Deletes a channel and its messages (API key only)."""
        if not self._prefix:
            raise SandboxesError(403, "forbidden", "Channels can only be deleted with an API key, not from inside a sandbox")
        return self._request("DELETE", self._path(f"/{_q(name)}"))


class Graphs:
    """Loops and graphs: what a graph will do and cost before it runs. A graph
    is a dict: {"name", "template", "start", "nodes": [{"id", "kind", ...}],
    "edges": [{"from", "to", "when": "pass"|"fail"|"always"|"choice:<label>"}],
    "rewindTo", "secrets", "policy", "files"}. An edge with no "when" is taken
    only when the step passes. "template" is the sandbox template the run starts
    from. "files" are the flow's input files, {path: text} (20 files and 256 KB
    at most), written into the run's sandbox before the first step.

    A finished run (runs.get) has "results": {"output", "files": [{"path",
    "bytes", "modified", "text", "cut", "url"}], "moreFiles", "note", "link"}:
    the files its steps wrote, each with its first 24 KB of text, and
    "link": {"url", "entry", "zipUrl"}, a lasting result link to them all.
    "serve": {"command", "port"} on a graph is how runs.preview starts an app it builds.

    Step kinds: "run" (a shell command, "cmd"), "code" (a script, "code" and
    "lang"), "model" (asks a model with your own key: "prompt", "output",
    "choices"), "branch" (a yes or no check, "cmd" or "question"; "cmd" with
    "choices" is a Switch), "approval" (Ask a person: "ask", and "reply": "approve", "edit"
    with a "draft" they change, or "answer", optionally with "choices"), "wait"
    ("seconds" up to 7 days, or "until"), "fanout" ("count" sandboxes, or
    "items": a file listing one item each), "fork" ("lanes": 2 to 10 names),
    "judge" ("metric", "best"), "merge" (waits for every branch into it),
    "http" ("url", "method", "headers", "body", "key"), "notify" ("message",
    "title", "to"), "flow" (runs another saved flow as one step: "flow",
    "version", "input", "maxUsd") and "end" ("result", "status": "done" or
    "failed").
    An "agent" step may have "subagents" (up to 4 helpers, each {"name",
    "description", "instructions", "tools", "model", "maxTurns", "maxUsd",
    "skills"}, that it hands work to with its Task tool) and "skills" (names
    from the graph's "skills", each {"name", "description", "instructions",
    "files"}, that it loads with its Skill tool).
    Commands may use {{steps.<id>.output}} and the like, read as environment
    variables such as $QR_STEP_<ID>_OUTPUT. A finished run has "result", its
    Output step's. "values" on a graph ({name: starting text}) are flow values:
    a step's "set" ({name: text}) sets them when it passes, any step reads them
    as {{values.<name>}} ($QR_VALUE_<NAME> in a command), and a run has
    "values", as its steps left them."""

    def __init__(self, client: "Sandboxes"):
        self._c = client

    def templates(self) -> List[Json]:
        """The recipes under their old name. Use qr.recipes.list()."""
        return self._c.request("GET", "/graph-templates")["templates"]

    def simulate(
        self,
        graph: Optional[Json] = None,
        *,
        recipe: Optional[str] = None,
        flow: Optional[str] = None,
        template: Optional[str] = None,
        guards: Optional[Json] = None,
        size: Optional[Json] = None,
    ) -> Json:
        """Plays a graph, a recipe (by id) or a saved flow (by id) 2,000 times
        (seeded) without starting anything. Returns {"graph" (its name), "recipe",
        "guards", "size", "forecast"}; the forecast says what it will cost (costUsd
        p50/p90/max, worstCaseUsd), how long it takes, how many loops it makes and
        which guard stops it. guards is {"maxLoops", "timeSec", "budgetUsd"}; size is
        {"cpuClass", "cpus", "memoryMb"}. template is the old name for recipe."""
        return self._c.request("POST", "/graphs/simulate", _graph_body(graph, template, recipe, flow, guards=guards, size=size))


class Recipes:
    """Recipes: ready-made flows to start from, by category, each with its
    default guards."""

    def __init__(self, client: "Sandboxes"):
        self._c = client

    def list(self, level: Optional[str] = None) -> List[Json]:
        """Each is {"id", "name", "shape", "description", "category", "level",
        "needsKey", "icon", "sandboxes", "paidPlan", "guards", "graph", "links"}.
        "links" is {"open", "simulate", "run"}: pages that open the recipe in a
        person's Playground builder (hand them to a person; they are not API
        calls). level="everyday" or "advanced" lists one level."""
        path = f"/recipes?level={_q(level)}" if level else "/recipes"
        return self._c.request("GET", path)["recipes"]

    def get(self, recipe_id: str) -> Json:
        return self._c.request("GET", f"/recipes/{_q(recipe_id)}")


class Agents:
    """Agents: your flows with an agent step, and the Library of ready-made
    agents to copy. An agent is a flow: open, run and change it with
    qr.flows."""

    def __init__(self, client: "Sandboxes"):
        self._c = client

    def list(self) -> List[Json]:
        """Your flows with an agent step, newest change first. Each is {"id",
        "name", "recipe", "purpose", "agents", "skills", "helpers", "apps",
        "approvals", "memory", "memoryWaiting", "lastRun", "runnable",
        "problem", "createdAt", "updatedAt"}. "memoryWaiting" counts the memory
        changes waiting for a person (0 when memory is off)."""
        return self._c.request("GET", "/agents")["agents"]

    def library(self) -> List[Json]:
        """The Library's ready-made agents, without their graphs: {"id",
        "name", "purpose", "category", "level", "recipe", "needsKey", "agents",
        "skills", "helpers", "apps", "approvals", "memory"}. "recipe" is the
        recipe it is, or None for the Library's own agents."""
        return self._c.request("GET", "/agents/library")["agents"]

    def library_agent(self, agent_id: str) -> Json:
        """One Library agent, with its "graph" and "guards"."""
        return self._c.request("GET", f"/agents/library/{_q(agent_id)}")

    def use(self, agent_id: str, *, name: Optional[str] = None) -> Json:
        """Copies a Library agent into your flows and returns the new flow:
        from its recipe when it is one (the flow keeps the recipe's id), else
        from its graph and guards. name: the flow's name (default the
        agent's)."""
        a = self.library_agent(agent_id)
        if a.get("recipe"):
            return self._c.request("POST", "/flows", {"recipe": a["recipe"], "name": name or a.get("name")})
        return self._c.request("POST", "/flows", {"name": name or a.get("name"), "graph": a.get("graph"), "guards": a.get("guards")})


class Tries:
    """Try it several ways: an agent tries one task in each of several copies of a project, and you keep the best.

    t = qr.tries.start("sbx_123", "Redesign the home page", ["Bold and dark", "Light and quiet"])
    t = qr.tries.wait(t["id"])           # each way has files, said, siteUrl and costUsd
    qr.tries.keep(t["id"], way=2)        # into the project; the copies are deleted
    """

    def __init__(self, client: "Sandboxes"):
        self._c = client

    def start(
        self,
        sandbox_id: str,
        task: str,
        ways: Sequence[Union[str, Json]],
        *,
        folder: Optional[str] = None,
        max_minutes: Optional[int] = None,
        idempotency_key: Optional[str] = None,
    ) -> Json:
        """Copies the project in a t3-code or coding-agent sandbox into a new sandbox for each way (2 to 5) and starts an agent in each.
        A way is a direction, or {"direction", "agent": "claude-code" | "codex", "model"}. folder is needed only when the
        sandbox has several projects. An agent is stopped after max_minutes (30). Answers once every agent has started."""
        body = {"task": task, "ways": list(ways), "folder": folder, "maxMinutes": max_minutes}
        return self._c.request("POST", f"/sandboxes/{_q(sandbox_id)}/tries", body, timeout=300, idempotency_key=idempotency_key)["try"]

    def list(self, sandbox_id: str) -> List[Json]:
        """A sandbox's tries, the newest first."""
        return self._c.request("GET", f"/sandboxes/{_q(sandbox_id)}/tries")["tries"]

    def get(self, try_id: str, diff: bool = False) -> Json:
        """How each way is doing. diff=True adds the changes line by line."""
        return self._c.request("GET", f"/tries/{_q(try_id)}{'?diff=true' if diff else ''}", timeout=300)["try"]

    def wait(self, try_id: str, timeout: float = 4500, poll: float = 10) -> Json:
        """Waits until no agent is working. One that waits for a person's approval doesn't hold it up."""
        end = time.time() + timeout
        while True:
            t = self.get(try_id)
            if t["status"] != "starting" and not any(w["status"] == "working" for w in t["ways"]):
                return t
            if time.time() > end:
                raise SandboxesError(408, "try_timeout", f"Try {try_id} is still going")
            time.sleep(poll)

    def stop(self, try_id: str, way: Optional[int] = None) -> Json:
        """Stops one way's agent, or all of them. What they changed so far stays to compare."""
        return self._c.request("POST", f"/tries/{_q(try_id)}/stop", {"way": way}, timeout=300)["try"]

    def keep(self, try_id: str, way: int, beside: bool = False) -> Json:
        """Brings one way's changes into the project, after a snapshot of it, and deletes the copies: {"folder", "snapshotId",
        "try"}. When the project has changed in the same places nothing is kept and it raises project_changed; beside=True
        puts the way in a folder of its own next to the project instead."""
        return self._c.request("POST", f"/tries/{_q(try_id)}/keep", {"way": way, "beside": beside or None}, timeout=300)

    def close(self, try_id: str, keep_sandboxes: bool = False) -> Json:
        """Ends it with nothing kept. The copies are deleted, or with keep_sandboxes=True left as sandboxes of their own."""
        return self._c.request("DELETE", f"/tries/{_q(try_id)}{'?keepSandboxes=true' if keep_sandboxes else ''}", timeout=300)["try"]


class Flows:
    """Flows: graphs saved from the playground's builder or sent here, with
    their guards, layout and versions. A flow is {"id", "name", "graph",
    "guards", "layout", "recipe", "runnable", "problem", "createdAt",
    "updatedAt"}. It may be a draft that doesn't run yet; "problem" says why."""

    def __init__(self, client: "Sandboxes"):
        self._c = client

    def list(self) -> List[Json]:
        """Your flows, newest change first, without their graphs ("steps" is how
        many steps each has)."""
        return self._c.request("GET", "/flows")["flows"]

    def get(self, flow_id: str) -> Json:
        return self._c.request("GET", f"/flows/{_q(flow_id)}")

    def create(
        self,
        graph: Optional[Json] = None,
        *,
        recipe: Optional[str] = None,
        name: Optional[str] = None,
        guards: Optional[Json] = None,
        layout: Optional[Json] = None,
    ) -> Json:
        """Saves a new flow from a graph, from a recipe (recipe="fix-until-pass"),
        or blank when neither is given. Recorded as version 1."""
        if graph is not None and recipe is not None:
            raise ValueError("Give a graph or a recipe id, not both")
        return self._c.request("POST", "/flows", {"graph": graph, "recipe": recipe, "name": name, "guards": guards, "layout": layout})

    def update(
        self,
        flow_id: str,
        *,
        name: Optional[str] = None,
        graph: Optional[Json] = None,
        guards: Optional[Json] = None,
        layout: Optional[Json] = None,
    ) -> Json:
        """Saves the flow. Arguments left out keep their value. This doesn't record
        a version: save_version and a run of a changed flow do."""
        return self._c.request("PUT", f"/flows/{_q(flow_id)}", {"name": name, "graph": graph, "guards": guards, "layout": layout})

    def delete(self, flow_id: str) -> Json:
        """Deletes the flow and its versions. Its runs stay."""
        return self._c.request("DELETE", f"/flows/{_q(flow_id)}")

    def validate(
        self,
        document: Optional[Json] = None,
        *,
        flow: Optional[str] = None,
        recipe: Optional[str] = None,
        size: Optional[Json] = None,
    ) -> Json:
        """Checks a flow without saving or running it: a flow JSON document
        ({"graph", "guards", "layout", "name"}), a saved flow (flow="flw_...")
        or a recipe. The same checks as a save and a run, your plan's sandboxes
        at once, and the steps your Policies will likely hold. Returns
        {"valid", "problems", "sandboxes", "policy", ...}; a flow that wouldn't
        run is valid False with its problems, not an error. Each problem has
        "message", "code", and "step" and "path" when it points at one. Merge
        steps that wait on each other in a circle are a problem (none could
        ever start); "warnings" include a loop with no way to finish."""
        if sum(x is not None for x in (document, flow, recipe)) != 1:
            raise ValueError("Give a flow document, flow= or recipe=: just one")
        body: Json = dict(document) if document is not None else {"flow": flow, "recipe": recipe}
        if size is not None:
            body["size"] = size
        return self._c.request("POST", "/flows/validate", body)

    def test_rules(self, rules: list, call: Json, *, step: Optional[str] = None) -> Json:
        """Tries a flow's action rules on one tool call, without saving or running
        anything: rules is the list a flow keeps in policy.rules, call is
        {"tool": "create_refund", "app": "stripe", "args": {"amount": 750}}.
        Returns {"decision": "allow" | "ask" | "block" | "none", "rule", "why"}.
        Works on every plan; saving and running a flow with rules is for paid plans."""
        body: Json = {"rules": rules, "call": call}
        if step is not None:
            body["step"] = step
        return self._c.request("POST", "/flows/rules/test", body)

    def check_app(self, url: Optional[str] = None, *, key: Optional[str] = None, header: Optional[str] = None, kind: Optional[str] = None, account: Optional[str] = None) -> Json:
        """Opens an app connection (a remote MCP server) the way a run would, with a
        saved secret's name as its key, and lists the tools an agent would get.
        For Quiet Robot's own Gmail app pass kind="gmail", account (the Gmail address)
        and key (the saved app password's name); it signs in for real.
        Returns {"ok", "app", "tools", "notes", "problem"}. Nothing is saved."""
        return self._c.request("POST", "/flows/apps/check", {"app": {"url": url, "key": key, "header": header}})

    def draft(self, description: str, *, key: Optional[str] = None, save: bool = False) -> Json:
        """Drafts a flow from plain words, like "Every morning, summarize the news
        about our competitors and ask me before posting it". Claude drafts it
        with your own saved Claude key (ANTHROPIC_API_KEY first, or name one in
        key), and it is checked like any flow. Returns {"name", "summary" (one
        sentence per step), "graph", "guards", "key", "costUsd"}, and "flowId"
        with save=True."""
        body: Json = {"description": description}
        if key is not None:
            body["key"] = key
        if save:
            body["save"] = True
        return self._c.request("POST", "/flows/draft", body)

    def export(self, flow_id: str) -> Json:
        """The flow JSON ({"$schema", "name", "graph", "guards", "layout"}) without
        ids or timestamps. Pass it to import_flow() to make a copy, here or in
        another organization."""
        return self._c.request("GET", f"/flows/{_q(flow_id)}/export")

    # Flows as YAML: the same document as the flow JSON, for flows kept in YAML
    # files. The API reads YAML strictly (YAML 1.2, so `no` stays text; quote
    # text like 1.10 that would read as a number; no anchors or aliases) into
    # the same JSON, so every check and answer is the same.

    def export_yaml(self, flow_id: str) -> str:
        """The flow as YAML text. Its first line points YAML editors at the flow schema."""
        return self._c.request("GET", f"/flows/{_q(flow_id)}/export?format=yaml", raw=True).decode()

    def validate_yaml(self, text: str) -> Json:
        """Like validate() with a flow document, from YAML text."""
        return self._c.request("POST", "/flows/validate", text, content_type="application/yaml")

    def create_from_yaml(self, text: str) -> Json:
        """Like create(), from YAML text: a new flow."""
        return self._c.request("POST", "/flows", text, content_type="application/yaml")

    def update_from_yaml(self, flow_id: str, text: str) -> Json:
        """Like update(), from YAML text: keys left out keep their value."""
        return self._c.request("PUT", f"/flows/{_q(flow_id)}", text, content_type="application/yaml")

    def import_flow(self, document: Json, *, name: Optional[str] = None) -> Json:
        """Saves a flow JSON document (from export() or the playground's JSON
        editor) as a new flow. Returns the flow."""
        return self.create(document["graph"], name=name or document.get("name"), guards=document.get("guards"), layout=document.get("layout"))

    def schema(self) -> Json:
        """The flow JSON's schema (JSON Schema 2020-12), for editors."""
        return self._c.request("GET", "/flows/schema")

    def versions(self, flow_id: str) -> List[Json]:
        """The flow's versions, newest first: {"version", "createdAt", "createdBy",
        "note", "steps"}. The newest 50 are kept."""
        return self._c.request("GET", f"/flows/{_q(flow_id)}/versions")["versions"]

    def version(self, flow_id: str, version: int) -> Json:
        """One version in full: its graph, guards and layout."""
        return self._c.request("GET", f"/flows/{_q(flow_id)}/versions/{int(version)}")

    def save_version(self, flow_id: str, note: Optional[str] = None) -> int:
        """Saves the flow as it is now as a new version, with a note of up to 200
        characters. Returns its number."""
        return self._c.request("POST", f"/flows/{_q(flow_id)}/versions", {"note": note})["version"]

    def restore(self, flow_id: str, version: int) -> Json:
        """Puts a version back: the flow's graph, guards and layout become that
        version's (the name stays), recorded as a new version. Returns the flow."""
        return self._c.request("POST", f"/flows/{_q(flow_id)}/restore", {"version": int(version)})

    def run(
        self,
        flow_id: str,
        *,
        guards: Optional[Json] = None,
        size: Optional[Json] = None,
        metadata: Optional[Dict[str, str]] = None,
    ) -> Json:
        """Runs the flow, like qr.runs.create(flow=flow_id). Guards left out are the
        flow's. The run's "flowVersion" says which version it ran."""
        return self._c.request("POST", f"/flows/{_q(flow_id)}/runs", {"guards": guards, "size": size, "metadata": metadata})

    def ag_ui(self, flow_id: str) -> Json:
        """The flow as an AG-UI agent (https://docs.ag-ui.com): {"url", "headers"}
        for the AG-UI client in your server. The headers hold your API key, so
        never pass them to a web page."""
        return self._c._ag_ui(f"/flows/{_q(flow_id)}/ag-ui")

    def runs(self, flow_id: str, limit: Optional[int] = None) -> List[Json]:
        """The flow's runs, newest first (limit up to 100)."""
        return self._c.request("GET", f"/flows/{_q(flow_id)}/runs" + (f"?limit={int(limit)}" if limit else ""))["runs"]

    def simulate(self, flow_id: str, *, guards: Optional[Json] = None, size: Optional[Json] = None) -> Json:
        """What a run of the flow will do and cost, like qr.graphs.simulate(flow=flow_id)."""
        return self._c.request("POST", "/graphs/simulate", {"flow": flow_id, "guards": guards, "size": size})

    # -- triggers: what starts a flow on its own ---------------------------

    def triggers(self, flow_id: str) -> List[Json]:
        """The flow's triggers: {"id", "kind", "enabled", "schedule", "nextFireAt",
        "events", "repo", "url", "lastFiredAt", "lastRunId", "lastError", ...}."""
        return self._c.request("GET", f"/flows/{_q(flow_id)}/triggers")["triggers"]

    def add_trigger(
        self,
        flow_id: str,
        kind: str,
        *,
        schedule: Optional[Json] = None,
        events: Optional[List[str]] = None,
        repo: Optional[str] = None,
        enabled: Optional[bool] = None,
        form: Optional[Json] = None,
        email: Optional[Json] = None,
        slack: Optional[Json] = None,
        signing_secret: Optional[str] = None,
    ) -> Json:
        """Adds a trigger, up to 10 a flow. kind is "webhook", "schedule", "github", "form",
        "email" or "slack". form: {"title", "fields": [{"name", "label", "type", "required"}],
        "thanks"}; email: {"from": ["@acme.com"], "subject"}; slack: {"channel", "keyword"}
        with signing_secret (your Slack app's). Form, email and Slack take "perHour" (1-60).
        schedule: {"every": "minutes", "minutes": 15 or more}, {"every": "hour", "minute": 0},
        {"every": "day", "hour": 9, "minute": 0} or {"every": "week", "weekday": 1, "hour": 9,
        "minute": 0} (UTC; weekday 0 is Sunday). github: events from push, pull_request,
        release and repo "owner/name". Returns {"trigger", "secret"}: the secret (the webhook's
        X-QR-Token, or GitHub's webhook secret) is shown only here. Triggers need Pay as you
        go with a card; otherwise 402 card_required."""
        body = {"kind": kind, "schedule": schedule, "events": events, "repo": repo, "enabled": enabled,
                "form": form, "email": email, "slack": slack, "signingSecret": signing_secret}
        return self._c.request("POST", f"/flows/{_q(flow_id)}/triggers", body)

    def update_trigger(
        self,
        flow_id: str,
        trigger_id: str,
        *,
        enabled: Optional[bool] = None,
        schedule: Optional[Json] = None,
        events: Optional[List[str]] = None,
        repo: Optional[str] = None,
        form: Optional[Json] = None,
        email: Optional[Json] = None,
        slack: Optional[Json] = None,
        signing_secret: Optional[str] = None,
    ) -> Json:
        """Turns a trigger on or off, or changes its schedule, events, repository or its
        form, email or Slack settings."""
        body = {"enabled": enabled, "schedule": schedule, "events": events, "repo": repo,
                "form": form, "email": email, "slack": slack, "signingSecret": signing_secret}
        return self._c.request("PATCH", f"/flows/{_q(flow_id)}/triggers/{_q(trigger_id)}", body)

    def delete_trigger(self, flow_id: str, trigger_id: str) -> Json:
        return self._c.request("DELETE", f"/flows/{_q(flow_id)}/triggers/{_q(trigger_id)}")

    def memory(self, flow_id: str) -> Json:
        """The flow's memory: notes its agents keep between runs (on when graph.memory is
        true), whether their updates are approved on their own, and how many wait."""
        return self._c.request("GET", f"/flows/{_q(flow_id)}/memory")

    def update_memory(self, flow_id: str, content: Optional[str] = None, auto_approve: Optional[bool] = None) -> Json:
        """Writes the memory yourself (saved at once, kept in its history), or turns
        auto_approve on or off (on needs a signed-in person who may approve)."""
        return self._c.request("PUT", f"/flows/{_q(flow_id)}/memory", {"content": content, "autoApprove": auto_approve})

    def memory_changes(self, flow_id: str, status: Optional[str] = None) -> List[Json]:
        """Changes to the memory, newest first: agents' proposals and people's edits,
        each with its diff. status: pending, approved or rejected."""
        q = f"?status={_q(status)}" if status else ""
        return self._c.request("GET", f"/flows/{_q(flow_id)}/memory-changes{q}")["changes"]

    def decide_memory_change(self, flow_id: str, change_id: str, decision: str, force: Optional[bool] = None) -> Json:
        """Approves or rejects a waiting change ("approve" or "reject"). Only a person
        signed in to the dashboard may: an API key gets 403."""
        return self._c.request("POST", f"/flows/{_q(flow_id)}/memory-changes/{_q(change_id)}", {"decision": decision, "force": force})


class GitHubRunners:
    """GitHub Actions runner pools: each queued job in the repository or organization
    whose runs-on asks for quietrobot (or quietrobot-4cpu, quietrobot-performance-8cpu,
    quietrobot-ultra, ...) gets a fresh sandbox for that one job, destroyed when the job ends and billed
    by the second."""

    def __init__(self, client: "Sandboxes"):
        self._c = client

    def list(self) -> List[Json]:
        return self._c.request("GET", "/github-runners")["pools"]

    def get(self, pool_id: str, limit: Optional[int] = None) -> Json:
        """The pool and its latest jobs."""
        return self._c.request("GET", f"/github-runners/{_q(pool_id)}" + (f"?limit={int(limit)}" if limit else ""))

    def create(self, token: str, *, repository: Optional[str] = None, organization: Optional[str] = None, **options: Any) -> Json:
        """Adds a pool for repository ("owner/name") or organization. token is a GitHub token
        (fine-grained is best) with Administration or Self-hosted runners: Read and write.
        options: labels, template, cpuClass, cpus, region, egress, maxRunners, jobTimeoutSec,
        enabled, name. Paste webhookUrl and webhookSecret into GitHub's webhook form."""
        body = {"token": token, "repository": repository, "organization": organization, **options}
        return self._c.request("POST", "/github-runners", body)

    def update(self, pool_id: str, **options: Any) -> Json:
        """Changes the pool: token, labels, template, cpuClass, cpus, region, egress,
        maxRunners, jobTimeoutSec, standbyRunners (0 to 2 fresh runners kept waiting per size; needs a card), saveLogs (keep finished jobs' logs, to search), enabled, name; for an app pool, repositories ("all" or a
        list of owner/name). forkPullRequests="allow" needs a signed-in person (dashboard)."""
        return self._c.request("PATCH", f"/github-runners/{_q(pool_id)}", options)

    def delete(self, pool_id: str) -> Json:
        """Removes the pool; its running runners are stopped."""
        return self._c.request("DELETE", f"/github-runners/{_q(pool_id)}")

    def rotate_secret(self, pool_id: str) -> Json:
        """A new webhook secret: the old one stops working at once."""
        return self._c.request("POST", f"/github-runners/{_q(pool_id)}/rotate-secret")

    def jobs(self, *, limit: Optional[int] = None, pool: Optional[str] = None, repo: Optional[str] = None, status: Optional[str] = None,
             q: Optional[str] = None, failed: Optional[bool] = None, before: Optional[str] = None) -> List[Json]:
        """Jobs across every pool, newest first, each with waitSec, billedSec, costUsd and
        githubUsd (a GitHub-hosted runner with the same core count, rounded up to the minute).
        q finds words in the names of the job, its workflow and its repository, failed keeps only
        jobs that failed, before (the last job's id) goes further back."""
        only = {"limit": limit, "pool": pool, "repo": repo, "status": status, "q": q, "failed": None if failed is None else str(failed).lower(), "before": before}
        params = {k: v for k, v in only.items() if v is not None}
        return self._c.request("GET", "/github-runners/jobs" + (f"?{urllib.parse.urlencode(params)}" if params else ""))["jobs"]

    def job(self, job_id: str) -> Json:
        """One job in full (steps, timings, size, peak use, cost, why it failed): {"job": ..., "connection": ...}."""
        return self._c.request("GET", f"/github-runners/jobs/{_q(job_id)}")

    def job_log(self, job_id: str, *, sections: bool = False) -> Json:
        """GitHub's log of a job: the last 400,000 characters as `text`, or with sections=True split into the set-up, each step and the clean-up."""
        return self._c.request("GET", f"/github-runners/jobs/{_q(job_id)}/logs" + ("?sections=1" if sections else ""))

    def search_logs(
        self,
        q: str,
        *,
        repo: Optional[str] = None,
        workflow: Optional[str] = None,
        job: Optional[str] = None,
        failed: bool = False,
        from_time: Any = None,
        to_time: Any = None,
        before: Optional[str] = None,
        limit: Optional[int] = None,
        matches: Optional[int] = None,
    ) -> Json:
        """Finds words in the logs of finished jobs across every repository, newest first:
        {"jobs", "next", "from", "saving", "noPermission"}. The last 7 days unless from_time
        says otherwise. Pass "next" back as before for older jobs. Searches connections that
        save their logs: update(pool_id, saveLogs=True)."""
        params = {
            "q": q, "repo": repo, "workflow": workflow, "job": job, "failed": "true" if failed else None, "from": _iso(from_time),
            "to": _iso(to_time), "before": before, "limit": limit, "matches": matches,
        }
        return self._c.request("GET", "/github-runners/logs?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}))

    def rerun_job(self, job_id: str, *, debug: bool = False) -> Json:
        """Re-runs a finished job on GitHub, like its Re-run button. Needs the app's Actions: Read and write permission
        (otherwise a 409 github_permission says what to approve). debug turns on GitHub's debug logging."""
        return self._c.request("POST", f"/github-runners/jobs/{_q(job_id)}/rerun", {"debug": bool(debug)})

    def summary(self, days: Optional[int] = None) -> Json:
        """The last days (default 30): jobs, minutes, costUsd, githubUsd, savedUsd, savedPct, medianStartSec."""
        return self._c.request("GET", "/github-runners/summary" + (f"?days={int(days)}" if days else ""))

    def setup(self, size: Optional[str] = None) -> Json:
        """The guided setup: checklist and next step, sizes with prices, credit check for size (like "eco-2"), runsOn, workflowDiff, agentInstructions."""
        return self._c.request("GET", "/github-runners/setup" + (f"?size={size}" if size else ""))

    def app(self) -> Json:
        """The GitHub App: available, installUrl (open it in a browser), installations."""
        return self._c.request("GET", "/github-runners/app")

    def repos(self, pool_id: str) -> Json:
        """An app pool's repositories and which run jobs. Change with update(pool_id, repositories=[...] or "all")."""
        return self._c.request("GET", f"/github-runners/{_q(pool_id)}/repos")

    def cache(self, pool_id: str, *, repository: Optional[str] = None, limit: Optional[int] = None) -> Json:
        """What the connection's Actions cache holds (actions/cache, setup-node cache:, Buildx type=gha):
        enabled, limitBytes, orgLimitBytes, unusedDays, totalBytes, use (how often jobs found what they asked for), repositories and the
        newest entries."""
        q = {k: v for k, v in {"repository": repository, "limit": limit}.items() if v is not None}
        return self._c.request("GET", f"/github-runners/{_q(pool_id)}/cache" + (f"?{urllib.parse.urlencode(q)}" if q else ""))

    def purge_cache(self, pool_id: str, repository: str) -> Json:
        """Removes every cache of one repository (owner/name). The next job starts without one."""
        return self._c.request("DELETE", f"/github-runners/{_q(pool_id)}/cache?{urllib.parse.urlencode({'repository': repository})}")

    def recorded_hosts(self, pool_id: str, *, repository: Optional[str] = None) -> Json:
        """Audit, then block: the hosts each repository's jobs were seen to reach. Each rule's status is allowed,
        approved or needs_review (block refuses it on a restricted connection until it is kept)."""
        q = f"?{urllib.parse.urlencode({'repository': repository})}" if repository else ""
        return self._c.request("GET", f"/github-runners/{_q(pool_id)}/baselines{q}")

    def keep_recorded_hosts(self, pool_id: str, repository: str, hosts: List[str], *, approved: bool = True) -> Json:
        """Keeps (or, with approved=False, un-keeps) recorded hosts of one repository, so block allows them. A host must already be recorded."""
        return self._c.request("POST", f"/github-runners/{_q(pool_id)}/baselines", {"repository": repository, "rules": hosts, "approved": approved})


class Runs:
    """Runs play a graph on real sandboxes and stop themselves at a guard (loops,
    time, spend), checked on the server. An external run is one you play yourself
    (LangGraph and the like) and report with report_step."""

    def __init__(self, client: "Sandboxes"):
        self._c = client

    def create(
        self,
        graph: Optional[Json] = None,
        *,
        recipe: Optional[str] = None,
        flow: Optional[str] = None,
        template: Optional[str] = None,
        guards: Optional[Json] = None,
        size: Optional[Json] = None,
        mode: Optional[str] = None,
        metadata: Optional[Dict[str, str]] = None,
    ) -> Json:
        """Starts a run of a graph, of a recipe (recipe="fix-until-pass") or of a
        saved flow (flow="flw_..."; guards left out are the flow's).
        mode="external" makes a run whose steps you report yourself. template is
        the old name for recipe."""
        body = _graph_body(graph, template, recipe, flow, guards=guards, size=size, mode=mode, metadata=metadata)
        return self._c.request("POST", "/runs", body)

    def list(self, limit: Optional[int] = None) -> List[Json]:
        """Recent runs, newest first (limit up to 100)."""
        return self._c.request("GET", "/runs" + (f"?limit={int(limit)}" if limit else ""))["runs"]

    def get(self, run_id: str) -> Json:
        """The run with its steps."""
        return self._c.request("GET", f"/runs/{_q(run_id)}")

    def activity(self, run_id: str, kind=None, tone: Optional[str] = None, step: Optional[str] = None) -> Json:
        """Everything the run did, in time order: steps, agent turns, commands, files, checks and holds for a person.

        ``kind`` is a list of kinds (``"tool.call"``, ``"check"``, ...), ``tone`` one of ``ok``, ``fail``, ``wait``, ``info``.
        """
        params = {"kind": ",".join(kind) if kind else None, "tone": tone, "step": step}
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        return self._c.request("GET", f"/runs/{_q(run_id)}/activity" + (f"?{q}" if q else ""))

    def ag_ui(self, run_id: str) -> Json:
        """A run that already started, as an AG-UI stream: like flows.ag_ui, and
        following it changes nothing."""
        return self._c._ag_ui(f"/runs/{_q(run_id)}/ag-ui")

    def cancel(self, run_id: str) -> Json:
        """Stops a run; its sandboxes are deleted as usual."""
        return self._c.request("POST", f"/runs/{_q(run_id)}/cancel")

    def continue_(self, run_id: str, guards: Optional[Json] = None, note: Optional[str] = None) -> Json:
        """A paused run goes on where it was. guards raises the limit it is at (400 still_at_limit when it isn't
        raised enough; limits left out stay), note tells the agents at work something."""
        body: Json = {}
        if guards:
            body["guards"] = guards
        if note:
            body["note"] = note
        return self._c.request("POST", f"/runs/{_q(run_id)}/continue", body)

    def pin(self, run_id: str) -> Json:
        """Keeps a finished run's step outputs past your plan's run history."""
        return self._c.request("POST", f"/runs/{_q(run_id)}/pin")

    def unpin(self, run_id: str) -> Json:
        """Lets a pinned run's outputs be removed with your other old runs."""
        return self._c.request("DELETE", f"/runs/{_q(run_id)}/pin")

    def link(self, run_id: str) -> Json:
        """A new result link for the files a finished run kept: {"url", "entry"}. The old address stops working."""
        return self._c.request("POST", f"/runs/{_q(run_id)}/page")

    def unlink(self, run_id: str) -> Json:
        """Turns a run's result link off at once."""
        return self._c.request("DELETE", f"/runs/{_q(run_id)}/page")

    def preview(self, run_id: str, command: Optional[str] = None, port: Optional[int] = None) -> Json:
        """Starts what a finished run built from its last checkpoint and shares its port for an hour:
        {"sandboxId", "command", "port", "url", "expiresAt"}. Left out: the flow's graph serve, else a guess."""
        body: Json = {}
        if command:
            body["command"] = command
        if port:
            body["port"] = port
        return self._c.request("POST", f"/runs/{_q(run_id)}/preview", body)

    def rerun(self, run_id: str, step: str, version: Optional[str] = None, guards: Optional[Json] = None) -> Json:
        """Reruns a finished run from one of its steps, as a new run. The steps before it don't run again: the
        main sandbox starts from the checkpoint the last of them saved (kept 24 hours) and their results are
        carried over. step: a step's id from runs.get (steps[].id), or a step's id in the flow. version
        "latest" plays the saved flow as it is now. The answer is the new run, with "warnings" (what it
        won't have) and "checkpointOf"."""
        body: Json = {"step": step}
        if version:
            body["version"] = version
        if guards:
            body["guards"] = guards
        return self._c.request("POST", f"/runs/{_q(run_id)}/rerun", body)

    def wait(
        self,
        run_id: str,
        timeout_sec: float = 1800,
        on_step: Optional[Callable[[Json, Json], None]] = None,
        interval: float = 1.0,
    ) -> Json:
        """Polls the run every second until it is done, failed, stopped, cancelled or
        paused at a limit, and returns it. on_step(step, run) is called for each step when it first shows
        up and each time its status changes. Raises SandboxesError run_timeout after
        timeout_sec."""
        deadline = time.monotonic() + timeout_sec
        seen: Dict[str, str] = {}
        while True:
            run = self.get(run_id)
            for step in run.get("steps") or []:
                if seen.get(step["id"]) == step.get("status"):
                    continue
                seen[step["id"]] = step.get("status")
                if on_step:
                    on_step(step, run)
            if run.get("status") in _RUN_AT_REST:
                return run
            if time.monotonic() > deadline:
                raise SandboxesError(408, "run_timeout", f"Run {run_id} is still {run.get('status')}")
            time.sleep(interval)

    def report_step(
        self,
        run_id: str,
        node: str,
        status: str,
        *,
        label: Optional[str] = None,
        sandbox_id: Optional[str] = None,
        snapshot_id: Optional[str] = None,
        message: Optional[str] = None,
        started_at: Any = None,
        finished_at: Any = None,
    ) -> Json:
        """External runs: reports one step (status running, waiting, ok, fail, stopped
        or skipped). Returns {"step", "stop", "reason"}: when stop is true a guard was
        reached and the run is stopped, so stop the loop."""
        body = {
            "node": node,
            "status": status,
            "label": label,
            "sandboxId": sandbox_id,
            "snapshotId": snapshot_id,
            "message": message,
            "startedAt": _iso(started_at),
            "finishedAt": _iso(finished_at),
        }
        return self._c.request("POST", f"/runs/{_q(run_id)}/steps", body)

    def finish(self, run_id: str, status: str = "done", error: Optional[str] = None) -> Json:
        """External runs: ends the run as "done" or "failed" (with the error)."""
        return self._c.request("POST", f"/runs/{_q(run_id)}/finish", {"status": status, "error": error})


def _create_body(o: Dict[str, Any]) -> Json:
    """The JSON body of a create, from Sandboxes.create's keyword arguments."""
    return {
        "name": o.get("name"),
        "template": o.get("template"),
        "cpuClass": o.get("cpu_class"),
        "cpus": o.get("cpus"),
        "memoryMb": o.get("memory_mb"),
        "diskGb": o.get("disk_gb"),
        "timeoutSec": o.get("timeout_sec"),
        "region": o.get("region"),
        "reservationId": o.get("reservation_id"),
        "snapshotId": o.get("snapshot_id"),
        "pool": o.get("pool"),
        "egress": o.get("egress"),
        "env": o.get("env"),
        "metadata": o.get("metadata"),
        "run": {"cmd": o["run"]} if isinstance(o.get("run"), str) else o.get("run"),
        "secrets": o.get("secrets"),
        "secretBudgets": o.get("secret_budgets"),
        "identity": {"hosts": o["identity_hosts"]} if o.get("identity_hosts") else None,
        "channels": o.get("channels"),
        "wallets": o.get("wallets"),
        "privateNetwork": o.get("private_network"),
        "autoPauseSec": o.get("auto_pause_sec"),
        "keepMachineSec": o.get("keep_machine_sec"),
        "durable": o.get("durable"),
        "ephemeral": o.get("ephemeral"),
        "mode": o.get("mode"),
        "ifExists": o.get("if_exists"),
        "volumes": o.get("volumes"),
        "browserLogin": o.get("browser_login"),
        "browser": o.get("browser"),
    }


_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


def _is_loopback(host: str) -> bool:
    return host in _LOOPBACK_HOSTS or host.endswith(".localhost")


def _plain_http_allowed(u: urllib.parse.SplitResult) -> bool:
    if u.scheme != "http":
        return False
    if os.environ.get("QR_ALLOW_INSECURE_HTTP") == "1":
        return True
    return _is_loopback((u.hostname or "").lower())


def _check_base_url(root: str) -> None:
    """Refuses a plain-http API address unless it is this computer (or QR_ALLOW_INSECURE_HTTP=1),
    so the API key is never sent in clear over a network."""
    u = urllib.parse.urlsplit(root)
    if u.scheme == "https" or _plain_http_allowed(u):
        return
    raise ValueError(
        f"The API address {root!r} must start with https:// (http:// is allowed only for localhost). "
        "Set QR_ALLOW_INSECURE_HTTP=1 to send your key over plain http on a network you trust."
    )


class Sandboxes:
    """Client for the Sandboxes API.

    api_key defaults to $QR_API_KEY and base_url to $QR_BASE_URL (or the hosted service).
    """

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None, timeout: float = 120.0):
        root = (base_url or os.environ.get("QR_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        _check_base_url(root)
        self.root = root
        #: "argument", "env" or "login": where the key came from.
        self.key_source = "argument" if api_key else "env" if os.environ.get("QR_API_KEY") else "login"
        self.api_key = api_key or os.environ.get("QR_API_KEY", "") or _credentials.stored_key(root)
        if not self.api_key:
            raise ValueError(
                "No API key. Run `qr login`, set QR_API_KEY (or pass api_key). Create a key at https://quietrobot.ai/app/dashboard/keys"
            )
        self.base = root + "/api/v1"
        self.timeout = timeout
        u = urllib.parse.urlsplit(self.base)
        self._https = u.scheme == "https"
        self._host = u.hostname or ""
        self._port = u.port or (443 if self._https else 80)
        self._prefix = u.path
        self._local = threading.local()
        self.preview_domain = DEFAULT_PREVIEW_DOMAIN
        #: Loops and graphs: the simulator.
        self.graphs = Graphs(self)
        #: Recipes: ready-made flows to start from.
        self.recipes = Recipes(self)
        #: Saved flows, their versions and runs.
        self.flows = Flows(self)
        #: One project tried several ways: start, list, get, wait, stop, keep, close.
        self.tries = Tries(self)
        #: Agents: your flows with an agent step, and the Library to copy from.
        self.agents = Agents(self)
        #: Runs of a graph: create, list, get, cancel, wait, report_step, finish.
        self.runs = Runs(self)
        #: GitHub Actions runner pools.
        self.github_runners = GitHubRunners(self)
        #: Messages between your sandboxes and your code (inside a sandbox: Channels.in_sandbox()).
        self.channels = Channels(lambda method, path, body=None: self.request(method, path, body if body is not None else None))

    def _ag_ui(self, path: str) -> Json:
        return {"url": self.base + path, "headers": {"Authorization": f"Bearer {self.api_key}"}}

    # -- transport -------------------------------------------------------
    # One connection per thread, kept alive between calls, so only the first
    # call pays for the TCP and TLS handshakes.

    def _connect(self) -> http.client.HTTPConnection:
        proxy = None
        proxies = urllib.request.getproxies()
        if not urllib.request.proxy_bypass(self._host):
            proxy = proxies.get("https" if self._https else "http")
        if not proxy:
            if self._https:
                return http.client.HTTPSConnection(self._host, self._port, timeout=self.timeout, context=_tls.context())
            return http.client.HTTPConnection(self._host, self._port, timeout=self.timeout)
        p = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
        tunnel_headers = {}
        if p.username:
            cred = f"{urllib.parse.unquote(p.username)}:{urllib.parse.unquote(p.password or '')}"
            tunnel_headers["Proxy-Authorization"] = "Basic " + base64.b64encode(cred.encode()).decode()
        if self._https:
            c: http.client.HTTPConnection = http.client.HTTPSConnection(
                p.hostname, p.port or 8080, timeout=self.timeout, context=_tls.context()
            )
        else:
            c = http.client.HTTPConnection(p.hostname, p.port or 8080, timeout=self.timeout)
        c.set_tunnel(self._host, self._port, headers=tunnel_headers)
        return c

    def _conn(self) -> "tuple[http.client.HTTPConnection, bool]":
        """The thread's connection and whether it has been used before."""
        c = getattr(self._local, "conn", None)
        if c is not None and time.monotonic() - self._local.used > _IDLE_SECONDS:
            c.close()
            c = None
        if c is None:
            c = self._connect()
            self._local.conn = c
            return c, False
        return c, True

    def _drop(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
        self._local.conn = None

    def close(self) -> None:
        """Closes this thread's kept-alive connection. Calls after this open a new one."""
        self._drop()

    def _send(
        self, method: str, path: str, data: Optional[bytes], headers: Dict[str, str], timeout: Optional[float] = None
    ) -> "tuple[int, Any, bytes]":
        url = self._prefix + path
        # A request sent on a reused connection can fail because the server
        # closed it while idle. Then it is sent once more on a new connection,
        # except a POST whose request already went out: the server may have
        # received it, and POST (create, exec) must not run twice.
        for attempt in (0, 1):
            c, reused = self._conn()
            sent = False
            if timeout is not None:
                self._set_timeout(c, timeout)
            try:
                c.request(method, url, body=data, headers=headers)
                sent = True
                res = c.getresponse()
                payload = res.read()
            except _STALE:
                self._drop()
                if attempt == 0 and reused and (method != "POST" or not sent):
                    continue
                raise
            except (OSError, http.client.HTTPException):
                self._drop()
                raise
            finally:
                if timeout is not None:
                    self._set_timeout(c, self.timeout)
            if res.will_close:
                self._drop()
            else:
                self._local.used = time.monotonic()
            return res.status, res.headers, payload
        raise AssertionError("unreachable")

    @staticmethod
    def _set_timeout(c: http.client.HTTPConnection, timeout: float) -> None:
        """One call's own time limit on the thread's kept-alive connection."""
        c.timeout = timeout
        if c.sock is not None:
            c.sock.settimeout(timeout)

    def request(
        self, method: str, path: str, body: Any = None, raw: bool = False, keep_none: bool = False, timeout: Optional[float] = None, content_type: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> Any:
        """One API call. timeout (seconds) replaces the client's for this call only.
        content_type sends a str body as is, with that type (flows as YAML).
        idempotency_key is sent as the Idempotency-Key header."""
        from . import __version__

        _threads.check_cancelled()
        headers = {"Authorization": f"Bearer {self.api_key}", "User-Agent": f"quietrobot-sandboxes-python/{__version__}"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        data: Optional[bytes] = None
        if content_type is not None and isinstance(body, str):
            data = body.encode()
            headers["Content-Type"] = content_type
        elif isinstance(body, (bytes, bytearray)):
            data = bytes(body)
            headers["Content-Type"] = "application/octet-stream"
        elif isinstance(body, str) and raw:
            data = body.encode()
            headers["Content-Type"] = "application/octet-stream"
        elif body is not None:
            data = json.dumps(body if keep_none else {k: v for k, v in body.items() if v is not None}).encode()
            headers["Content-Type"] = "application/json"
        status, res_headers, payload = self._send(method, path, data, headers, timeout)
        if status == 401 and self.key_source == "login":
            # The hour-long key from `qr login` ran out early or was replaced by
            # another qr process: refresh once and send the request again.
            p = _credentials.get(self.root) or {}
            fresh = p.get("access_token") or ""
            if p.get("kind") == "oauth" and fresh == self.api_key:
                fresh = (_credentials.refresh(self.root, p) or {}).get("access_token") or ""
            if fresh and fresh != self.api_key:
                self.api_key = fresh
                headers["Authorization"] = f"Bearer {fresh}"
                status, res_headers, payload = self._send(method, path, data, headers, timeout)
        if status >= 400:
            try:
                err = json.loads(payload).get("error") or {}
            except (ValueError, AttributeError):
                err = {}
            retry = res_headers.get("Retry-After") if res_headers else None
            raise SandboxesError(
                status,
                err.get("code", "http_error"),
                err.get("message", f"HTTP {status}"),
                int(retry) if retry and retry.isdigit() else None,
            )
        if raw:
            return payload
        return json.loads(payload) if payload else None

    # -- sandboxes -------------------------------------------------------

    def create(
        self,
        *,
        name: Optional[str] = None,
        template: Optional[str] = None,
        cpu_class: Optional[str] = None,
        cpus: Optional[int] = None,
        memory_mb: Optional[int] = None,
        disk_gb: Optional[int] = None,
        timeout_sec: Optional[int] = None,
        region: Optional[str] = None,
        reservation_id: Optional[str] = None,
        snapshot_id: Optional[str] = None,
        pool: Optional[bool] = None,
        egress: Optional[Json] = None,
        env: Optional[Dict[str, str]] = None,
        metadata: Optional[Dict[str, str]] = None,
        run: Optional[Union[str, Json]] = None,
        secrets: Optional[List[str]] = None,
        secret_budgets: Optional[Dict[str, Json]] = None,
        identity_hosts: Optional[List[str]] = None,
        channels: Optional[List[str]] = None,
        wallets: Optional[List[str]] = None,
        private_network: Optional[Json] = None,
        auto_pause_sec: Optional[int] = None,
        keep_machine_sec: Optional[int] = None,
        durable: Optional[bool] = None,
        ephemeral: Optional[bool] = None,
        mode: Optional[str] = None,
        if_exists: Optional[str] = None,
        volumes: Optional[List[Json]] = None,
        browser_login: Optional[str] = None,
        browser: Optional[Json] = None,
        idempotency_key: Optional[str] = None,
    ) -> "Sandbox":
        """Starts a sandbox. idempotency_key is a key you make up (a UUID is good) so a retry after a
        timeout is safe: if the first call succeeded, the same key gets that answer back instead of a
        second sandbox. Kept 24 hours. It is sent as a header, not in the body. egress is {"mode": "deny"|"allowlist"|"open", "allow": [...], "deny": [...],
        "lock": bool, "maxMode": ..., "fixedAddress": bool}. Rules are domains, IP addresses or CIDR ranges with an optional
        port. Anything left out (mode, allow, deny, lock) comes from your organization's default network,
        set on the dashboard's Policies page (open internet for new organizations). The rules can later be widened with set_egress to anything your plan allows,
        unless lock is true (copies keep the lock) or maxMode sets a narrower ceiling.

        disk_gb is the root disk: 8 (the default), 16 or 32, up to what your plan allows. Pick 16 or 32
        for CI jobs, Docker images or big datasets. A bigger disk always boots a fresh VM, so it starts slower.

        region is where it runs: "na-east" (the default) is Quebec or Virginia, whichever has room;
        "us-virginia", "eu-frankfurt" or "us-sanjose" (on request: ask support@quietrobot.ai) is always
        there, also after a wake, a fork or a resize. The sandbox's own region says where it runs.

        snapshot_id starts it with the files of a snapshot, or, for a disk snapshot ("dsk_..."), with its whole
        disk. Then leave out template and region, which follow from it. Size, CPU class and disk are the source's
        unless you give others (a disk no smaller). Env, secrets and network rules aren't carried over: give them again.

        run is a first command (a string, or {"cmd", "cwd", "env", "timeoutMs"}) run in the same request; its result
        is in sandbox.info["run"].

        secrets names secrets (see set_secret) the sandbox may use without holding them. Each arrives as an env var
        with a stand-in value; send calls to $QR_GATEWAY_URL/<host>/<path> with the stand-in where the key goes.
        Needs egress mode allowlist or open. secret_budgets sets tighter per-run limits for them by name, e.g.
        {"OPENAI_KEY": {"requests": 200}}; they can only lower a secret's own budget.
        identity_hosts gives the sandbox QR_IDENTITY_TOKEN, which the gateway swaps for a signed five-minute token
        those hosts can check.
        channels names channels (or ["*"] for all) programs in the sandbox may send to and read from with
        Channels.in_sandbox(), at $QR_CHANNELS_URL, with no key. Needs egress mode allowlist or open.
        wallets names wallets (made on the dashboard's Wallets page) the sandbox may ask to sign transactions with
        Wallet.in_sandbox(), at $QR_WALLET_URL. The private key never enters the sandbox. Needs egress mode
        allowlist or open.
        private_network joins a private network, {"name": "shop", "host": "db", "ports": [5432]}: your other sandboxes
        in the network "shop" reach this one at db.internal on the ports it lists, and it reaches theirs. TCP only.
        Without ports it can call the others and none can call it; without a host it is reached at its id, with a dash
        for the underscore. Needs egress mode allowlist or open.
        auto_pause_sec pauses the sandbox after that many idle seconds; any command or file call wakes it again.
        keep_machine_sec (saved sandboxes) is how long a pause keeps the whole machine: memory, running programs and
        everything on its disk, so it wakes exactly where it was. 3600 (an hour) to 31536000 (a year), or 0 until
        you delete it. Left out: a day on a paid plan, an hour on Free, which can't have more. After that its home
        folder is kept.

        Sandboxes are saved by default: the files are kept through pauses, the time limit and a lost host. On a paid
        plan the sandbox is kept until you delete it; on Free it is deleted 7 days after its last use (take a snapshot
        to keep files longer). A saved sandbox's name works as its id. ephemeral=True makes a throwaway one, deleted
        when it stops; durable=True insists on saved (an error if it can't be). mode="persistent" or "ephemeral" says
        the same in words (an error if it disagrees with durable or ephemeral). if_exists ("error" or "return") says
        what happens when a saved sandbox already has that name. volumes attaches folders kept between sandboxes:
        [{"name": "cache", "path": "cache"}].

        browser_login names a saved login (see browser_logins): the Quiet Robot Agent Browser starts already signed in
        to its sites. Needs template "browser-agent" or "browser"; any number of sandboxes can use one login at once.

        browser sets how that browser presents itself: {"mode": "chrome"} runs it as a person's Chrome, with the time
        zone, languages and screen of the region its traffic leaves from, or the "timezone", "locale" and "screen" you
        give. Left out, "browser-agent" starts as Chrome and "browser" as the light build; {"mode": "light"} starts
        fastest. {"signed": True} signs its https requests with Quiet Robot's agent identity (Web Bot Auth), so sites
        that check can tell it's a known agent.
        """
        o = dict(locals())
        del o["self"]
        key = o.pop("idempotency_key", None)
        return Sandbox(self, self.request("POST", "/sandboxes", _create_body(o), idempotency_key=key))

    def get(self, sandbox_id: str) -> "Sandbox":
        """A sandbox by id, or by name for a saved one."""
        return Sandbox(self, self.request("GET", f"/sandboxes/{_q(sandbox_id)}"))

    connect = get

    def list(
        self,
        status: Union[str, Sequence[str], None] = None,
        *,
        metadata: Optional[Dict[str, str]] = None,
        limit: Optional[int] = None,
    ) -> List[Json]:
        """Your organization's sandboxes, newest first, stopped ones included. status: one, or
        several; metadata: only the ones with every pair; limit: 100 unless given, up to 500."""
        q: List[Tuple[str, Any]] = [("metadata", f"{k}={v}") for k, v in (metadata or {}).items()]
        if status:
            q.append(("status", status if isinstance(status, str) else ",".join(status)))
        if limit is not None:
            q.append(("limit", limit))
        return self.request("GET", "/sandboxes" + (f"?{urllib.parse.urlencode(q)}" if q else ""))["sandboxes"]

    def create_many(self, count: int, **options: Any) -> Json:
        """Starts count sandboxes (1 to 100) in one call, each made from options exactly
        as create() makes one (the same keyword arguments, except run). With count over
        1, a name is numbered: <name>-1, <name>-2, ...

        Returns {"sandboxes": [Sandbox, ...], "failed": [{"code", "message"}, ...]}:
        the ones started, in order, and one entry per sandbox that wasn't (codes such as
        limit_reached, capacity, name_taken, start_failed, or batch_timeout when the
        call ran out of time: start the rest in another call). When none started, raises
        the first failure as SandboxesError.

        The call counts as count creates against the per-minute create limit, all or
        none: when it doesn't fit it raises SandboxesError 429 rate_limited with
        retry_after, and nothing starts. It can take up to about three minutes, so it
        waits up to 330 seconds whatever the client's timeout.
        """
        if "run" in options:
            raise TypeError("create_many: run isn't taken; start the sandboxes, then run the command in each")
        unknown = sorted(set(options) - _CREATE_OPTIONS - {"idempotency_key"})
        if unknown:
            raise TypeError(f"create_many: unknown option {unknown[0]!r}")
        key = options.pop("idempotency_key", None)
        sandbox = {k: v for k, v in _create_body(options).items() if v is not None}
        r = self.request("POST", "/sandboxes/batch", {"count": count, "sandbox": sandbox}, timeout=max(self.timeout, _BATCH_TIMEOUT), idempotency_key=key)
        return {"sandboxes": [Sandbox(self, s) for s in r.get("sandboxes") or []], "failed": r.get("failed") or []}

    def destroy_many(self, ids: Optional[List[str]] = None, *, metadata: Optional[Dict[str, str]] = None, discard_volume_changes: bool = False) -> Json:
        """Destroys many sandboxes in one call, each as Sandbox.destroy() does. Give ids
        (1 to 200 sandbox ids or saved sandbox names), metadata (every key and value must
        match), or both (only the ids whose metadata matches). ids alone takes sandboxes
        in any status; metadata alone takes your sandboxes that aren't stopped yet, at
        most 200 a call, and "more" is True when others match: call again, or use
        destroy_matching(). One already stopped counts as destroyed. discard_volume_changes
        is as in Sandbox.destroy().

        Returns {"destroyed": [ids], "notFound": [refs], "failed": [{"id", "code",
        "message"}], "more": bool}. Neither, or an empty list or dict, raises ValueError
        before anything is sent: this never destroys everything.
        """
        if isinstance(ids, str):
            raise TypeError("destroy_many: ids is a list of ids; for one sandbox use get(id).destroy()")
        if ids is not None and not list(ids):
            raise ValueError("destroy_many: ids is empty. An empty list never means all")
        if metadata is not None and not metadata:
            raise ValueError("destroy_many: metadata is empty. An empty match never means all")
        if ids is None and metadata is None:
            raise ValueError("destroy_many: give ids, metadata or both")
        body: Json = {}
        if ids is not None:
            body["ids"] = list(ids)
        if metadata is not None:
            body["metadata"] = dict(metadata)
        if discard_volume_changes:
            body["discardVolumeChanges"] = True
        r = self.request("POST", "/sandboxes/destroy", body, timeout=max(self.timeout, _BATCH_TIMEOUT)) or {}
        return {
            "destroyed": r.get("destroyed") or [],
            "notFound": r.get("notFound") or [],
            "failed": r.get("failed") or [],
            "more": bool(r.get("more")),
        }

    def destroy_matching(self, metadata: Dict[str, str], *, discard_volume_changes: bool = False) -> Json:
        """Destroys every sandbox not yet stopped whose metadata has each key and value
        given, calling destroy_many(metadata=...) again while more match. Stops early,
        with "more" still True, when a call destroys none (each one it took failed).
        metadata must have at least one key."""
        out: Json = {"destroyed": [], "notFound": [], "failed": [], "more": False}
        failed: Dict[str, Json] = {}
        while True:
            r = self.destroy_many(metadata=metadata, discard_volume_changes=discard_volume_changes)
            out["destroyed"] += r["destroyed"]
            out["notFound"] += r["notFound"]
            for f in r["failed"]:
                failed[f["id"]] = f
            for i in r["destroyed"]:
                failed.pop(i, None)
            out["more"] = r["more"]
            if not r["more"] or not r["destroyed"]:
                break
        out["failed"] = list(failed.values())
        return out

    # -- other resources -------------------------------------------------

    def execution(self, execution_id: str) -> Json:
        return self.request("GET", f"/executions/{_q(execution_id)}")

    def snapshots(self) -> List[Json]:
        return self.request("GET", "/snapshots")["snapshots"]

    def delete_snapshot(self, snapshot_id: str) -> Json:
        return self.request("DELETE", f"/snapshots/{_q(snapshot_id)}")

    def start_snapshot(
        self,
        snapshot_id: str,
        count: Optional[int] = None,
        *,
        name: Optional[str] = None,
        timeout_sec: Optional[int] = None,
        idempotency_key: Optional[str] = None,
    ) -> Json:
        """Starts up to 100 running sandboxes from a memory snapshot (sbx.snapshot(name, memory=True)).
        Each carries on from the moment of the save, with its memory, running programs, env and files,
        its own id and no ports. A few start at a time, so a large count can take minutes;
        idempotency_key makes a retry safe. Copies are named <name>-1, <name>-2, ...
        Returns {"sandboxes": [Sandbox, ...], "errors", "totalMs"}."""
        r = self.request(
            "POST",
            f"/snapshots/{_q(snapshot_id)}/start",
            {"count": count, "name": name, "timeoutSec": timeout_sec},
            timeout=max(self.timeout, _BATCH_TIMEOUT),
            idempotency_key=idempotency_key,
        )
        r["sandboxes"] = [Sandbox(self, s) for s in r.get("sandboxes") or []]
        r.setdefault("errors", [])
        return r

    def wallets(self) -> List[Json]:
        """The organization's wallets: name, address, rules. The private key never comes back."""
        return self.request("GET", "/wallets")["wallets"]

    def wallet(self, name: str) -> Json:
        return self.request("GET", f"/wallets/{_q(name)}")

    def create_wallet(self, name: str, rules: Optional[Json] = None, private_key: Optional[str] = None) -> Json:
        """Makes a wallet whose key is generated on our servers and never shown. Only an owner or
        admin signed in to the dashboard can; an API key gets 403. It signs nothing until rules are set."""
        body: Json = {"name": name}
        if rules is not None:
            body["rules"] = rules
        if private_key is not None:
            body["privateKey"] = private_key
        return self.request("POST", "/wallets", body)

    def set_wallet_rules(self, name: str, rules: Json) -> Json:
        """Replaces the wallet's rules (a person signed in to the dashboard only)."""
        return self.request("PATCH", f"/wallets/{_q(name)}", {"rules": rules})

    def delete_wallet(self, name: str) -> Json:
        return self.request("DELETE", f"/wallets/{_q(name)}")

    def wallet_requests(self, status: Optional[str] = None, wallet: Optional[str] = None, limit: Optional[int] = None) -> List[Json]:
        """What sandboxes asked wallets to sign, newest first. status="held" for those waiting for a person."""
        q = urllib.parse.urlencode({k: v for k, v in {"status": status, "wallet": wallet, "limit": limit}.items() if v is not None})
        return self.request("GET", "/wallet-requests" + (f"?{q}" if q else ""))["requests"]

    def wallet_request(self, request_id: str) -> Json:
        return self.request("GET", f"/wallet-requests/{_q(request_id)}")

    def secrets(self) -> List[Json]:
        """Names, hosts and last use of the organization's secrets. Values never come back."""
        return self.request("GET", "/secrets")["secrets"]

    def set_secret(
        self,
        name: str,
        value: str,
        hosts: List[str],
        rules: Optional[List[Json]] = None,
        budget: Optional[Json] = None,
        spend: Optional[Json] = None,
    ) -> Json:
        """Adds a secret, or replaces the value and hosts of one with the same name.

        spend is for a card service's key (host api.privacy.com): spending rules in
        cents, {"provider": "privacy", "autoUnder": 5000, "blockOver": 20000,
        "newMerchants": "ask"}. See test_spend_rules.

        rules lists the only calls the key may make, e.g.
        [{"methods": ["POST"], "paths": ["/v1/chat/completions"]}]; `*` matches one
        path part and `**` any number. budget limits use per run (one sandbox, or
        one whole Playground run) and per month: {"perRun": {"requests": 200},
        "perMonth": {"requests": 5000}}. There are no dollar limits. Owners and
        admins are told at 80%; at 100% calls are refused. Left out, both are kept.
        """
        body: Json = {"name": name, "value": value, "hosts": hosts}
        if rules is not None:
            body["rules"] = rules
        if budget is not None:
            body["budget"] = budget
        if spend is not None:
            body["spend"] = spend
        return self.request("POST", "/secrets", body)

    _KEEP: Any = object()

    def update_secret(self, name: str, hosts: Any = _KEEP, rules: Any = _KEEP, budget: Any = _KEEP, spend: Any = _KEEP) -> Json:
        """Changes a secret's hosts, call rules, budget or spending rules without sending
        the value again. Pass None to clear rules, budget or spend; leave an argument out
        to keep it. An API key can only tighten them."""
        body = {k: v for k, v in (("hosts", hosts), ("rules", rules), ("budget", budget), ("spend", spend)) if v is not self._KEEP}
        return self.request("PATCH", f"/secrets/{_q(name)}", body, keep_none=True)

    def test_spend_rules(self, rules: Json, event: Optional[Json] = None, call: Optional[Json] = None) -> Json:
        """Tries spending rules on one thing without saving or sending anything. Give
        event ({"kind": "card.create", "amountCents": 2500, "cardType": "SINGLE_USE"}) or
        call ({"method": "POST", "path": "/v1/cards", "body": {...}}), a call to Privacy's
        API. Returns {"action": "allow" | "ask" | "block", "reason": ...}. Every plan."""
        body: Json = {"rules": rules}
        if event is not None:
            body["event"] = event
        if call is not None:
            body["call"] = call
        return self.request("POST", "/spend/test", body)

    def spend_holds(self, status: Optional[str] = None) -> List[Json]:
        """Card actions and charges waiting for a person (status: pending, approved,
        denied, used or expired). Only a person signed in to the dashboard can decide them."""
        return self.request("GET", "/spend-holds" + (f"?status={_q(status)}" if status else ""))["holds"]

    def roll_secret(self, name: str, value: str, hosts: Optional[List[str]] = None) -> Json:
        """Replaces a secret's value (rolls the key), keeping its allowed hosts,
        rules and budget unless hosts is given. Where the service can be checked
        (Anthropic, OpenAI), the new value is tested first and refused with
        SandboxesError code "key_rejected" if the service turns it down; the old
        value then stays. Running sandboxes use the new value on their next call."""
        body: Json = {"value": value}
        if hosts is not None:
            body["hosts"] = hosts
        return self.request("PATCH", f"/secrets/{_q(name)}", body)

    def test_secret(self, name: str, value: Optional[str] = None) -> Json:
        """Checks a key with its service. Without value, tests the saved one (a
        refusal marks it failing, a pass clears that). With value, tests that
        candidate without saving it or changing anything. Returns {"tested",
        "ok", "status", "service", "message"}; tested is False for hosts that
        can't be checked automatically."""
        return self.request("POST", f"/secrets/{_q(name)}/test", {"value": value} if value is not None else {})

    def delete_secret(self, name: str) -> Json:
        return self.request("DELETE", f"/secrets/{_q(name)}")

    def approvals(self) -> List[Json]:
        """Commands waiting for a person to approve or deny them, newest first.
        Only a person signed in to the dashboard can decide; see approval_url()."""
        return self.request("GET", "/approvals")["approvals"]

    def dashboard_url(self) -> str:
        """The dashboard that goes with this API address."""
        if os.environ.get("QR_DASHBOARD_URL"):
            return os.environ["QR_DASHBOARD_URL"].rstrip("/")
        u = urllib.parse.urlsplit(self.root)
        host = u.hostname or ""
        if host.startswith("api."):
            return f"https://www.{host[4:]}/app"
        return f"{self.root}/app" if host in ("localhost", "127.0.0.1") else f"{u.scheme}://{u.netloc}/app"

    def approval_url(self, execution_id: Optional[str] = None) -> str:
        return self.dashboard_url() + "/dashboard/approvals" + (f"#{execution_id}" if execution_id else "")

    def reservations(self) -> List[Json]:
        return self.request("GET", "/reservations")["reservations"]

    def usage(self, days: Optional[int] = None) -> Json:
        """This month's usage and limits, or the last `days` days."""
        return self.request("GET", "/usage" + (f"?days={int(days)}" if days else ""))

    def ai_key_usage(self, days: Optional[int] = None, key: Optional[str] = None) -> Json:
        """What your own AI keys (Claude, OpenAI) were used for: every call made or passed on
        with one, by key, where it was used, model and day, with tokens (cache reads and writes
        too) and the cost estimated at list price. `days`: 1 to 400 (default 30); `key`: one key."""
        q = urllib.parse.urlencode({k: v for k, v in {"days": days, "key": key}.items() if v is not None})
        return self.request("GET", "/usage/ai-keys" + (f"?{q}" if q else ""))

    def contact_support(self, message: str, subject: Optional[str] = None, topic: Optional[str] = None,
                        sandbox_id: Optional[str] = None, run_id: Optional[str] = None) -> Json:
        """Asks a person at Quiet Robot for help with the account, billing or something that isn't
        working. Opens a support request; the answer comes by email to the key's owner and shows in
        support_requests(). Don't put secrets in the message."""
        body = {"message": message, "subject": subject, "topic": topic, "sandboxId": sandbox_id, "runId": run_id}
        return self.request("POST", "/support", {k: v for k, v in body.items() if v is not None})

    def support_requests(self) -> List[Json]:
        """The organization's support requests, newest activity first."""
        return self.request("GET", "/support")["data"]

    def support_request(self, id: str) -> Json:
        """One support request and its conversation (`messages`), our answers included."""
        return self.request("GET", "/support/" + urllib.parse.quote(id, safe=""))

    def reply_to_support(self, id: str, message: str) -> Json:
        """Adds to a support request. A closed request opens again."""
        return self.request("POST", "/support/" + urllib.parse.quote(id, safe="") + "/messages", {"message": message})

    def storage(self) -> Json:
        """Everything the organization stores, item by item, with its monthly cost and this month's storage bill."""
        return self.request("GET", "/storage")

    def fixed_address(self) -> Json:
        """Your fixed outbound address: {"fixedAddress": {"ip", "createdAt"} or None, "usedByDefault"}.
        The one IPv4 address your sandboxes can leave from, for a database or an API that lets in only
        addresses it knows. Turn it on for a sandbox with egress={"fixedAddress": True} at its start,
        or set_egress(fixed_address=True)."""
        return self.request("GET", "/fixed-address")

    def private_networks(self) -> List[Json]:
        """Your private networks, each with the sandboxes in it: [{"name", "sandboxes": [{"id", "name",
        "status", "host", "address", "ports"}]}]."""
        return self.request("GET", "/private-networks")["networks"]

    def policy(self) -> Json:
        """Your organization's rules, read-only: {"defaults", "approvalRules",
        "checkpointRisky", ...}. Owners and admins change them on the dashboard's
        Policies page, so an API key can't loosen them."""
        return self.request("GET", "/policy")

    def outbound_check(self) -> Json:
        """Your outbound check's address: {"url"}, null when there is none."""
        return self.request("GET", "/outbound-check")

    def audit(
        self, before: Optional[int] = None, limit: Optional[int] = None, action: Optional[str] = None, from_time: Any = None, to_time: Any = None
    ) -> List[Json]:
        """The audit log, newest first: up to 1000 events at a time, 100 when left
        out, from from_time on and before to_time. Every one at once: export_audit()."""
        return self.request("GET", "/audit" + _sent(before=before, limit=limit, action=action, **{"from": _iso(from_time), "to": _iso(to_time)}))["events"]

    def export_audit(self, *, sandbox_id: Optional[str] = None, action: Optional[str] = None, from_time: Any = None, to_time: Any = None) -> List[Json]:
        """Every event of the audit log that matches, newest first, however many
        there are. sandbox_id takes an id or a name."""
        return self.request("GET", "/audit/export" + _sent(sandboxId=sandbox_id, action=action, **{"from": _iso(from_time), "to": _iso(to_time)}))["events"]

    # -- templates -------------------------------------------------------

    def templates(self) -> Json:
        """Your templates ("templates") and ours that can start now ("official")."""
        return self.request("GET", "/templates")

    def template(self, id_or_name: str) -> Json:
        """One of your templates by id or name, with its recent builds."""
        return self.request("GET", f"/templates/{_q(id_or_name)}")

    def create_template(
        self,
        name: str,
        dockerfile: Optional[str] = None,
        description: Optional[str] = None,
        warm_pool: Optional[int] = None,
        wait: bool = True,
        timeout_sec: float = 1800,
        on_log: Optional[Callable[[str], None]] = None,
        files: Optional[Union[str, bytes, "os.PathLike[str]"]] = None,
        start: Optional[Json] = None,
        cpus: Optional[int] = None,
        memory_mb: Optional[int] = None,
        image: Optional[str] = None,
    ) -> Json:
        """Builds your own template from a Dockerfile that starts FROM one of ours
        (quietrobot/base, quietrobot/browser, ...) or any public Linux image (node:24),
        or a private image a saved login covers (add_registry). image alone, without a
        dockerfile, makes a template of that image as it is.
        files is the folder COPY and ADD take from (see send_template_files). start is what
        every new sandbox runs: {"cmd": "npm start", "cwd": "/app", "port": 3000}; a create
        waits until something listens on port, or readyCmd exits 0. cpus and memory_mb are the
        size of a sandbox that names none. Builds are billed at Eco rates. wait=True (the default)
        waits until the build is ready, or raises with the build's error. on_log gets the
        build's output as it comes while it waits."""
        body = {
            "name": name, "dockerfile": dockerfile, "image": image, "description": description, "warmPool": warm_pool,
            "files": self.send_template_files(files) if files else None, "start": start, "cpus": cpus, "memoryMb": memory_mb,
        }  # fmt: skip
        t = self.request("POST", "/templates", body)
        return self.wait_for_template(t["id"], timeout_sec, on_log) if wait else t

    def send_template_files(self, files: Union[str, bytes, "os.PathLike[str]"]) -> str:
        """Sends the folder a template's Dockerfile copies from, and returns its id for create_template
        and rebuild_template, which also take the folder itself. Its .dockerignore is followed; without
        one, .git and node_modules stay out. bytes are sent as they are: a gzipped tar, at most 100 MB."""
        if isinstance(files, str) and files.startswith("tfl_"):
            return files
        packed = bytes(files) if isinstance(files, (bytes, bytearray)) else pack(files)
        return self.request("POST", "/template-files", packed, timeout=max(self.timeout, 600))["id"]

    def rebuild_template(
        self,
        id_or_name: str,
        dockerfile: Optional[str] = None,
        files: Optional[Union[str, bytes, "os.PathLike[str]", bool]] = None,
        start: Optional[Union[Json, bool]] = None,
        image: Optional[str] = None,
    ) -> Json:
        """Builds a template again. What you leave out (dockerfile, files, start) is the last build's;
        False for files or start means none. image takes the place of a dockerfile. Returns the build."""
        body: Json = {} if dockerfile is None else {"dockerfile": dockerfile}
        if image is not None:
            body["image"] = image
        if files is not None:
            body["files"] = self.send_template_files(files) if not isinstance(files, bool) else None
        if start is not None:
            body["start"] = start or None
        r = self.request("POST", f"/templates/{_q(id_or_name)}/builds", body, keep_none=True)
        # The API answers {"build": ..., "warnings": [...]}.
        return r.get("build", r) if isinstance(r, dict) else r

    def update_template(self, id_or_name: str, **fields: Any) -> Json:
        """Changes description, warmPool, start, or cpus and memoryMb, without a build. None takes one away."""
        return self.request("PATCH", f"/templates/{_q(id_or_name)}", fields, keep_none=True)

    def delete_template(self, id_or_name: str) -> Json:
        return self.request("DELETE", f"/templates/{_q(id_or_name)}")

    def registries(self) -> List[Json]:
        """Saved logins to private registries: address, username and last use. Passwords never come back."""
        return self.request("GET", "/registries")["registries"]

    def add_registry(self, address: str, username: str, password: str) -> Json:
        """Saves a login to a private registry, once the registry has accepted it, so templates can start
        from its images. address is a registry (ghcr.io) or part of one (ghcr.io/acme); the longest match
        is used. For Amazon ECR, username is an access key id and password its secret key. An API key only
        adds logins: an owner or admin replaces and deletes them on the dashboard."""
        return self.request("POST", "/registries", {"address": address, "username": username, "password": password})

    def delete_registry(self, registry_id: str) -> Json:
        """Deletes a login. Owners and admins only: an API key can't."""
        return self.request("DELETE", f"/registries/{_q(registry_id)}")

    def template_build(self, build_id: str) -> Json:
        """A build and the end of its log."""
        return self.request("GET", f"/template-builds/{_q(build_id)}")

    def _follow_build_log(self, template: Json, seen: str, on_log: Optional[Callable[[str], None]]) -> str:
        """Gives on_log what the template's newest build printed since `seen`; returns the log as it is now."""
        builds = template.get("builds")
        if not on_log or not builds:
            return seen
        now = self.template_build(builds[0]["id"]).get("log") or seen
        more = _log_added(seen, now)
        if more:
            on_log(more)
        return now

    def wait_for_template(self, id_or_name: str, timeout_sec: float = 1800, on_log: Optional[Callable[[str], None]] = None) -> Json:
        """Waits for a template's newest build: returns the template when it is ready, raises SandboxesError
        build_failed when it failed or was cancelled, also when an older build's image still works.
        on_log gets the build's output as it comes."""
        deadline = time.monotonic() + timeout_sec
        delay = 2.0
        log = ""
        while True:
            t = self.template(id_or_name)
            log = self._follow_build_log(t, log, on_log)
            if _newest_build_ready(t):
                return t
            if time.monotonic() > deadline:
                raise SandboxesError(408, "build_timeout", f"Template {t.get('name')} is still building")
            time.sleep(delay)
            delay = min(delay * 1.5, 5.0)

    def execution_preview(self, execution_id: str) -> Json:
        """The newest preview of a command that waits for approval. Raises SandboxesError (404, "no_preview") when it has none."""
        return self.request("GET", f"/executions/{_q(execution_id)}/preview")["preview"]

    def preview_execution(self, execution_id: str, wait: float = 180) -> Json:
        """Tries a command that waits for approval on a copy of its sandbox and says what it changed there. The sandbox
        isn't touched and the command keeps waiting. Waits up to `wait` seconds for the result (0 returns at once), then
        answers with status "running". Read "verdict" ("changes", "no_changes" or "unclear", which never means safe),
        "headline" and "report". On Pro."""
        return self._preview_done(self.request("POST", f"/executions/{_q(execution_id)}/preview")["preview"], wait)

    def _preview_done(self, p: Json, wait: float) -> Json:
        until = time.monotonic() + wait
        while p["status"] == "running" and time.monotonic() < until:
            time.sleep(min(2.0, max(0.0, until - time.monotonic())))
            p = self.execution_preview(p["executionId"])
        return p

    def undo(self, execution_id: str) -> Json:
        """Undoes a command: puts the sandbox's files back as they were just before it ran.
        Works for commands that were held for approval or ran with sudo, which save the files
        first; others raise SandboxesError. The current files are saved as a snapshot first.
        Returns {"sandbox", "savedSnapshot"}."""
        return self.request("POST", f"/executions/{_q(execution_id)}/undo")

    # -- volumes ---------------------------------------------------------

    def volumes(self) -> List[Json]:
        """Folders kept between sandboxes. Attach one with create(volumes=[{"name": ..., "path": ...}])."""
        return self.request("GET", "/volumes")["volumes"]

    def create_volume(self, name: str, mode: Optional[str] = None, durability: Optional[str] = None) -> Json:
        """mode "shared" is a live folder many sandboxes mount at once (refused while not offered).
        durability (shared only): "peer" (default: a write survives the loss of a machine) or "local" (faster, but the last few seconds of writes can be lost if the machine fails)."""
        body: Json = {"name": name}
        if mode is not None:
            body["mode"] = mode
        if durability is not None:
            body["durability"] = durability
        return self.request("POST", "/volumes", body)

    def get_volume(self, volume_id: str) -> Json:
        return self.request("GET", f"/volumes/{_q(volume_id)}")

    def delete_volume(self, volume_id: str) -> Json:
        return self.request("DELETE", f"/volumes/{_q(volume_id)}")

    def browser_purchases(self, status: Optional[str] = None) -> List[Json]:
        """Purchases browser agents asked to make, across the organization, newest first. A person
        approves them on the Approvals page; sandbox.request_purchase makes one."""
        q = f"?status={_q(status)}" if status else ""
        return self.request("GET", f"/browser-purchases{q}")["data"]

    # -- saved logins (Quiet Robot Agent Browser) ---------------------------

    def browser_logins(self) -> List[Json]:
        """Saved logins: websites a person signed in to once. Start a sandbox signed in with
        create(template="browser-agent", browser_login=name). Cookies and storage are never returned."""
        return self.request("GET", "/browser-logins")["logins"]

    def create_browser_login(self, name: str, sites: List[str]) -> Json:
        """An empty saved login. Sign in next with start_browser_login_sign_in, then save_browser_login."""
        return self.request("POST", "/browser-logins", {"name": name, "sites": sites})

    def get_browser_login(self, login_id: str) -> Json:
        return self.request("GET", f"/browser-logins/{_q(login_id)}")

    def update_browser_login(self, login_id: str, sites: List[str]) -> Json:
        return self.request("PATCH", f"/browser-logins/{_q(login_id)}", {"sites": sites})

    def delete_browser_login(self, login_id: str) -> Json:
        return self.request("DELETE", f"/browser-logins/{_q(login_id)}")

    def start_browser_login_sign_in(self, login_id: str, url: Optional[str] = None) -> Json:
        """Starts a 30-minute browser sandbox open at the site (or url). Sign in from its live view,
        then call save_browser_login with its id."""
        return self.request("POST", f"/browser-logins/{_q(login_id)}/sign-in", {"url": url} if url else {})

    def save_browser_login(self, login_id: str, sandbox_id: str) -> Json:
        """Saves what a running sandbox's browser is signed in to, replacing the saved copy."""
        return self.request("POST", f"/browser-logins/{_q(login_id)}/save", {"sandboxId": sandbox_id})

    def set_browser_login_credentials(
        self,
        login_id: str,
        username: Optional[str] = None,
        password: Optional[str] = None,
        totp_secret: Optional[str] = None,
    ) -> Json:
        """Sets the login's vault: what Sandbox.fill_login types into the page. Write-only:
        no call returns the values. Arguments left as None keep what's stored; pass "" to clear one.
        totp_secret is the two-step setup key (base32, or an otpauth:// link)."""
        body: Json = {}
        for k, v in (("username", username), ("password", password), ("totpSecret", totp_secret)):
            if v is not None:
                body[k] = v or None
        return self.request("PUT", f"/browser-logins/{_q(login_id)}/credentials", body, keep_none=True)

    def clear_browser_login_credentials(self, login_id: str) -> Json:
        """Removes the vault's username, password and two-step key. The saved login is kept."""
        return self.request("DELETE", f"/browser-logins/{_q(login_id)}/credentials")

    # -- CAPTCHA solving with your own key ---------------------------------

    def captcha_solver(self) -> Json:
        """Your own CAPTCHA-solving account: which service, whether it is on and the per-sandbox
        limit. Off unless an owner or admin turns it on, signed in to the dashboard. The key is never returned."""
        return self.request("GET", "/captcha-solver")

    # -- your own domains ------------------------------------------------

    def domains(self, sandbox_id: Optional[str] = None) -> List[Json]:
        """Your own domains for shared ports, such as demo.example.com; with sandbox_id, that sandbox's."""
        return self.request("GET", "/domains" + (f"?sandboxId={_q(sandbox_id)}" if sandbox_id else ""))["domains"]

    def add_domain(self, hostname: str, sandbox_id: Optional[str] = None, port: Optional[int] = None) -> Json:
        """Opens a shared port on your own domain. Set the record in ["dns"]["cname"] where you manage the domain's
        DNS, then call verify_domain. Share the port first (sandbox.ports.expose), or point the domain later."""
        return self.request("POST", "/domains", {"hostname": hostname, "sandboxId": sandbox_id, "port": port})

    def get_domain(self, domain: str) -> Json:
        """One domain, by its name or id."""
        return self.request("GET", f"/domains/{_q(domain)}")

    def verify_domain(self, domain: str) -> Json:
        """Reads the domain's DNS now. While its status stays "pending", "problem" says what is missing."""
        return self.request("POST", f"/domains/{_q(domain)}/verify")

    def point_domain(self, domain: str, sandbox_id: Optional[str], port: Optional[int]) -> Json:
        """Moves a domain to another sandbox's port at once, with no DNS change. None for both: it opens nothing."""
        return self.request("PATCH", f"/domains/{_q(domain)}", {"sandboxId": sandbox_id, "port": port})

    def remove_domain(self, domain: str) -> Json:
        return self.request("DELETE", f"/domains/{_q(domain)}")

    # -- browser proxies -------------------------------------------------

    def browser_proxies(self) -> List[Json]:
        """Ways out for the Quiet Robot Agent Browser's traffic: create(browser={"proxy": name}).
        Addresses and passwords are never returned."""
        return self.request("GET", "/browser-proxies")["proxies"]

    def put_browser_proxy(self, name: str, url: str, country: Optional[str] = None) -> Json:
        """Adds a proxy, or replaces the one with that name. url: http://user:pass@host:port.
        country (like "de") sets the browser's time zone and language."""
        return self.request("POST", "/browser-proxies", {"name": name, "url": url, "country": country})

    def get_browser_proxy(self, proxy_id: str) -> Json:
        return self.request("GET", f"/browser-proxies/{_q(proxy_id)}")

    def delete_browser_proxy(self, proxy_id: str) -> Json:
        return self.request("DELETE", f"/browser-proxies/{_q(proxy_id)}")

    # -- webhooks --------------------------------------------------------

    def webhooks(self) -> Json:
        """{"webhooks": [...], "events": [every event name]}."""
        return self.request("GET", "/webhooks")

    def create_webhook(self, url: str, events: Optional[List[str]] = None, description: Optional[str] = None) -> Json:
        """Adds an endpoint. The answer carries its signing secret, shown this once.
        events defaults to sandbox.*, approval.*, volume.save_failed and run.*
        (flow runs started, finished, failed, stopped, cancelled or waiting for a person)."""
        return self.request("POST", "/webhooks", {"url": url, "events": events, "description": description})

    def update_webhook(self, webhook_id: str, **fields: Any) -> Json:
        """Changes url, events, description or enabled."""
        return self.request("PATCH", f"/webhooks/{_q(webhook_id)}", fields)

    def delete_webhook(self, webhook_id: str) -> Json:
        return self.request("DELETE", f"/webhooks/{_q(webhook_id)}")

    def test_webhook(self, webhook_id: str) -> Json:
        return self.request("POST", f"/webhooks/{_q(webhook_id)}/test")

    def rotate_webhook_secret(self, webhook_id: str) -> Json:
        return self.request("POST", f"/webhooks/{_q(webhook_id)}/rotate-secret")

    def webhook_deliveries(self, webhook_id: str) -> Json:
        return self.request("GET", f"/webhooks/{_q(webhook_id)}/deliveries")

    def redeliver_webhook(self, webhook_id: str, delivery_id: str) -> Json:
        return self.request("POST", f"/webhooks/{_q(webhook_id)}/deliveries/{_q(delivery_id)}/redeliver")

    # -- logs ------------------------------------------------------------

    def search_logs(
        self,
        q: Optional[str] = None,
        *,
        sandbox_id: Optional[str] = None,
        kind: Optional[str] = None,
        failed: bool = False,
        from_time: Any = None,
        to_time: Any = None,
        before: Optional[int] = None,
        limit: Optional[int] = None,
        output_chars: Optional[int] = None,
    ) -> Json:
        """What happened in your sandboxes, newest first: {"entries", "next", "from"}.
        q is words in a command, what it printed, or a host it connected to. kind
        is activity (the default), commands, network or all. The last 24 hours
        unless from_time says otherwise. Pass "next" back as before for older
        entries; it is None when there are none. Secrets we recognize are hidden."""
        params = {
            "q": q, "sandboxId": sandbox_id, "kind": kind, "failed": "true" if failed else None, "from": _iso(from_time),
            "to": _iso(to_time), "before": before, "limit": limit, "outputChars": output_chars,
        }
        sent = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        return self.request("GET", f"/logs{'?' + sent if sent else ''}")

    def search_all_logs(
        self,
        q: Optional[str] = None,
        *,
        source: Optional[str] = None,
        kind: Optional[str] = None,
        failed: bool = False,
        from_time: Any = None,
        to_time: Any = None,
        before: Optional[str] = None,
        limit: Optional[int] = None,
        output_chars: Optional[int] = None,
    ) -> Json:
        """Searches sandboxes, Playground runs and GitHub jobs at once, newest first:
        {"items", "next", "from", "leftOut", "jobLogs"}. source is all (the default),
        sandboxes, runs or jobs. Pass "next" back as before for older ones. leftOut
        names what took too long to search. The rest is as in search_logs()."""
        params = {
            "q": q, "source": source, "kind": kind, "failed": "true" if failed else None, "from": _iso(from_time),
            "to": _iso(to_time), "before": before, "limit": limit, "outputChars": output_chars,
        }
        sent = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        return self.request("GET", f"/logs/all{'?' + sent if sent else ''}")

    def trace(self, ref: str, *, before: Any = None) -> Json:
        """One sandbox (id or name) or one Playground run (run_...) laid out in
        time: {"spans", "events", ...}, its commands, their results and what went wrong. Pass "next" back as
        before for what came earlier."""
        sent = urllib.parse.urlencode({"before": _iso(before)}) if before else ""
        return self.request("GET", f"/traces/{_q(ref)}{'?' + sent if sent else ''}")

    # -- alerts ----------------------------------------------------------

    def alerts(self, *, state: Optional[str] = None, run: Optional[str] = None, limit: Optional[int] = None) -> Json:
        """Playground runs that need a look, newest first ({"alerts": [...]}): stuck,
        failing again and again, or costing far more than usual. state is open
        (the default), muted or cleared. An alert never stops a run."""
        sent = urllib.parse.urlencode({k: v for k, v in {"state": state, "run": run, "limit": limit}.items() if v is not None})
        return self.request("GET", f"/alerts{'?' + sent if sent else ''}")

    def mute_alert(self, alert_id: str, *, minutes: Optional[int] = None) -> Json:
        """Mutes an alert for some minutes, or for the rest of its run."""
        return self.request("POST", f"/alerts/{_q(alert_id)}/mute", {} if minutes is None else {"minutes": minutes})

    def unmute_alert(self, alert_id: str) -> Json:
        return self.request("DELETE", f"/alerts/{_q(alert_id)}/mute")

    def alert_settings(self) -> Json:
        """When a run raises an alert, who is emailed, and what goes to Slack."""
        return self.request("GET", "/alerts/settings")

    def update_alert_settings(self, changes: Json) -> Json:
        """Changes the fields given, such as {"stalledMinutes": 60}, and keeps the
        rest. None turns a rule off. "flows" is replaced whole. "slack" takes
        {"url": ...}, a Slack incoming webhook, which gets a test message first, and
        "events" (problem, paused, answer, finished); None stops it. The checks and
        Slack are on Pro and up."""
        return self.request("PATCH", "/alerts/settings", changes, keep_none=True)

    # -- OpenTelemetry ---------------------------------------------------

    def telemetry_export(self) -> Json:
        """Where sandbox activity is sent ({"export": {...} or None, "usage": {...}}).
        An owner or admin sets the address in the dashboard, under OpenTelemetry."""
        return self.request("GET", "/telemetry-export")

    def test_telemetry_export(self) -> Json:
        """Sends one test record of each signal that is on, and says what your tool answered to each."""
        return self.request("POST", "/telemetry-export/test")

    # -- approvals -------------------------------------------------------

    def _settle(
        self,
        e: Json,
        until_finished: bool,
        wait_for_approval: bool = True,
        approval_timeout: float = 30 * 60,
        on_pending: Optional[Callable[[Json], None]] = None,
    ) -> Json:
        """Waits while a command is held for approval (and, for a plain run, until it finishes)."""
        if e["status"] == "pending_approval":
            if not wait_for_approval:
                return e
            if on_pending:
                on_pending(e)
        until = time.monotonic() + approval_timeout
        delay = 1.0
        while e["status"] == "pending_approval" or (until_finished and e["status"] == "running"):
            if time.monotonic() > until:
                raise SandboxesError(408, "approval_timeout", f"No decision on {e['id']} in time")
            time.sleep(delay)
            delay = min(delay * 1.5, 5.0)
            e = self.execution(e["id"])
        if e["status"] == "denied":
            raise CommandDeniedError(e)
        return e


def verify_webhook(secret: str, headers: Any, body: Union[str, bytes], tolerance_sec: int = 300) -> Json:
    """Checks a webhook request's signature (Standard Webhooks: the webhook-id,
    webhook-timestamp and webhook-signature headers) and returns its parsed
    body. Raises SandboxesError if the signature is wrong or the timestamp is
    more than five minutes away. Pass the raw body, before any JSON parsing.
    """
    def h(name: str) -> Optional[str]:
        getter = getattr(headers, "get", None)
        v = getter(name) if getter else None
        if v is None and getter:
            v = getter(name.title())
        return v

    raw = body.encode() if isinstance(body, str) else body
    msg_id, ts, sigs = h("webhook-id"), h("webhook-timestamp"), h("webhook-signature")
    if not (msg_id and ts and sigs):
        raise SandboxesError(400, "bad_signature", "Missing webhook headers")
    try:
        if abs(time.time() - int(ts)) > tolerance_sec:
            raise SandboxesError(400, "bad_signature", "Webhook timestamp is too far from now")
    except ValueError:
        raise SandboxesError(400, "bad_signature", "Bad webhook timestamp") from None
    key = base64.b64decode(secret[len("whsec_"):] if secret.startswith("whsec_") else secret)
    mac = hmac.new(key, f"{msg_id}.{ts}.".encode() + raw, hashlib.sha256).digest()
    expected = base64.b64encode(mac).decode()
    for part in sigs.split(" "):
        version, _, sig = part.partition(",")
        if version == "v1" and hmac.compare_digest(sig, expected):
            return json.loads(raw)
    raise SandboxesError(400, "bad_signature", "Webhook signature does not match")


class Process:
    """A command started with spawn() or terminal(): running in the
    background, output read as it arrives. Iterate it for (stream, text)
    pairs, or call wait()."""

    def __init__(self, client: Sandboxes, execution: Json):
        self._client = client
        self.execution = execution
        self._out = 0
        self._err = 0
        #: Bytes lost because they weren't read before the sandbox's buffer filled.
        self.missed = 0
        self.done = False
        self.exit_code: Optional[int] = None

    @property
    def id(self) -> str:
        return self.execution["id"]

    def __repr__(self) -> str:
        return f"<Process {self.id} {'done' if self.done else 'running'}>"

    def read(self, wait_ms: int = 25000) -> Json:
        """The next output, waiting up to wait_ms (max 25 s) for some to arrive."""
        c = self._client.request(
            "GET", f"/executions/{_q(self.id)}/output?out={self._out}&err={self._err}&wait={int(wait_ms)}"
        )
        self._out, self._err = c["out"], c["err"]
        self.missed += c.get("missed") or 0
        if c.get("done"):
            self.done = True
            self.exit_code = c.get("exitCode")
        return c

    def __iter__(self):
        while not self.done:
            t = time.monotonic()
            c = self.read()
            if c.get("stdout"):
                yield "stdout", c["stdout"]
            if c.get("stderr"):
                yield "stderr", c["stderr"]
            # A paused sandbox answers at once with nothing new; don't spin.
            if not c.get("stdout") and not c.get("stderr") and not c.get("done") and time.monotonic() - t < 1:
                time.sleep(1)

    def wait(
        self,
        on_stdout: Optional[Callable[[str], None]] = None,
        on_stderr: Optional[Callable[[str], None]] = None,
    ) -> Json:
        """Waits for the end, passing output along as it arrives. The returned
        execution's stdout and stderr hold everything read."""
        out, err = [], []
        for stream, data in self:
            if stream == "stdout":
                out.append(data)
                if on_stdout:
                    on_stdout(data)
            else:
                err.append(data)
                if on_stderr:
                    on_stderr(data)
        e = self._client.execution(self.id)
        # The row is finished by whoever reads the end first; give it a moment.
        for _ in range(10):
            if e["status"] != "running":
                break
            time.sleep(0.3)
            e = self._client.execution(self.id)
        e = dict(e, stdout="".join(out), stderr="".join(err))
        if e.get("exitCode") is None:
            e["exitCode"] = self.exit_code
        self.execution = e
        return e

    def send_stdin(self, data: str, close: bool = False) -> None:
        """Sends input. close ends stdin (a terminal gets ^D)."""
        self._client.request("POST", f"/executions/{_q(self.id)}/stdin", {"data": data, "close": close})

    def close_stdin(self) -> None:
        self.send_stdin("", close=True)

    def kill(self, signal: str = "TERM") -> Json:
        """Stops it and what it started. signal: TERM, KILL, INT, HUP, QUIT, USR1 or USR2."""
        self.execution = self._client.request("POST", f"/executions/{_q(self.id)}/kill", {"signal": signal})
        return self.execution


class Terminal(Process):
    """An interactive shell on a pseudo-terminal."""

    def resize(self, cols: int, rows: int) -> None:
        self._client.request("POST", f"/executions/{_q(self.id)}/resize", {"cols": cols, "rows": rows})


class Files:
    """Files inside a sandbox."""

    def __init__(self, sbx: "Sandbox"):
        self._s = sbx

    def _p(self, suffix: str, path: Optional[str]) -> str:
        q = f"?path={_q(path)}" if path is not None else ""
        return f"/sandboxes/{_q(self._s.id)}/files{suffix}{q}"

    def read(self, path: str) -> bytes:
        return self._s._client.request("GET", self._p("", path), raw=True)

    def read_text(self, path: str, encoding: str = "utf-8") -> str:
        return self.read(path).decode(encoding)

    def write(self, path: str, data: Union[str, bytes]) -> Json:
        """Writes a file. One over 8 MiB is sent in parts of that size, one after the other, so no
        part waits at the proxy in front of the API; a sandbox whose image is from before parts
        gets it whole."""
        payload = data.encode() if isinstance(data, str) else data

        def whole() -> Json:
            return json.loads(self._s._client.request("PUT", self._p("", path), payload, raw=True))

        if len(payload) <= _FILE_PART_BYTES:
            return whole()
        at: Json = {"path": path}
        try:
            # Each part ends the file where it ends, so they go in order and the last one leaves the file whole.
            for start in range(0, len(payload), _FILE_PART_BYTES):
                part = payload[start : start + _FILE_PART_BYTES]
                at = json.loads(self._s._client.request("PUT", f"{self._p('', path)}&offset={start}", part, raw=True))
        except SandboxesError as e:
            if e.code == "offset_unsupported":
                return whole()
            raise
        return {"path": at.get("path", path), "bytes": len(payload)}

    def remove(self, path: str) -> Json:
        return self._s._client.request("DELETE", self._p("", path))

    def list(self, path: Optional[str] = None) -> Json:
        return self._s._client.request("GET", self._p("/list", path))

    def link(self, path: str, access: str = "read", expires_in: Any = None, expires_at: Any = None) -> Json:
        """A signed link that downloads one file with no API key: {"url", "path", "access", "expiresAt"}.
        access="write" makes one that uploads it: PUT the bytes to the url, or POST a form with a file field
        (a path ending in "/" keeps the form's file name). It works for an hour unless you give expires_in
        ("30m", "24h" or seconds) or expires_at, 7 days at most. Anyone who has the link can use it. Needs a card on file."""
        body = {"path": path, "access": access, "expiresIn": expires_in, "expiresAt": _iso(expires_at)}
        return self._s._client.request("POST", self._p("/links", None), {k: v for k, v in body.items() if v is not None})


class Ports:
    """Preview URLs for web servers in the sandbox. Each port gets a readable
    address, https://<name>.quietrobot.dev. Private ports open with their short
    share link (https://s.quietrobot.dev/...) or the token (header
    X-QR-Preview-Token); public ones are open to anyone. A port or a link can expire: expires_in is a
    duration ("30m", "1h", "24h", "7d", "2w") or seconds, expires_at an ISO time
    or datetime. Nothing expires unless you say so."""

    def __init__(self, sbx: "Sandbox"):
        self._s = sbx

    def _keep(self, r: Json) -> List[Json]:
        if r.get("domain"):
            self._s._client.preview_domain = r["domain"]
        return r["ports"]

    def list(self) -> List[Json]:
        return self._keep(self._s._client.request("GET", f"/sandboxes/{_q(self._s.id)}/ports"))

    def set(self, ports: List[Json], rotate: Optional[bool] = None) -> List[Json]:
        """Replaces the exposed ports: [{"port": 3000, "access": "private" | "public",
        "name": "meeting-meter", "expiresIn": "24h"} or "expiresAt": "<ISO time>" | None].
        A port already shared that gives neither keeps its expiry; "expiresAt": None
        lifts it. name picks the words of its address; left out, it keeps its address.
        rotate=True revokes every private link shared before."""
        out = []
        for p in ports:
            row: Json = {"port": p["port"], "access": p.get("access", "private")}
            if p.get("name") is not None:
                row["name"] = p["name"]
            for k in ("expiresIn", "expiresAt"):
                if k in p:
                    row[k] = _iso(p[k])
            out.append(row)
        body = {"ports": out, "rotate": rotate}
        return self._keep(self._s._client.request("PUT", f"/sandboxes/{_q(self._s.id)}/ports", body))

    def expose(self, port: int, access: str = "private", expires_in: Any = None, expires_at: Any = None, name: Optional[str] = None) -> Json:
        """Exposes one port (keeping the others and their expiry) and returns it with
        its url and shareUrl. name ("meeting-meter") picks the words of its address."""
        cur = [{"port": p["port"], "access": p["access"]} for p in self.list() if p["port"] != port]
        new: Json = {"port": port, "access": access}
        if name is not None:
            new["name"] = name
        if expires_in is not None:
            new["expiresIn"] = expires_in
        if expires_at is not None:
            new["expiresAt"] = expires_at
        return next(p for p in self.set(cur + [new]) if p["port"] == port)

    def link(self, port: int, expires_in: Any = None, expires_at: Any = None) -> Json:
        """A private short link to one port that stops working at its own time (never
        later than the port's): {code, url, shareUrl, token, expiresAt}. revoke_link or
        rotate revokes it."""
        body = {"expiresIn": expires_in, "expiresAt": _iso(expires_at)}
        return self._s._client.request("POST", f"/sandboxes/{_q(self._s.id)}/ports/{int(port)}/links", body)

    def links(self, port: int) -> List[Json]:
        """A private port's short links: its standing one (its shareUrl) and any made with link()."""
        return self._s._client.request("GET", f"/sandboxes/{_q(self._s.id)}/ports/{int(port)}/links")["links"]

    def revoke_link(self, port: int, code: str) -> Json:
        """Revokes one short link at once, also for browsers it already signed in."""
        return self._s._client.request("DELETE", f"/sandboxes/{_q(self._s.id)}/ports/{int(port)}/links/{_q(code)}")

    def close(self, port: int) -> List[Json]:
        """Stops exposing one port."""
        return self.set([{"port": p["port"], "access": p["access"]} for p in self.list() if p["port"] != port])


class Tokens:
    """Tokens that let a web page use this one sandbox, without your API key: hand one to
    @quietrobot/sandboxes/browser in the page. "terminal" is full use of the sandbox, so
    give each of your users a sandbox of their own."""

    def __init__(self, sbx: "Sandbox"):
        self._s = sbx

    def create(
        self,
        allow: List[str],
        origins: List[str],
        executions: Optional[List[str]] = None,
        name: Optional[str] = None,
        expires_in: Any = None,
        expires_at: Any = None,
    ) -> Json:
        """Makes one: {id, token, allow, origins, status, expiresAt, ...}. token is shown this once.
        allow: "terminal", "files:read", "files:write", or "output" with executions, the commands
        whose output it may read. origins: the sites whose pages may use it, such as
        "https://app.example.com". It lasts 15 minutes unless you say, 24 hours at most."""
        body: Json = {"allow": allow, "origins": origins}
        for k, v in (("executions", executions), ("name", name), ("expiresIn", expires_in), ("expiresAt", _iso(expires_at))):
            if v is not None:
                body[k] = v
        return self._s._client.request("POST", f"/sandboxes/{_q(self._s.id)}/tokens", body)

    def list(self) -> List[Json]:
        """This sandbox's tokens, never the tokens themselves. Ended ones stay a week."""
        return self._s._client.request("GET", f"/sandboxes/{_q(self._s.id)}/tokens")["tokens"]

    def extend(self, token_id: str, expires_in: Any = None, expires_at: Any = None) -> Json:
        """Moves a working token's end, 15 minutes from now unless you say. The page keeps the token it has."""
        body = {k: v for k, v in (("expiresIn", expires_in), ("expiresAt", _iso(expires_at))) if v is not None}
        return self._s._client.request("PATCH", f"/sandboxes/{_q(self._s.id)}/tokens/{_q(token_id)}", body)

    def revoke(self, token_id: str) -> Json:
        """Ends it at once and closes the terminals it opened."""
        return self._s._client.request("DELETE", f"/sandboxes/{_q(self._s.id)}/tokens/{_q(token_id)}")


class Ssh:
    """SSH into this sandbox: a terminal, scp, sftp, rsync, port forwarding and editors that connect
    over SSH. What runs is held to the same approval rules and limits as exec, and shows in the audit log."""

    def __init__(self, sbx: "Sandbox"):
        self._s = sbx

    def create(self, public_key: Optional[str] = None, name: Optional[str] = None, expires_in: Any = None, expires_at: Any = None) -> Json:
        """Lets someone in: {id, command, token, user, host, port, expiresAt, ...}. command is what to run.
        Without public_key the SSH user name is a token, shown this once. With one line of a .pub file,
        `ssh <sandbox id>@...` works for whoever holds its private key. It lasts an hour unless you say:
        24 hours at most, or 30 days with a public_key. Needs a card on file."""
        body = {k: v for k, v in (("publicKey", public_key), ("name", name), ("expiresIn", expires_in), ("expiresAt", _iso(expires_at))) if v is not None}
        return self._s._client.request("POST", f"/sandboxes/{_q(self._s.id)}/ssh", body)

    def list(self) -> List[Json]:
        """Who can connect, and who could: ended ones stay a week. Never the tokens."""
        return self._s._client.request("GET", f"/sandboxes/{_q(self._s.id)}/ssh")["access"]

    def revoke(self, access_id: str) -> Json:
        """Ends it at once: its connections are cut and what they started stops."""
        return self._s._client.request("DELETE", f"/sandboxes/{_q(self._s.id)}/ssh/{_q(access_id)}")


class Sandbox:
    """One sandbox. `info` holds its latest state from the API."""

    def __init__(self, client: Sandboxes, info: Json):
        self._client = client
        self.info = info
        self.files = Files(self)
        self.ports = Ports(self)
        self.tokens = Tokens(self)
        self.ssh = Ssh(self)

    @property
    def id(self) -> str:
        return self.info["id"]

    @property
    def status(self) -> str:
        return self.info["status"]

    def __repr__(self) -> str:
        return f"<Sandbox {self.id} {self.status}>"

    def _set(self, path: str, method: str = "POST", body: Any = None) -> Json:
        self.info = self._client.request(method, f"/sandboxes/{_q(self.id)}{path}", body)
        return self.info

    def refresh(self) -> Json:
        return self._set("", "GET")

    def exec(
        self,
        cmd: str,
        *,
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        timeout_ms: Optional[int] = None,
        stdin: Optional[str] = None,
        on_stdout: Optional[Callable[[str], None]] = None,
        on_stderr: Optional[Callable[[str], None]] = None,
        wait_for_approval: bool = True,
        approval_timeout: float = 30 * 60,
        on_pending: Optional[Callable[[Json], None]] = None,
        idempotency_key: Optional[str] = None,
        sudo: Optional[str] = None,
    ) -> Json:
        """Runs a shell command and returns the execution. When the sandbox's network rules stopped
        it, e["network"] says which sites were blocked and how to allow them. idempotency_key (a key you make up) makes a
        retry after a timeout get the first answer back instead of running the command twice; it is
        ignored when output streams.

        If a policy rule holds it for approval, waits until a person decides
        (unless wait_for_approval is False). Raises CommandDeniedError if denied.
        timeout_ms defaults to 60 s and may be up to 5 minutes; with on_stdout
        or on_stderr (or a longer timeout) output streams back as it runs, for
        up to an hour. stdin is sent to the command, then closed.

        sudo="auto": what the command starts may use sudo although the command itself doesn't say so, such as an
        install script that calls sudo. When an approval rule would hold `sudo <command>`, it runs without root
        instead of waiting.
        sudo="keep": the same, and what the command leaves running goes on using sudo after it ends, also in a session
        of its own, until that program ends or the sandbox stops. For a coding agent, a terminal server or a setup
        script.
        """
        approval = dict(wait_for_approval=wait_for_approval, approval_timeout=approval_timeout, on_pending=on_pending)
        if on_stdout or on_stderr or (timeout_ms or 0) > 300_000:
            p = self.spawn(cmd, cwd=cwd, env=env, timeout_ms=timeout_ms or 60_000, stdin=stdin, sudo=sudo, **approval)
            if p.execution["status"] != "running":
                return p.execution
            return p.wait(on_stdout, on_stderr)
        try:
            e = self._client.request(
                "POST",
                f"/sandboxes/{_q(self.id)}/exec",
                {"cmd": cmd, "cwd": _home_path(cwd), "env": env, "timeoutMs": timeout_ms, "stdin": stdin, "sudo": sudo},
                idempotency_key=idempotency_key,
            )
        except SandboxesError as err:
            # A retry with the same key: the server keeps no command output, only the execution's id, so read the result from it.
            m = re.search(r"/executions/([\w-]+)", err.message) if err.code == "idempotency_replay_not_stored" else None
            if not m:
                raise
            e = self._client.execution(m.group(1))
        # "running" means the API answered before a long command finished; always wait for it.
        return self._client._settle(e, True, **approval)

    def preview_command(
        self,
        cmd: str,
        *,
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        timeout_ms: Optional[int] = None,
        stdin: Optional[str] = None,
        wait: float = 180,
    ) -> Json:
        """Asks for a command without running it here: it is tried on a copy of the sandbox, the preview says what it
        changed there, and the command waits for a person whatever your rules say. Returns {"execution", "preview"};
        preview is None if it hasn't started yet. The copy has no network and none of the saved keys. timeout_ms is the
        command's own limit once approved; on the copy it gets at most 2 minutes. On Pro."""
        e = self._client.request(
            "POST",
            f"/sandboxes/{_q(self.id)}/exec",
            {"cmd": cmd, "cwd": _home_path(cwd), "env": env, "timeoutMs": timeout_ms, "stdin": stdin, "preview": True},
        )
        # It starts just after the answer, so the first reads may find none.
        for i in range(10):
            if i:
                time.sleep(0.5)
            try:
                return {"execution": e, "preview": self._client._preview_done(self._client.execution_preview(e["id"]), wait)}
            except SandboxesError as err:
                if err.code != "no_preview":
                    raise
        return {"execution": e, "preview": None}

    def spawn(
        self,
        cmd: str,
        *,
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        timeout_ms: Optional[int] = None,
        stdin: Optional[str] = None,
        interactive: bool = False,
        wait_for_approval: bool = True,
        approval_timeout: float = 30 * 60,
        on_pending: Optional[Callable[[Json], None]] = None,
        sudo: Optional[str] = None,
    ) -> Process:
        """Starts a command in the background and returns at once.

        Iterate the Process for output, or call wait(). With interactive=True,
        stdin stays open for send_stdin(); an API key's interactive command
        needs approval when the organization has any approval rule. timeout_ms
        0 or None: runs until it ends or the sandbox stops. sudo: see exec().
        """
        e = self._client.request(
            "POST",
            f"/sandboxes/{_q(self.id)}/exec",
            {"cmd": cmd, "cwd": _home_path(cwd), "env": env, "timeoutMs": timeout_ms, "stdin": stdin, "interactive": interactive or None, "sudo": sudo, "background": True},
        )
        e = self._client._settle(e, False, wait_for_approval, approval_timeout, on_pending)
        return Process(self._client, e)

    def terminal(
        self,
        *,
        cols: int = 100,
        rows: int = 30,
        cmd: Optional[str] = None,
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        wait_for_approval: bool = True,
        approval_timeout: float = 30 * 60,
        on_pending: Optional[Callable[[Json], None]] = None,
        sudo: Optional[str] = None,
    ) -> Terminal:
        """Opens an interactive shell (a login bash by default) on a pseudo-terminal. sudo: see exec()."""
        e = self._client.request(
            "POST", f"/sandboxes/{_q(self.id)}/terminal", {"cols": cols, "rows": rows, "cmd": cmd, "cwd": _home_path(cwd), "env": env, "sudo": sudo}
        )
        e = self._client._settle(e, False, wait_for_approval, approval_timeout, on_pending)
        return Terminal(self._client, e)

    def process(self, execution_id: str) -> Process:
        """A command started earlier with spawn() or terminal(), by its execution id."""
        return Process(self._client, self._client.execution(execution_id))

    def run_code(self, code: str, *, timeout_ms: int = 300_000, context: Optional[str] = None, **exec_kwargs: Any) -> Json:
        """Runs Python in a kernel that keeps its variables between calls, like
        a notebook. The code is part of the command, so policy rules and the
        audit log see every cell.

        Returns {"stdout", "stderr", "results": [{"text", "html"?, "png"?, "main"?}],
        "error": {"name", "value", "traceback"} | None, "execution"}. results
        holds what display() was given, the last expression's value ("main" is
        True), then any matplotlib figures as base64 PNG.

        A cell that runs past timeout_ms is stopped and its error is a
        TimeoutError; variables set before it are kept. When Python itself ends
        (out of memory, usually), the error is KernelDied and they are gone.

        context: run it in a kernel of its own, by a name you choose, so two notebooks in one sandbox don't share
        variables. The first cell makes it; create_code_context() also picks its folder.
        """
        approval = {k: v for k, v in exec_kwargs.items() if k in ("wait_for_approval", "approval_timeout", "on_pending")}
        tag = "QR_CELL"
        while tag in code:
            tag += "_"
        cell = f"[ -f {_KERNEL} ] || {{ echo {_NO_KERNEL}; exit 0; }}; python3 {_KERNEL} run{_context_name(context, ' ')} <<'{tag}'\n{code}\n{tag}"
        # One command per cell: the kernel file is copied in only when the
        # sandbox doesn't have it yet. A cell that raises exits 1, so the audit
        # log counts it as failed.
        e = self.exec(cell, timeout_ms=timeout_ms, **exec_kwargs)
        if e.get("status") == "completed" and (e.get("stdout") or "").strip() == _NO_KERNEL:
            self._copy_kernel(**approval)
            # Its own key: the same one would replay the first run's "no kernel" answer.
            second = dict(exec_kwargs)
            if second.get("idempotency_key"):
                second["idempotency_key"] = f"{second['idempotency_key'][:240]}:cell-2"
            e = self.exec(cell, timeout_ms=timeout_ms, **second)
        r = self._cell_answer(e, timeout_ms, keep_file=bool(exec_kwargs.get("idempotency_key")))
        r["execution"] = e
        return r

    def _cell_answer(self, e: Json, timeout_ms: int, keep_file: bool = False) -> Json:
        """What the kernel answered in a cell's command, or an error that says why it didn't."""
        out, err = e.get("stdout") or "", e.get("stderr") or ""
        try:
            r = json.loads(out.strip().split("\n")[-1])
            return self._long_answer(r["file"], keep_file) if "file" in r else r
        except (ValueError, TypeError):
            pass
        if e.get("timedOut"):
            name, why = "TimeoutError", (
                f"The cell ran past its {timeout_ms / 1000:g} s limit and was stopped. Variables set before it are kept, "
                "unless the code could not be interrupted. Give a longer timeout_ms, or run long work with spawn()."
            )
        else:
            name, why = "KernelError", (err or out or e["status"]).strip()
        return {"stdout": out, "stderr": err, "results": [], "error": {"name": name, "value": why, "traceback": err}}

    def _long_answer(self, path: str, keep_file: bool) -> Json:
        """An answer over 64 KB (a chart, a long print) is in a file, removed once read. A retry with the same
        idempotency key gets the same path, so that one is kept; the kernel removes it after ten minutes."""
        answer = json.loads(self.files.read(path))
        if not keep_file:
            with contextlib.suppress(Exception):
                self.files.remove(path)
        return answer

    def _copy_kernel(self, **approval: Any) -> None:
        from pathlib import Path

        b64 = base64.b64encode(Path(__file__).with_name("_kernel.py").read_bytes()).decode()
        self.exec(f"mkdir -p ~/.qr && echo '{b64}' | base64 -d > {_KERNEL}.tmp && mv {_KERNEL}.tmp {_KERNEL}", **approval)

    def _kernel(self, args: str) -> str:
        cmd = f"[ -f {_KERNEL} ] || {{ echo {_NO_KERNEL}; exit 0; }}; python3 {_KERNEL} {args}"
        e = self.exec(cmd)
        if (e.get("stdout") or "").strip() == _NO_KERNEL:
            self._copy_kernel()
            e = self.exec(cmd)
        if e.get("exitCode"):
            why = (e.get("stderr") or e.get("stdout") or e["status"]).strip()
            missing = "There is no context" in why
            raise SandboxesError(404 if missing else 400, "context_not_found" if missing else "invalid_request", why)
        return e.get("stdout") or ""

    def create_code_context(self, name: Optional[str] = None, *, cwd: Optional[str] = None) -> Json:
        """A Python kernel of its own for run_code(context=...), starting in the folder cwd (default: the home
        folder). Returns {"id", "cwd"}; without a name, the id is made up. Each one takes memory until removed."""
        name = _context_name(name) or f"ctx_{uuid.uuid4().hex[:16]}"
        return json.loads(self._kernel(f"create {name}" + (f" {shlex.quote(cwd)}" if cwd else "")))

    def code_contexts(self) -> List[Json]:
        """The contexts made so far, oldest first. The sandbox's own kernel isn't one of them."""
        return json.loads(self._kernel("list"))

    def remove_code_context(self, context: str) -> None:
        """Ends a context's kernel and what its cells started."""
        self._kernel(f"remove{_context_name(context, ' ')}")

    def restart_code(self, context: Optional[str] = None) -> None:
        """Starts a fresh kernel for run_code(), or for one context: variables are cleared, and a cell still running is ended."""
        if context:
            self._kernel(f"restart{_context_name(context, ' ')}")
        else:
            self.exec(f"[ ! -f {_KERNEL} ] || python3 {_KERNEL} restart")

    def host(self, port: int) -> str:
        """The preview host for a port (no scheme), whether or not it is exposed yet."""
        return f"{port}-{self.id.replace('_', '-')}.{self._client.preview_domain}"

    def fork(
        self,
        count: Optional[int] = None,
        *,
        snapshot_id: Optional[str] = None,
        name: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        timeout_sec: Optional[int] = None,
        cpu_class: Optional[str] = None,
        cpus: Optional[int] = None,
        memory_mb: Optional[int] = None,
        disk_gb: Optional[int] = None,
        egress: Optional[Json] = None,
        idempotency_key: Optional[str] = None,
    ) -> Json:
        """Copies this sandbox's files as they are now (or uses snapshot_id) and starts up to 10 copies. idempotency_key: a key
        you make up so a retry after a timeout gets the first answer back, not more copies.
        cpu_class, cpus, memory_mb and disk_gb give the copies a different size: this is how a
        sandbox is resized (fork, then destroy the original). egress replaces the network
        rules, for example wider than a locked original allows.
        One started from a disk snapshot is refused (409): save its disk with snapshot(name, disk=True) and
        create from that.
        Returns {"snapshot", "sandboxes": [Sandbox, ...], "errors"}. snapshot is the one you named with
        snapshot_id, and None without it: there is nothing to delete."""
        r = self._client.request(
            "POST",
            f"/sandboxes/{_q(self.id)}/fork",
            {
                "count": count,
                "snapshotId": snapshot_id,
                "name": name,
                "env": env,
                "timeoutSec": timeout_sec,
                "cpuClass": cpu_class,
                "cpus": cpus,
                "memoryMb": memory_mb,
                "diskGb": disk_gb,
                "egress": egress,
            },
            idempotency_key=idempotency_key,
        )
        r["sandboxes"] = [Sandbox(self._client, s) for s in r.get("sandboxes") or []]
        return r

    def clone(self, count: Optional[int] = None, *, name: Optional[str] = None, timeout_sec: Optional[int] = None) -> Json:
        """Starts up to 10 running copies of this sandbox with everything in it at this
        instant: memory, running programs, env and files. Each copy has the source's size,
        template, network rules and metadata, its own id and no ports. The source keeps
        running; it is held paused only while it is copied (freezeMs). Copies are named
        <name>-1, <name>-2, ... Returns {"sandboxes": [Sandbox, ...], "errors", "freezeMs", "totalMs"}."""
        r = self._client.request(
            "POST", f"/sandboxes/{_q(self.id)}/clone", {"count": count, "name": name, "timeoutSec": timeout_sec}
        )
        r["sandboxes"] = [Sandbox(self._client, s) for s in r.get("sandboxes") or []]
        r.setdefault("errors", [])
        return r

    def resize(
        self,
        *,
        cpu_class: Optional[str] = None,
        cpus: Optional[int] = None,
        memory_mb: Optional[int] = None,
        disk_gb: Optional[int] = None,
        stop_running: bool = False,
    ) -> "Sandbox":
        """Gives this sandbox a new size. A sandbox can't change size in place, so this
        copies it (fork with the new size), destroys the original and returns the copy:
        a new id, the same files, name and rules, and the shared ports with their
        addresses, short links and domains. Processes and memory aren't carried over, so
        start a port's server again; qr_token links end with the original.
        A paused original gives a paused copy. A command still running refuses it
        (409 busy) unless stop_running, which stops a streamed one first.
        One started from a disk snapshot is refused (409): save its disk with snapshot(name, disk=True) and
        create one from that at the size you want."""
        if not (cpu_class or cpus or memory_mb or disk_gb):
            raise ValueError("resize: give cpu_class, cpus, memory_mb or disk_gb")
        # The server resizes in one call and keeps the time left and durability.
        # Older servers answer 404: copy it from here as before.
        try:
            body = {"cpuClass": cpu_class, "cpus": cpus, "memoryMb": memory_mb, "diskGb": disk_gb, "stopRunning": stop_running}
            r = self._client.request("POST", f"/sandboxes/{_q(self.id)}/resize", {k: v for k, v in body.items() if v})
            return Sandbox(self._client, r["sandbox"])
        except SandboxesError as e:
            if e.status != 404 or e.code != "http_error":
                raise
        was_paused = self.refresh()["status"] == "paused"
        r = self.fork(name=self.info.get("name"), cpu_class=cpu_class, cpus=cpus, memory_mb=memory_mb, disk_gb=disk_gb)
        if not r["sandboxes"]:
            raise SandboxesError(502, "fork_failed", "The resized copy couldn't be started; the original is unchanged")
        copy = r["sandboxes"][0]
        self.destroy()
        if was_paused:
            copy.pause()
        return copy

    def rewind(self, snapshot_id: Optional[str] = None, save_current: Optional[bool] = None) -> Json:
        """Puts the files back as they were in a snapshot (the latest by default).
        save_current keeps a snapshot of now first. Returns {"sandbox", "savedSnapshot"}."""
        r = self._client.request(
            "POST", f"/sandboxes/{_q(self.id)}/rewind", {"snapshotId": snapshot_id, "saveCurrent": save_current}
        )
        self.info = r["sandbox"]
        return r

    def check(self) -> Json:
        """The health check, run now on a running sandbox: clock, writable workdir, disk and memory left.

        ``ok`` is False only when a hard check failed. Forks and resumes already run it
        before handing a sandbox over.
        """
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/check")

    def metrics(self, hours: Optional[int] = None) -> Json:
        """CPU, memory, disk, runtime, storage and egress, with readings over the last hours (default 24, up to 168,
        or 720 on Pro and up)."""
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/metrics" + (f"?hours={int(hours)}" if hours else ""))

    def sync_volumes(self) -> List[Json]:
        """Saves the attached volumes now (they're also saved on pause, stop and near the deadline)."""
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/volumes/sync")["volumes"]

    def pause(self) -> Json:
        """Freezes the sandbox, keeping memory, files and processes. Paused time isn't billed."""
        return self._set("/pause")

    def persist(self, name: Optional[str] = None) -> Json:
        """Makes a running ephemeral sandbox persistent in place (same id, same VM, no restart): its home folder is saved first. A name also works as its id."""
        return self._set("/persist", "POST", {"name": name} if name else {})

    def keep_machine(self, keep_machine_sec: Optional[int]) -> Json:
        """Sets how long a pause keeps this persistent sandbox's whole machine: 3600 (an hour) to 31536000
        (a year) seconds, 0 until you delete it, or None for your plan's default. Works in any state and
        counts from the pause. A longer time than the default counts the disk space it uses and its memory toward your
        paused storage."""
        self.info = self._client.request("PUT", f"/sandboxes/{_q(self.id)}/keep-machine", {"keepMachineSec": keep_machine_sec}, keep_none=True)
        return self.info

    def release(self, confirm: bool = False) -> Json:
        """Makes a running persistent sandbox ephemeral in place. Its stored copy is deleted and a stop deletes its files, so confirm=True is required."""
        return self._set("/release", "POST", {"confirm": bool(confirm)})

    def resume(self) -> Json:
        """Resumes a paused sandbox with the session time it had left."""
        return self._set("/resume")

    def set_egress(
        self,
        mode: Optional[str] = None,
        allow: Optional[List[str]] = None,
        deny: Optional[List[str]] = None,
        fixed_address: Optional[bool] = None,
    ) -> Json:
        """Changes the network rules while the sandbox runs. Arguments left out keep their value.
        fixed_address=True sends its connections out from your fixed outbound address (qr.fixed_address()).
        Can widen up to the sandbox's maxMode; past it (a locked sandbox) the API answers
        409 egress_too_wide: fork it with the new egress instead."""
        body: Json = {}
        if mode is not None:
            body["mode"] = mode
        if allow is not None:
            body["allow"] = allow
        if deny is not None:
            body["deny"] = deny
        if fixed_address is not None:
            body["fixedAddress"] = fixed_address
        return self._set("/egress", body=body, method="PUT")

    def set_private_network(self, name: Optional[str] = None, host: Optional[str] = None, ports: Optional[List[int]] = None) -> Json:
        """Changes its private network, its name there or the ports it opens. Arguments left out
        keep their value; host="" takes its name away, ports=[] closes every port. A sandbox
        started without a private network can't join one (409 not_supported)."""
        body: Json = {}
        if name is not None:
            body["name"] = name
        if host is not None:
            body["host"] = host
        if ports is not None:
            body["ports"] = ports
        return self._set("/private-network", body=body, method="PUT")

    def leave_private_network(self) -> Json:
        """Takes it out of its private network, for good. To close it for a while, use set_private_network(ports=[])."""
        return self._set("/private-network", method="DELETE")

    def set_spend_cap(self, cap_usd: Optional[float]) -> Json:
        """Caps what this sandbox may spend, in dollars (None for none). An API key may only
        lower the cap; raising or removing it needs a person in the dashboard."""
        self.info = self._client.request("PUT", f"/sandboxes/{_q(self.id)}/spend-cap", {"capUsd": cap_usd}, keep_none=True)
        return self.info

    def report(self) -> Json:
        """What the agent did: counts, approvals and who decided them, hosts reached and
        blocked, files and the timeline. Written from the audit log, no AI model."""
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/report")

    def report_pdf(self) -> bytes:
        """The same report as a PDF file."""
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/report?format=pdf", raw=True)

    def image(self) -> Json:
        """The sandbox's image and the exact package versions in it."""
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/image")

    def set_timeout(self, timeout_sec: int) -> Json:
        """Resets the deadline to now + timeout_sec. 0 removes the time limit, on a plan that allows it."""
        return self._set("/timeout", body={"timeoutSec": timeout_sec})

    def fill_login(self, login: str, submit: bool = True) -> Json:
        """Types a saved login's username, password and current two-step code into this
        sandbox's Quiet Robot Agent Browser, on an https page of the login's sites only.
        Your code never receives the values. Returns {"login", "filled", "host", "submitted"};
        call again on the next page when a site asks for them one at a time."""
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/browser-fill", {"login": login, "submit": submit})

    def fill_card(self, secret: str, card: str, sites: Optional[List[str]] = None, submit: bool = False) -> Json:
        """Types a Privacy card (its token, with a saved key that has spending rules) into the
        checkout page open in this sandbox's browser. Your code never receives the number. Returns
        {"filled", "host", "last4", "submitted"}. The key's rules decide first: a held fill raises
        409 approval_required, a refused one 403 spend_blocked."""
        body: Dict[str, Any] = {"secret": secret, "card": card, "submit": submit}
        if sites:
            body["sites"] = sites
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/browser-fill-card", body)

    def browser_look(self, max_chars: Optional[int] = None, all: bool = False, screenshot: bool = False) -> Json:
        """The Agent Browser's open page as text for an agent: one numbered line per thing it can act
        on (`[12] button "Save"`), headings, text, `*` on what is new since the last look. Password,
        card and code fields show only dots. Returns {"snapshot"}. screenshot=True adds "screenshot":
        a JPEG of what is on the screen ("data" in base64, "mimeType", "width", "height") with those
        fields blacked out, or None with "screenshotError" when none could be taken."""
        body: Dict[str, Any] = {}
        if max_chars:
            body["maxChars"] = max_chars
        if all:
            body["all"] = True
        if screenshot:
            body["screenshot"] = True
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/browser-look", body)

    def browser_act(self, action: str, **args: Any) -> Json:
        """One action on the Agent Browser's open page: go (url=), back, click (id=), type (id=, text=),
        press (key=, such as "Enter" or "Control+a"), select (id=, option=), scroll (direction="up"|"down") or wait (ms=).
        dialog (accept=, text= for a prompt box),
        hover (id=), double_click (id=), right_click (id=), drag (id=, to=),
        upload (id=, path= of a file in the sandbox), save (the open PDF, into ~/Downloads), Returns
        {"result", "refused", "snapshot"}. Typing into a password, card or code field is refused: use
        fill_login and fill_card. Raw DevTools access to the browser can reveal passwords, secrets and
        card details; this is the safe way to drive it."""
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/browser-act", {"action": action, **args})

    def ask_for_help(self, reason: str = "captcha", message: Optional[str] = None, url: Optional[str] = None, wait_sec: float = 1800) -> Json:
        """Asks a person for help with this sandbox's browser: a CAPTCHA ("captcha"), a
        sign-in step ("sign_in"), a bank or text-message code ("code") or anything only a person should do ("other"). The people
        who get approval emails are told; one takes control in the live view, hands back
        and presses Done. Waits up to wait_sec (default 30 minutes; 0 returns at once) and
        returns the request: status "done" means carry on, "cancelled" or "expired" means
        nobody helped."""
        body: Dict[str, Any] = {"reason": reason}
        if message is not None:
            body["message"] = message
        if url is not None:
            body["url"] = url
        h = self._client.request("POST", f"/sandboxes/{_q(self.id)}/browser-help", body)
        until = time.monotonic() + wait_sec
        while h.get("status") == "open" and time.monotonic() < until:
            wait = max(1, min(55, int(until - time.monotonic() + 0.999)))
            h = self.help(h["id"], wait)
        return h

    def help(self, help_id: str, wait_sec: int = 0) -> Json:
        """A help request by id; wait_sec (up to 55) holds while it's open."""
        q = f"?wait={int(wait_sec)}" if wait_sec else ""
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/browser-help/{_q(help_id)}{q}")

    def finish_help(self, help_id: str, cancel: bool = False, note: Optional[str] = None) -> Json:
        """Finishes a help request: cancel=True when it's no longer needed (the agent got
        past the page itself), else marks it done with an optional note."""
        body: Dict[str, Any] = {"cancel": cancel}
        if note is not None:
            body["note"] = note
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/browser-help/{_q(help_id)}/done", body)

    def request_purchase(self, url: str, items: List[Json], total_cents: int, currency: str = "USD", merchant: Optional[str] = None, note: Optional[str] = None, screenshot: Optional[str] = None, wait_sec: float = 1800) -> Json:
        """Before the browser agent presses Pay, says what it is buying. The sandbox's budget
        answers: status "approved" (check out), "pending" (a person decides on the Approvals
        page, who sees the cart and the screenshot) or "blocked". Waits for a person (up to
        wait_sec, default 30 minutes; 0 returns at once) and returns the purchase: only status
        "approved" means pay. items is [{"name", "quantity", "priceCents"}]; screenshot is a
        base64 PNG, JPEG or WebP of the checkout page. Never include a card number. After
        checkout, call purchase_receipt."""
        body: Dict[str, Any] = {"url": url, "items": items, "totalCents": total_cents, "currency": currency}
        for k, v in (("merchant", merchant), ("note", note), ("screenshot", screenshot)):
            if v is not None:
                body[k] = v
        p = self._client.request("POST", f"/sandboxes/{_q(self.id)}/browser-purchase", body)
        until = time.monotonic() + wait_sec
        while p.get("status") == "pending" and time.monotonic() < until:
            wait = max(1, min(55, int(until - time.monotonic() + 0.999)))
            p = self.purchase(p["id"], wait)
        return p

    def purchase(self, purchase_id: str, wait_sec: int = 0) -> Json:
        """A purchase by id; wait_sec (up to 55) holds while a person decides."""
        q = f"?wait={int(wait_sec)}" if wait_sec else ""
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/browser-purchase/{_q(purchase_id)}{q}")

    def purchase_receipt(self, purchase_id: str, total_cents: int, currency: str = "USD", order_id: Optional[str] = None, last4: Optional[str] = None, confirmation_url: Optional[str] = None, note: Optional[str] = None) -> Json:
        """After checkout: the order number, what was charged and the card's last four digits.
        A total over what was approved is flagged and a person is emailed."""
        body: Dict[str, Any] = {"totalCents": total_cents, "currency": currency}
        for k, v in (("orderId", order_id), ("last4", last4), ("confirmationUrl", confirmation_url), ("note", note)):
            if v is not None:
                body[k] = v
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/browser-purchase/{_q(purchase_id)}/receipt", body)

    def cancel_purchase(self, purchase_id: str) -> Json:
        """The agent decided not to buy: cancels a pending or approved purchase."""
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/browser-purchase/{_q(purchase_id)}/cancel", {})

    def purchases(self, status: Optional[str] = None) -> List[Json]:
        """This sandbox's purchases, newest first."""
        q = f"?status={_q(status)}" if status else ""
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/browser-purchase{q}")["data"]

    def solve_captcha(self, kind: str, site_key: str, url: str, wait_sec: float = 180) -> Json:
        """Asks your own CAPTCHA-solving account to solve one CAPTCHA the browser can't pass (kind:
        "recaptcha_v2", "hcaptcha" or "turnstile") and waits for the answer. Off unless an owner or admin
        turned it on; refused on sign-in and payment pages and for a signed browser; each sandbox has a
        limit. The token comes once: put it in the page's response field. If it is off or refused, use ask_for_help."""
        s = self._client.request("POST", f"/sandboxes/{_q(self.id)}/browser-captcha", {"kind": kind, "siteKey": site_key, "url": url})
        until = time.monotonic() + wait_sec
        while s.get("status") == "pending" and time.monotonic() < until:
            wait = max(1, min(55, int(until - time.monotonic() + 0.999)))
            s = self._client.request("GET", f"/sandboxes/{_q(self.id)}/browser-captcha/{_q(s['id'])}?wait={wait}")
        return s

    def browser_identity(self) -> Json:
        """What the browser presents (time zone, language, screen) against where its traffic leaves, and what disagrees."""
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/browser-identity")

    def browser_budget(self) -> Json:
        """What this sandbox's browser may buy, and what it has spent."""
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/browser-budget")

    def set_browser_budget(self, limit_cents: Optional[int] = None, auto_under_cents: Optional[int] = None, merchants: Optional[List[str]] = None, other_merchants: str = "ask") -> Json:
        """Sets what the browser may buy: a limit for the whole session, an amount that needs no
        approval, and the sites it may buy from (other_merchants "ask" or "block" for any other).
        With no budget every purchase asks a person. A key can only tighten a budget."""
        body: Dict[str, Any] = {"limitCents": limit_cents, "autoUnderCents": auto_under_cents, "merchants": merchants or [], "otherMerchants": other_merchants}
        return self._client.request("PUT", f"/sandboxes/{_q(self.id)}/browser-budget", body)

    def open_editor(self, execution_id: Optional[str] = None) -> Json:
        """Opens the code editor in this sandbox (files, terminals, Run, a preview).

        Returns {"status": "ready", "url": ...}: a private link that signs a browser in,
        so give it only to people who may use the sandbox. When the organization holds
        commands for approval, an API key gets {"status": "pending_approval", "executionId": ...}
        first; once a person approves it, call again with that execution_id.
        """
        body: Json = {"executionId": execution_id} if execution_id else {}
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/editor", body)

    def open_t3_code(self, execution_id: Optional[str] = None) -> Json:
        """Opens T3 Code in a t3-code or coding-agent sandbox: Claude Code and Codex in a browser tab.

        Returns {"status": "ready", "url": ...}: a private link that signs a browser in and
        pairs it with T3 Code. The pairing works once, within an hour; call again for
        another. The sandbox gets time to work: its time limit goes as far as the plan
        allows, and it pauses after 15 minutes with no agent working and nobody there.
        Call set_timeout afterwards to limit it yourself. T3 Code includes a terminal, so treat the link as a secret and give it only
        to people who may use the sandbox. Approvals work as for
        open_editor: {"status": "pending_approval", "executionId": ...} first, then call again
        with that execution_id.
        """
        body: Json = {"executionId": execution_id} if execution_id else {}
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/t3-code", body)

    def open_screens(self, execution_id: Optional[str] = None) -> Json:
        """Opens the page with every agent's screen, in a t3-code sandbox.

        Returns {"status": "ready", "url": ...}: a private link that signs a browser in. From
        the page a person can watch the agents' browsers and take one over, so give the link
        only to people who may use the sandbox. Approvals work as for open_editor.
        """
        body: Json = {"executionId": execution_id} if execution_id else {}
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/screens", body)

    def snapshot(self, name: Optional[str] = None, *, memory: Optional[bool] = None, disk: Optional[bool] = None) -> Json:
        """Saves a copy of the sandbox's home folder. Start new sandboxes from it with create(snapshot_id=...).
        memory=True saves the running sandbox whole, its memory and programs too: start copies of it with
        start_snapshot(id), within 7 days and also after this sandbox is gone. Not yet for sandboxes with
        secrets, channels, wallets or volumes.
        disk=True saves the whole disk instead: system packages, /opt and every folder, without memory. Start
        new sandboxes from it, at any size, with create(snapshot_id=...). It is kept until you delete it, at most
        20 per organization, on the one machine that saved it, so it isn't a backup. Files holding keys are copied
        too. A sandbox with volumes answers 409 disk_snapshot_unavailable, and every sandbox 400
        disk_snapshots_unavailable until disk snapshots are on for your organization. Give memory or disk, not both."""
        return self._client.request("POST", f"/sandboxes/{_q(self.id)}/snapshots", {"name": name, "memory": memory, "disk": disk})

    def executions(self) -> List[Json]:
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/executions")["executions"]

    def audit(
        self, before: Optional[int] = None, limit: Optional[int] = None, action: Optional[str] = None, from_time: Any = None, to_time: Any = None
    ) -> List[Json]:
        """This sandbox's audit log, newest first: up to 1000 events at a time, 100
        when left out. Every one at once: qr.export_audit(sandbox_id=...)."""
        sent = _sent(before=before, limit=limit, action=action, **{"from": _iso(from_time), "to": _iso(to_time)})
        return self._client.request("GET", f"/sandboxes/{_q(self.id)}/audit{sent}")["events"]

    def destroy(self, *, discard_volume_changes: bool = False) -> Json:
        """Stops the sandbox and ends its billing. Answers once it is stopped; its microVM
        is removed a few seconds after. Many at once: Sandboxes.destroy_many().

        Its volumes are saved first. When they can't be, it isn't destroyed, and the error's
        code is files_unreadable or volume_save_failed: discard_volume_changes=True destroys
        it without the unsaved changes, and each volume keeps its last saved copy."""
        return self._set("?discardVolumeChanges=true" if discard_volume_changes else "", "DELETE")

    def __enter__(self) -> "Sandbox":
        return self

    def __exit__(self, *exc: Any) -> None:
        try:
            self.destroy()
        except SandboxesError:
            pass


#: The keyword arguments create() takes; create_many() takes the same, except run.
_CREATE_OPTIONS = frozenset(inspect.signature(Sandboxes.create).parameters) - {"self", "run"}
