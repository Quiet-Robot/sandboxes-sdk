"""LangGraph integration for Quiet Robot Sandboxes.

    from langgraph_quietrobot import sandbox_node, sandbox_retry, sandbox_tools

LangGraph decides which step runs next. Quiet Robot gives each step a
sandbox to run in, network rules, and approvals a person makes outside the
model: a held command pauses the graph until someone decides.
"""

__version__ = "0.1.0"

from quietrobot_sandboxes import CommandDeniedError

from ._approval import APPROVALS_URL, CommandFailed, CommandResult
from ._sandboxes import SandboxManager
from .node import NodeSandbox, sandbox_node, sandbox_retry
from .runs import RunStopped, RunTracker, TrackedGraph, graph_of, track_runs
from .tools import sandbox_tools

__all__ = [
    "sandbox_node",
    "sandbox_retry",
    "sandbox_tools",
    "NodeSandbox",
    "SandboxManager",
    "RunTracker",
    "TrackedGraph",
    "RunStopped",
    "track_runs",
    "graph_of",
    "CommandResult",
    "CommandFailed",
    "CommandDeniedError",
    "APPROVALS_URL",
    "__version__",
]
