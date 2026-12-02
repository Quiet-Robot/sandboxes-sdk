"""OpenAI Agents SDK tools (pip install openai-agents).

    from agents import Agent
    from quietrobot_sandboxes.integrations.openai_agents import openai_agents_tools
    agent = Agent(name="coder", tools=openai_agents_tools())
"""

from __future__ import annotations

import functools
from typing import List, Optional

from .core import DESCRIPTIONS, SandboxTools


def openai_agents_tools(session: Optional[SandboxTools] = None, names: Optional[List[str]] = None) -> list:
    try:
        from agents import function_tool
    except ImportError as e:  # pragma: no cover
        raise ImportError("pip install openai-agents") from e
    session = session or SandboxTools()
    out = []
    for fn in session.functions(names):

        @functools.wraps(fn)
        def call(*a, _fn=fn, **k):
            return _fn(*a, **k)

        out.append(function_tool(call, name_override=fn.__name__, description_override=DESCRIPTIONS[fn.__name__]))
    return out
