"""LangChain tools (pip install langchain-core).

    from quietrobot_sandboxes.integrations.langchain import langchain_tools
    tools = langchain_tools()          # or langchain_tools(SandboxTools(create={...}))
    agent = create_agent(model, tools)
"""

from __future__ import annotations

from typing import List, Optional

from .core import DESCRIPTIONS, SandboxTools


def langchain_tools(session: Optional[SandboxTools] = None, names: Optional[List[str]] = None) -> list:
    try:
        from langchain_core.tools import StructuredTool
    except ImportError as e:  # pragma: no cover
        raise ImportError("pip install langchain-core") from e
    session = session or SandboxTools()
    return [
        StructuredTool.from_function(func=fn, name=fn.__name__, description=DESCRIPTIONS[fn.__name__])
        for fn in session.functions(names)
    ]
