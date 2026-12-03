"""Runs a command so it fits LangGraph's replay model.

When a graph resumes after an interrupt, LangGraph runs the interrupted node
again from the top. Each sandbox call here is a LangGraph task, so on that
replay the commands that already ran return their saved results instead of
running twice, and the command that was held is looked up, not sent again.
On a retry after an error, tasks run afresh.

A command a policy rule holds comes back as pending_approval. Then the node
raises a LangGraph interrupt that names it. The decision is made by a person
in Quiet Robot (the Approvals page, or the approval email), never by the
value the graph is resumed with: an API key can't approve, so the agent
can't approve itself. Resuming only means "look again".
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from langgraph.func import task
from langgraph.types import interrupt
from quietrobot_sandboxes import CommandDeniedError, Sandbox, Sandboxes

APPROVALS_URL = "https://quietrobot.ai/app/dashboard/approvals"

Json = Dict[str, Any]


@dataclass
class CommandResult:
    """A finished command."""

    stdout: str
    stderr: str
    exit_code: Optional[int]
    status: str
    execution_id: str
    #: Set when a person approved it: who, and when.
    approval: Optional[Json] = None

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    @classmethod
    def of(cls, e: Json) -> "CommandResult":
        return cls(
            stdout=e.get("stdout") or "",
            stderr=e.get("stderr") or "",
            exit_code=e.get("exitCode"),
            status=e["status"],
            execution_id=e["id"],
            approval=e.get("approval"),
        )


class CommandFailed(Exception):
    """Raised by run(..., check=True) when a command exits non-zero. Retried by sandbox_retry()."""

    def __init__(self, result: CommandResult, cmd: str):
        super().__init__(f"`{cmd}` exited {result.exit_code}: {(result.stderr or result.stdout)[-500:]}")
        self.result = result


def in_graph() -> bool:
    """True inside a running graph, where tasks and interrupts work."""
    try:
        from langgraph.config import get_config

        get_config()
        return True
    except RuntimeError:
        return False


def _call(t: Any, fn: Callable[..., Any], *args: Any) -> Any:
    """Runs fn as a LangGraph task inside a graph, or plainly outside one."""
    return t(*args).result() if in_graph() else fn(*args)


# -- the steps, each a task so a replay doesn't repeat it -------------------


def _submit(client: Sandboxes, sandbox_id: str, cmd: str, cwd: Optional[str], env: Optional[Dict[str, str]], timeout_ms: Optional[int]) -> Json:
    sbx = Sandbox(client, {"id": sandbox_id, "status": "running"})
    return sbx.exec(cmd, cwd=cwd, env=env, timeout_ms=timeout_ms, wait_for_approval=False)


def _check(client: Sandboxes, execution_id: str, wait_sec: float) -> Json:
    """The execution once it's decided and finished, or as it stands after wait_sec."""
    deadline = time.monotonic() + wait_sec
    delay = 1.0
    e = client.execution(execution_id)
    while e["status"] in ("pending_approval", "running"):
        if time.monotonic() > deadline and e["status"] == "pending_approval":
            break
        time.sleep(delay)
        delay = min(delay * 1.5, 5.0)
        e = client.execution(execution_id)
    return e


def _snapshot(client: Sandboxes, sandbox_id: str, name: str) -> Json:
    return Sandbox(client, {"id": sandbox_id, "status": "running"}).snapshot(name)


submit_task = task(name="quietrobot_exec")(_submit)
check_task = task(name="quietrobot_check")(_check)
snapshot_task = task(name="quietrobot_snapshot")(_snapshot)


def approval_request(e: Json, sandbox_id: str, where: str) -> Json:
    """What the graph's interrupt carries: enough for a UI to show and link to."""
    approval = e.get("approval") or {}
    return {
        "type": "quietrobot_approval",
        "execution_id": e["id"],
        "sandbox_id": sandbox_id,
        "command": e.get("cmd"),
        "reason": approval.get("reason"),
        "where": where,
        "approve_at": APPROVALS_URL,
        "message": f"`{e.get('cmd')}` is waiting for approval in Quiet Robot. Approve or deny it there, then resume the graph.",
    }


def run_governed(
    client: Sandboxes,
    sandbox_id: str,
    cmd: str,
    *,
    where: str,
    cwd: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    timeout_ms: Optional[int] = None,
    approval: str = "interrupt",
    approval_wait: float = 30.0,
    approval_timeout: float = 30 * 60,
) -> Json:
    """Runs a command and returns the finished execution.

    approval="interrupt" pauses the graph while a person decides (needs a
    checkpointer); "wait" blocks here until they do, up to approval_timeout.
    Raises CommandDeniedError if they deny it.
    """
    e = _call(submit_task, _submit, client, sandbox_id, cmd, cwd, env, timeout_ms)
    if e["status"] == "pending_approval":
        if approval == "wait" or not in_graph():
            e = client._settle(e, True, True, approval_timeout)
        else:
            while e["status"] == "pending_approval":
                # The resume value is ignored on purpose: only a person in Quiet Robot decides.
                interrupt(approval_request(e, sandbox_id, where))
                e = _call(check_task, _check, client, e["id"], approval_wait)
    if e["status"] == "denied":
        raise CommandDeniedError(e)
    return e
