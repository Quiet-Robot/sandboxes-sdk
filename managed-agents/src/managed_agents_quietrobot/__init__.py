"""Claude Managed Agents with their tools run in Quiet Robot Sandboxes.

A self-hosted environment worker: Claude's bash, read, write, edit, glob and
grep run in a Quiet Robot sandbox (one per session, under your organization's
approval rules), and each burst of work shows as a run in the Agent Playground.
"""

__version__ = "0.1.0"

from ._session import RunStopped, SessionSandbox, close_session, playground_graph
from ._tools import quietrobot_toolset
from ._worker import QuietRobotWorker

__all__ = [
    "QuietRobotWorker",
    "quietrobot_toolset",
    "SessionSandbox",
    "close_session",
    "RunStopped",
    "playground_graph",
    "__version__",
]
