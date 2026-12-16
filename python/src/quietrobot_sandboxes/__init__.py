"""Quiet Robot Sandboxes: governed sandboxes for AI agents."""

__version__ = "0.5.1"

from .docs import search_docs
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
    verify_webhook,
)

__all__ = [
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
    "SandboxesError",
    "CommandDeniedError",
    "verify_webhook",
    "search_docs",
    "__version__",
]
