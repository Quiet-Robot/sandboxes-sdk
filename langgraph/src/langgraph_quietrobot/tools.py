"""LangChain tools that run in a Quiet Robot sandbox, one sandbox per graph thread.

    from langgraph.prebuilt import ToolNode
    from langgraph_quietrobot import sandbox_tools

    tools = sandbox_tools(template="python")
    model = model.bind_tools(tools)
    builder.add_node("tools", ToolNode(tools))

A command a policy rule holds pauses the graph with an interrupt (needs a
checkpointer). Once a person decides in Quiet Robot, resume the graph; an
approved command's output goes to the model, a denied one comes back as a
message telling the model not to retry it.
"""

from __future__ import annotations

import json
from typing import List, Optional

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from quietrobot_sandboxes import CommandDeniedError, Sandboxes, SandboxesError

from ._approval import run_governed
from ._sandboxes import SandboxManager
from .node import default_manager, thread_of

MAX_OUTPUT = 20_000

DESCRIPTIONS = {
    "run_command": "Run a shell command in the sandbox (a Linux microVM, home folder /home/sandbox) and return its exit code, stdout and stderr. Commands the organization's rules hold wait for a person's approval.",
    "read_file": "Read a text file from the sandbox. Relative paths are in /home/sandbox.",
    "write_file": "Write a text file in the sandbox, creating it or replacing it. Relative paths are in /home/sandbox.",
    "list_files": "List a folder in the sandbox. Relative paths are in /home/sandbox.",
}

ALL = list(DESCRIPTIONS)


def _clip(s: Optional[str]) -> str:
    s = s or ""
    if len(s) <= MAX_OUTPUT:
        return s
    return s[: MAX_OUTPUT // 2] + f"\n...[{len(s) - MAX_OUTPUT} characters cut]...\n" + s[-MAX_OUTPUT // 2 :]


def sandbox_tools(
    *,
    template: Optional[str] = None,
    names: Optional[List[str]] = None,
    group: str = "tools",
    approval: str = "interrupt",
    approval_wait: float = 30.0,
    manager: Optional[SandboxManager] = None,
    client: Optional[Sandboxes] = None,
) -> List[BaseTool]:
    """run_command, read_file, write_file and list_files as LangChain tools.

    Each graph thread gets one sandbox for these tools, started on first use
    and found again when the graph resumes. group names that sandbox: two tool
    sets with different groups use different sandboxes. Destroy a thread's
    sandboxes with manager.close(thread_id).
    """
    names = names or ALL
    unknown = set(names) - set(ALL)
    if unknown:
        raise ValueError(f"Unknown tools: {', '.join(sorted(unknown))}")
    held = {}

    def mgr() -> SandboxManager:
        if "m" not in held:
            held["m"] = manager or (SandboxManager(client, template=template) if client else default_manager())
        return held["m"]

    def sandbox(config: Optional[RunnableConfig]):
        thread = thread_of(config)
        return mgr().get(f"{thread}:{group}", thread, template)

    def run_command(command: str, config: RunnableConfig, cwd: Optional[str] = None, timeout_seconds: Optional[int] = None) -> str:
        sbx = sandbox(config)
        try:
            e = run_governed(
                sbx._client,
                sbx.id,
                command,
                where=group,
                cwd=cwd,
                timeout_ms=int(timeout_seconds * 1000) if timeout_seconds else None,
                approval=approval,
                approval_wait=approval_wait,
            )
        except CommandDeniedError as err:
            return f"Denied: {err.message}. Do not retry this command; try another way or ask the user."
        except SandboxesError as err:
            return f"Error: {err.message}"
        return json.dumps({"exitCode": e.get("exitCode"), "status": e["status"], "stdout": _clip(e.get("stdout")), "stderr": _clip(e.get("stderr"))})

    def read_file(path: str, config: RunnableConfig) -> str:
        try:
            return _clip(sandbox(config).files.read_text(path))
        except SandboxesError as err:
            return f"Error: {err.message}"

    def write_file(path: str, content: str, config: RunnableConfig) -> str:
        try:
            r = sandbox(config).files.write(path, content)
        except SandboxesError as err:
            return f"Error: {err.message}"
        return f"Wrote {r.get('bytes')} bytes to {r.get('path')}"

    def list_files(config: RunnableConfig, path: Optional[str] = None) -> str:
        try:
            r = sandbox(config).files.list(path)
        except SandboxesError as err:
            return f"Error: {err.message}"
        return "\n".join(f"{e['type']}\t{e['size']}\t{e['path']}" for e in r["entries"]) or "(empty)"

    fns = {"run_command": run_command, "read_file": read_file, "write_file": write_file, "list_files": list_files}
    return [StructuredTool.from_function(func=fns[n], name=n, description=DESCRIPTIONS[n]) for n in names]
