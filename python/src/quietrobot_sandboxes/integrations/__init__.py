"""Sandbox tools for agent frameworks.

    from quietrobot_sandboxes.integrations import SandboxTools
    tools = SandboxTools()                      # starts a sandbox on first use

    from quietrobot_sandboxes.integrations.langchain import langchain_tools
    from quietrobot_sandboxes.integrations.openai_agents import openai_agents_tools

Every tool goes through the sandbox's policy: a command a rule holds waits for
a person's approval, and one they deny comes back to the model as an error.
"""

from .core import SandboxTools

__all__ = ["SandboxTools"]
