"""A graph node that runs in its own sandbox."""

from __future__ import annotations

import inspect
import uuid
from typing import Any, Callable, Dict, Optional

from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphBubbleUp
from langgraph.types import RetryPolicy, default_retry_on
from quietrobot_sandboxes import CommandDeniedError, Sandbox, Sandboxes, SandboxesError

from ._approval import CommandFailed, CommandResult, _call, _snapshot, run_governed, snapshot_task
from ._sandboxes import SandboxManager
from .runs import RunStopped, _now, _report, check, report, report_task, run_of

_default_manager: Optional[SandboxManager] = None


def default_manager() -> SandboxManager:
    """The manager used when none is passed. Reads QR_API_KEY on first use."""
    global _default_manager
    if _default_manager is None:
        _default_manager = SandboxManager()
    return _default_manager


def thread_of(config: Optional[RunnableConfig]) -> str:
    c = (config or {}).get("configurable") or {}
    tid = c.get("thread_id")
    return str(tid) if tid is not None else f"run-{uuid.uuid4().hex[:12]}"


class NodeSandbox:
    """The sandbox a node works in, handed to the node function.

    run() is safe to replay: when the graph resumes after an approval,
    commands that already ran aren't run again. Use .sandbox for anything
    else the SDK can do (ports, egress, run_code, ...); those calls are not
    replay-safe, so keep them idempotent or put them after the last approval.
    """

    def __init__(self, sandbox: Sandbox, where: str, approval: str, approval_wait: float):
        self.sandbox = sandbox
        self._where = where
        self._approval = approval
        self._approval_wait = approval_wait
        #: The snapshot taken when the node started, rewound to if it fails.
        self.snapshot_id: Optional[str] = None

    @property
    def id(self) -> str:
        return self.sandbox.id

    def run(
        self,
        cmd: str,
        *,
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
        check: bool = False,
    ) -> CommandResult:
        """Runs a shell command. If a policy rule holds it, the graph pauses until a
        person decides in Quiet Robot. Raises CommandDeniedError if they deny it, and
        CommandFailed on a non-zero exit when check=True."""
        e = run_governed(
            self.sandbox._client,
            self.sandbox.id,
            cmd,
            where=self._where,
            cwd=cwd,
            env=env,
            timeout_ms=int(timeout * 1000) if timeout else None,
            approval=self._approval,
            approval_wait=self._approval_wait,
        )
        r = CommandResult.of(e)
        if check and not r.ok:
            raise CommandFailed(r, cmd)
        return r

    def read_file(self, path: str) -> str:
        return self.sandbox.files.read_text(path)

    def write_file(self, path: str, content: str) -> None:
        self.sandbox.files.write(path, content)


def sandbox_node(
    fn: Callable[..., Any],
    *,
    template: Optional[str] = None,
    share: Optional[str] = None,
    after: Optional[str] = None,
    rewind_on_error: bool = True,
    approval: str = "interrupt",
    approval_wait: float = 30.0,
    manager: Optional[SandboxManager] = None,
    client: Optional[Sandboxes] = None,
    name: Optional[str] = None,
) -> Callable[[Any, RunnableConfig], Any]:
    """Wraps fn(state, sbx) (or fn(state, sbx, config)) as a graph node with its own sandbox.

    template: the sandbox template, such as "python" or "browser".
    share: nodes given the same share name use one sandbox per thread, so files
        made in one are there in the next. Without it, each node gets its own.
    after: what happens to the sandbox when the node succeeds: "destroy" (the
        default for a node's own sandbox), "pause" or "keep" (the default when shared).
    rewind_on_error: snapshot the sandbox's files when the node starts, and put
        them back if it raises, so a retry starts clean.
    approval: "interrupt" pauses the graph while a held command waits for a
        person (needs a checkpointer); "wait" blocks inside the node instead.
    """
    if after is None:
        after = "keep" if share else "destroy"
    if after not in ("destroy", "pause", "keep"):
        raise ValueError('after must be "destroy", "pause" or "keep"')
    if approval not in ("interrupt", "wait"):
        raise ValueError('approval must be "interrupt" or "wait"')
    wants_config = len(inspect.signature(fn).parameters) >= 3
    held: Dict[str, SandboxManager] = {}

    def get_manager() -> SandboxManager:
        if "m" not in held:
            held["m"] = manager or (SandboxManager(client, template=template) if client else default_manager())
        return held["m"]

    def node(state: Any, config: RunnableConfig) -> Any:
        mgr = get_manager()
        thread = thread_of(config)
        node_name = name or ((config or {}).get("metadata") or {}).get("langgraph_node") or fn.__name__
        key = f"{thread}:{share or node_name}"
        raw = mgr.get(key, thread, template)
        sbx = NodeSandbox(raw, where=node_name, approval=approval, approval_wait=approval_wait)
        cl = raw._client

        run_id = run_of(config)  # set only when a RunTracker runs the graph
        step: Dict[str, Any] = {"node": node_name, "label": node_name, "sandboxId": raw.id}

        if rewind_on_error:
            snap = _call(snapshot_task, _snapshot, cl, raw.id, f"langgraph {node_name}: before")
            sbx.snapshot_id = snap["id"]
            step["snapshotId"] = snap["id"]
        try:
            if run_id:
                started = _call(report_task, _report, cl, run_id, {**step, "status": "running", "startedAt": _now()})
                check(started, run_id, node_name)
            out = fn(state, sbx, config) if wants_config else fn(state, sbx)
        except GraphBubbleUp:
            if run_id:
                _quietly(report, cl, run_id, node_name, "waiting", sandboxId=raw.id, message="Waiting for a person to approve a command")
            raise  # an interrupt: the graph pauses, nothing failed
        except Exception as err:
            if sbx.snapshot_id:
                try:
                    raw.rewind(sbx.snapshot_id)
                    cl.delete_snapshot(sbx.snapshot_id)
                except SandboxesError:
                    pass
            if run_id and not isinstance(err, RunStopped):
                answer = _quietly(report, cl, run_id, node_name, "fail", sandboxId=raw.id, message=str(err)[:2000], finishedAt=_now())
                if answer and answer.get("stop"):
                    raise RunStopped(run_id, answer.get("reason"), node_name) from err
            raise
        if sbx.snapshot_id:
            try:
                cl.delete_snapshot(sbx.snapshot_id)
            except SandboxesError:
                pass
        try:
            if after == "destroy":
                raw.destroy()
                mgr.forget(key)
            elif after == "pause":
                raw.pause()
        except SandboxesError:
            pass
        if run_id:
            check(_quietly(report, cl, run_id, node_name, "ok", sandboxId=raw.id, finishedAt=_now()), run_id, node_name)
        return out

    # Not functools.wraps: LangGraph reads the signature to pass config, and fn's would hide it.
    node.__name__ = getattr(fn, "__name__", "sandbox_node")
    node.__doc__ = fn.__doc__
    return node


def _quietly(f: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """A report that must not hide the error the node is already raising."""
    try:
        return f(*args, **kwargs)
    except SandboxesError:
        return None


def sandbox_retry(max_attempts: int = 3, **kwargs: Any) -> RetryPolicy:
    """A RetryPolicy for sandbox nodes: retries failures and CommandFailed, but
    never a command a person denied, a run a guard stopped, or a request the API refused."""

    def retry_on(exc: Exception) -> bool:
        if isinstance(exc, (CommandDeniedError, RunStopped)):
            return False
        if isinstance(exc, SandboxesError):
            return exc.status >= 500 or exc.status in (408, 409, 429)
        if isinstance(exc, CommandFailed):
            return True
        return default_retry_on(exc)

    return RetryPolicy(max_attempts=max_attempts, retry_on=retry_on, **kwargs)
