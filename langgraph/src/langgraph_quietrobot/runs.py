"""Shows a LangGraph execution as a run on the Quiet Robot dashboard.

    from langgraph_quietrobot import RunTracker

    tracker = RunTracker(guards={"maxLoops": 5, "timeSec": 600, "budgetUsd": 0.50})
    app = tracker.wrap(builder.compile(checkpointer=saver))
    app.invoke(state, {"configurable": {"thread_id": "fix-42"}})

Off unless you use a RunTracker. When the graph starts, the tracker creates an
external run (mode "external") whose graph is the compiled graph's nodes and
edges, so the dashboard can draw it. Each sandbox_node then reports when it
starts and finishes, with its sandbox and the snapshot it took. Guards are
checked on the server against what is reported: once one is reached the
answer says stop, and the node raises RunStopped so the loop ends. When the
graph completes the run is finished as done; when it raises, as failed. A
graph paused at an approval keeps its run open, and resuming it (in this
process or another) carries on with the same run.
"""

from __future__ import annotations

import datetime
from typing import Any, Dict, Iterator, List, Optional

from langchain_core.runnables import RunnableConfig
from langgraph.func import task
from langgraph.types import Command
from quietrobot_sandboxes import Sandboxes, SandboxesError

Json = Dict[str, Any]

#: The configurable key that carries the run id to the nodes.
RUN_KEY = "quietrobot_run_id"
#: Metadata the run is tagged with, so a resumed graph finds it again.
THREAD = "langgraph_thread"

START = "__start__"
END = "__end__"


class RunStopped(RuntimeError):
    """Raised in a node when the run's guard (loops, time or spend) was reached,
    or the run was cancelled. It ends the graph; sandbox_retry() never retries it."""

    def __init__(self, run_id: str, reason: Optional[str], node: Optional[str] = None):
        where = f" at {node}" if node else ""
        super().__init__(f"Quiet Robot stopped run {run_id}{where}: {reason or 'a guard was reached'}")
        self.run_id = run_id
        self.reason = reason
        self.node = node


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _q(s: str) -> str:
    import urllib.parse

    return urllib.parse.quote(s, safe="")


def graph_of(app: Any, name: Optional[str] = None) -> Json:
    """The compiled graph as a Quiet Robot graph, for drawing: node ids and labels,
    and edges (when "always"). LangGraph's start becomes the graph's start; its end an "end" step."""
    g = app.get_graph()
    nodes: List[Json] = []
    for nid, node in g.nodes.items():
        if nid == START:
            continue
        if nid == END:
            nodes.append({"id": END, "kind": "end", "label": "End"})
        else:
            nodes.append({"id": nid, "kind": "run", "label": str(getattr(node, "name", None) or nid)})
    # LangGraph picks the next node itself, so every edge is drawn as "always".
    edges = [{"from": e.source, "to": e.target, "when": "always"} for e in g.edges if e.source != START]
    firsts = [e.target for e in g.edges if e.source == START]
    start = firsts[0] if firsts else (nodes[0]["id"] if nodes else END)
    return {"name": name or getattr(app, "name", None) or "LangGraph", "start": start, "nodes": nodes, "edges": edges}


# -- step reports, used by sandbox_node -----------------------------------------


def run_of(config: Optional[RunnableConfig]) -> Optional[str]:
    """The tracked run this graph execution reports to, if any."""
    return ((config or {}).get("configurable") or {}).get(RUN_KEY)


def _report(client: Sandboxes, run_id: str, body: Json) -> Json:
    # A plain request, so this works with any SDK version this package allows.
    return client.request("POST", f"/runs/{_q(run_id)}/steps", body)


#: A task, so a graph that resumes after an interrupt doesn't report the start again.
report_task = task(name="quietrobot_run_step")(_report)


def report(client: Sandboxes, run_id: str, node: str, status: str, **fields: Any) -> Json:
    """Reports one step. fields: label, sandboxId, snapshotId, message, startedAt, finishedAt."""
    return _report(client, run_id, {"node": node, "status": status, **{k: v for k, v in fields.items() if v is not None}})


def check(answer: Optional[Json], run_id: str, node: str) -> None:
    """Raises RunStopped when the answer to a report says the run must stop."""
    if answer and answer.get("stop"):
        raise RunStopped(run_id, answer.get("reason"), node)


# -- the tracker ------------------------------------------------------------------


class RunTracker:
    """Reports graph executions as external runs. One run per execution of the
    graph: a fresh input starts a new run, a Command(resume=...) continues the
    thread's open run.

    guards: {"maxLoops", "timeSec", "budgetUsd"}, checked by the server against
    the reported steps (defaults 5 loops, 300 s, $0.25). name: the run's name
    (the compiled graph's name by default). metadata: extra tags for the run.
    """

    def __init__(
        self,
        client: Optional[Sandboxes] = None,
        *,
        guards: Optional[Json] = None,
        name: Optional[str] = None,
        metadata: Optional[Dict[str, str]] = None,
    ):
        self._client = client
        self.guards = guards
        self.name = name
        self.metadata = dict(metadata or {})
        self._open: Dict[str, str] = {}

    @property
    def client(self) -> Sandboxes:
        if self._client is None:
            self._client = Sandboxes()
        return self._client

    def wrap(self, app: Any) -> "TrackedGraph":
        """The compiled graph with invoke and stream reporting runs."""
        return TrackedGraph(app, self)

    # -- runs ------------------------------------------------------------

    def start(self, app: Any, config: Optional[RunnableConfig] = None, *, resume: bool = False) -> "tuple[str, RunnableConfig]":
        """Creates the run (or, with resume=True, finds the thread's open one) and
        returns its id and the config to run the graph with."""
        thread = ((config or {}).get("configurable") or {}).get("thread_id")
        run_id = self._find(str(thread)) if resume and thread is not None else None
        if run_id is None:
            metadata = dict(self.metadata)
            if thread is not None:
                metadata[THREAD] = str(thread)
            body = {"graph": graph_of(app, self.name), "mode": "external", "guards": self.guards, "metadata": metadata or None}
            run_id = self.client.request("POST", "/runs", body)["id"]
        if thread is not None:
            self._open[str(thread)] = run_id
        cfg: Dict[str, Any] = dict(config or {})
        cfg["configurable"] = {**(cfg.get("configurable") or {}), RUN_KEY: run_id}
        return run_id, cfg  # type: ignore[return-value]

    def _find(self, thread: str) -> Optional[str]:
        if thread in self._open:
            return self._open[thread]
        try:
            rows = self.client.request("GET", "/runs?limit=100")["runs"]
        except SandboxesError:
            return None
        for r in rows:
            if r.get("mode") == "external" and r.get("status") in ("queued", "running") and (r.get("metadata") or {}).get(THREAD) == thread:
                return r["id"]
        return None

    def finish(self, run_id: str, error: Optional[BaseException] = None) -> None:
        """Ends the run: done, or failed with the error."""
        body: Json = {"status": "done"} if error is None else {"status": "failed", "error": f"{type(error).__name__}: {error}"[:2000]}
        try:
            self.client.request("POST", f"/runs/{_q(run_id)}/finish", body)
        except SandboxesError:
            pass  # already over (stopped by a guard, or cancelled)
        for k in [k for k, v in self._open.items() if v == run_id]:
            del self._open[k]

    def _settle(self, app: Any, run_id: str, cfg: RunnableConfig, result: Any = None) -> None:
        """After the graph returns: finish the run, unless it is paused at an interrupt."""
        if isinstance(result, dict) and result.get("__interrupt__"):
            return
        try:
            if app.get_state(cfg).next:
                return
        except Exception:  # no checkpointer: nothing can be paused
            pass
        self.finish(run_id)

    def _failed(self, run_id: str, err: BaseException) -> None:
        if not isinstance(err, RunStopped):
            self.finish(run_id, err)

    # -- running the graph ----------------------------------------------

    def invoke(self, app: Any, input: Any, config: Optional[RunnableConfig] = None, **kwargs: Any) -> Any:
        run_id, cfg = self.start(app, config, resume=isinstance(input, Command))
        try:
            out = app.invoke(input, cfg, **kwargs)
        except BaseException as err:
            self._failed(run_id, err)
            raise
        self._settle(app, run_id, cfg, out)
        return out

    def stream(self, app: Any, input: Any, config: Optional[RunnableConfig] = None, **kwargs: Any) -> Iterator[Any]:
        run_id, cfg = self.start(app, config, resume=isinstance(input, Command))
        try:
            yield from app.stream(input, cfg, **kwargs)
        except GeneratorExit:
            raise  # the caller stopped reading; leave the run as it is
        except BaseException as err:
            self._failed(run_id, err)
            raise
        self._settle(app, run_id, cfg)


class TrackedGraph:
    """A compiled graph whose invoke and stream report runs. Everything else
    (get_state, get_graph, ...) goes to the graph itself."""

    def __init__(self, app: Any, tracker: RunTracker):
        self.graph = app
        self.tracker = tracker

    def invoke(self, input: Any, config: Optional[RunnableConfig] = None, **kwargs: Any) -> Any:
        return self.tracker.invoke(self.graph, input, config, **kwargs)

    def stream(self, input: Any, config: Optional[RunnableConfig] = None, **kwargs: Any) -> Iterator[Any]:
        return self.tracker.stream(self.graph, input, config, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.graph, name)


def track_runs(app: Any, client: Optional[Sandboxes] = None, **kwargs: Any) -> TrackedGraph:
    """Shorthand for RunTracker(client, **kwargs).wrap(app)."""
    return RunTracker(client, **kwargs).wrap(app)
