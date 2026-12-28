"""Quiet Robot Sandboxes: governed sandboxes for AI agents."""

__version__ = "0.12.0"

from .aio import AsyncSandbox, AsyncSandboxes
from .docs import search_docs
from .humanize import AsyncHumanizer, Humanizer, humanize, mouse_path, scroll_plan, typing_plan
from .client import (
    Channels,
    Wallet,
    CommandDeniedError,
    Files,
    Flows,
    Graphs,
    Ports,
    Process,
    Recipes,
    Runs,
    Sandbox,
    Sandboxes,
    SandboxesError,
    Terminal,
    Tries,
    verify_webhook,
)

__all__ = [
    "AsyncHumanizer",
    "AsyncSandbox",
    "AsyncSandboxes",
    "Humanizer",
    "humanize",
    "mouse_path",
    "scroll_plan",
    "typing_plan",
    "Sandboxes",
    "Sandbox",
    "Files",
    "Graphs",
    "Channels",
    "Wallet",
    "Recipes",
    "Flows",
    "Runs",
    "Ports",
    "Process",
    "Terminal",
    "Tries",
    "SandboxesError",
    "CommandDeniedError",
    "verify_webhook",
    "search_docs",
    "__version__",
]
