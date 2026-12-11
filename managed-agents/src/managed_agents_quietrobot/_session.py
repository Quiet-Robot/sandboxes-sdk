"""One Claude Managed Agents session's sandbox and its run in the Agent Playground.

The worker makes one SessionSandbox for each piece of work it claims: from a
message to the session until the session goes idle again. The sandbox is
found again by its tags, so the next message to the same session gets the
same files back, even from another worker process.
"""

from __future__ import annotations

import logging
import posixpath
import threading
from typing import Any, Dict, List, Optional

from quietrobot_sandboxes import Sandbox, Sandboxes, SandboxesError

HOME = "/home/sandbox"

#: Where a run is watched live, and where held commands are decided.
RUN_URL = "https://quietrobot.ai/app/dashboard/graphs/{id}"
APPROVALS_URL = "https://quietrobot.ai/app/dashboard/approvals"

log = logging.getLogger("managed_agents_quietrobot")

#: Metadata the sandbox and the run are tagged with.
SESSION = "claude_session"
AGENT = "claude_agent"

#: The one step every Playground run of a session has.
STEP = "claude"

#: Guards for the Playground run. Sandbox time and spend are what count here;
#: the model's spend is capped by the session's own budget.
DEFAULT_GUARDS = {"maxLoops": 5, "timeSec": 1800, "budgetUsd": 1.0}

#: The most the step's output holds: the log of finished calls, newest kept.
OUTPUT_LIMIT = 2000

#: Tool calls refused after a guard stopped the run say this.
STOPPED = "Quiet Robot stopped this run: {reason}. Don't call any more tools. Tell the user what you did and what is left."


def playground_graph(name: str) -> Dict[str, Any]:
    """The graph a session's run is drawn as: Claude's work, then done."""
    return {
        "name": name[:80],
        "start": STEP,
        "nodes": [{"id": STEP, "kind": "run", "label": "Claude"}, {"id": "end", "kind": "end", "label": "Done"}],
        "edges": [{"from": STEP, "to": "end", "when": "always"}],
    }


class RunStopped(RuntimeError):
    """A guard (time or spend) stopped the session's Playground run, or someone cancelled it."""


class SessionSandbox:
    """The Quiet Robot sandbox one session's tools run in, started on the first
    tool call, and the Agent Playground run that shows the work.

    Methods are blocking (the Quiet Robot SDK is): the tools call them in a thread.
    """

    def __init__(
        self,
        client: Sandboxes,
        session_id: str,
        *,
        name: str = "Claude",
        agent_id: Optional[str] = None,
        template: Optional[str] = None,
        create: Optional[Dict[str, Any]] = None,
        playground: bool = True,
        guards: Optional[Dict[str, Any]] = None,
        known: Optional[Dict[str, str]] = None,
    ):
        self.client = client
        self.session_id = session_id
        self.name = name
        self.agent_id = agent_id
        self.template = template
        self.create_args = dict(create or {})
        self.playground = playground
        self.guards = {**DEFAULT_GUARDS, **(guards or {})}
        #: session id -> sandbox id, shared by one worker's sessions.
        self._known = known if known is not None else {}
        self._lock = threading.Lock()
        self._sbx: Optional[Sandbox] = None
        self.run_id: Optional[str] = None
        #: Why the run was stopped, once it was.
        self.stopped: Optional[str] = None
        #: Where the next bash command runs (a lone `cd` moves it).
        self.cwd = HOME
        self.calls = 0
        #: One line per finished call ("ok      bash: pytest -q"), shown as the step's output.
        self.log: List[str] = []
        #: Why the Playground run couldn't be opened, if it couldn't.
        self.problem: Optional[str] = None
        self._closed = False

    # -- the sandbox ---------------------------------------------------------

    def sandbox(self) -> Sandbox:
        """The session's sandbox: the one it used before, else a new one. Opens the run."""
        with self._lock:
            if self._sbx is None:
                self._sbx = self._find() or self._start()
                self._known[self.session_id] = self._sbx.id
                if self.playground:
                    self._open_run()
            return self._sbx

    def _find(self) -> Optional[Sandbox]:
        sid = self._known.get(self.session_id)
        if sid:
            try:
                sbx = self.client.get(sid)
                if sbx.status in ("running", "paused"):
                    return sbx
            except SandboxesError:
                pass
        for status in ("running", "paused"):
            try:
                rows = self.client.list(status=status)
            except SandboxesError:
                return None
            for row in rows:
                if (row.get("metadata") or {}).get(SESSION) == self.session_id:
                    return Sandbox(self.client, row)
        return None

    def _start(self) -> Sandbox:
        args = dict(self.create_args)
        metadata = dict(args.pop("metadata", None) or {})
        metadata[SESSION] = self.session_id
        if self.agent_id:
            metadata[AGENT] = self.agent_id
        args.setdefault("timeout_sec", 3600)
        args.setdefault("auto_pause_sec", 300)
        if self.template:
            args.setdefault("template", self.template)
        return self.client.create(metadata=metadata, **args)

    # -- the Playground run ---------------------------------------------------

    def _open_run(self) -> None:
        body = {
            "graph": playground_graph(self.name),
            "mode": "external",
            "guards": self.guards,
            "metadata": {SESSION: self.session_id, **({AGENT: self.agent_id} if self.agent_id else {})},
        }
        try:
            self.run_id = self.client.request("POST", "/runs", body)["id"]
            log.info("session %s: watch it live at %s", self.session_id, RUN_URL.format(id=self.run_id))
        except SandboxesError as e:
            # The run is a view of the work: without it the tools still run, governed as ever.
            self.run_id = None
            self.playground = False
            self.problem = f"{e.code}: {e.message}"
            log.warning("session %s: no Playground run (%s); the tools still run", self.session_id, self.problem)

    def report(self, status: str, message: str) -> None:
        """Updates the run's Claude step; raises RunStopped once a guard has stopped the run."""
        if self.stopped:
            raise RunStopped(self.stopped)
        if not self.run_id:
            return
        body = {"node": STEP, "status": status, "message": message[:500], "sandboxId": self._sbx.id if self._sbx else None}
        if self.log:
            body["output"] = self.output()
        try:
            answer = self.client.request("POST", f"/runs/{self.run_id}/steps", body)
        except SandboxesError as e:
            if e.status in (401, 403, 404):
                raise RunStopped(f"the run can't be reported ({e.message})") from e
            return  # a blip: the next call reports again, and the server's time guard still holds
        if answer.get("stop"):
            self.stopped = answer.get("reason") or "a guard was reached"
            raise RunStopped(self.stopped)

    def start_call(self, what: str) -> Sandbox:
        """Before each tool call: the sandbox, with the run told what Claude is doing."""
        if self.stopped:
            raise RunStopped(self.stopped)
        sbx = self.sandbox()
        self.calls += 1
        self.report("running", what)
        return sbx

    def finish_call(self, outcome: str, what: str) -> None:
        """After each call: its outcome (ok, failed, refused, ...) goes on the log."""
        line = f"{outcome:<8}{what}".replace("\n", " ")
        self.log.append(line if len(line) <= 160 else line[:157] + "...")

    def output(self) -> str:
        """The log, newest lines kept when it is too long for the step."""
        lines = list(self.log)
        text = "\n".join(lines)
        while len(text) > OUTPUT_LIMIT and len(lines) > 1:
            lines.pop(0)
            text = f"({len(self.log) - len(lines)} earlier calls not shown)\n" + "\n".join(lines)
        return text[-OUTPUT_LIMIT:]

    def close(self, error: Optional[BaseException] = None) -> None:
        """When the work ends: the run finishes and the sandbox pauses with its files.
        Safe to call more than once."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            sbx, run_id = self._sbx, self.run_id
        if run_id and not self.stopped:
            calls = f"{self.calls} tool call{'' if self.calls == 1 else 's'}"
            try:
                if error is None:
                    done = {"node": STEP, "status": "ok", "message": f"Done: {calls}", **({"output": self.output()} if self.log else {})}
                    self.client.request("POST", f"/runs/{run_id}/steps", done)
                    self.client.request("POST", f"/runs/{run_id}/finish", {"status": "done"})
                else:
                    why = f"{type(error).__name__}: {error}"[:500]
                    failed = {"node": STEP, "status": "fail", "message": why, **({"output": self.output()} if self.log else {})}
                    self.client.request("POST", f"/runs/{run_id}/steps", failed)
                    self.client.request("POST", f"/runs/{run_id}/finish", {"status": "failed", "error": why})
            except SandboxesError:
                pass  # already over: a guard stopped it, or someone cancelled it
        if sbx is not None:
            try:
                sbx.pause()
            except SandboxesError:
                pass

    # -- paths ----------------------------------------------------------------

    @staticmethod
    def path(p: Optional[str], base: str = HOME) -> str:
        """A path in the sandbox: absolute as given, ~ and relative ones from base."""
        if not p:
            return base
        if p == "~" or p.startswith("~/"):
            p = HOME + p[1:]
        return posixpath.normpath(p if p.startswith("/") else posixpath.join(base, p))


def close_session(session_id: str, client: Optional[Sandboxes] = None) -> List[str]:
    """Deletes the sandbox (or sandboxes) a session's tools ran in. Returns their ids.

    Call it when you are done with a session; a paused sandbox costs no CPU but
    keeps its files until then (or until your plan deletes it)."""
    client = client or Sandboxes()
    gone: List[str] = []
    for status in ("running", "paused"):
        for row in client.list(status=status):
            if (row.get("metadata") or {}).get(SESSION) == session_id:
                try:
                    Sandbox(client, row).destroy()
                    gone.append(row["id"])
                except SandboxesError:
                    pass
    return gone
