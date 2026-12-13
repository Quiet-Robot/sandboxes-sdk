"""Step 1, once: make a self-hosted environment and an agent.

    pip install managed-agents-quietrobot
    ant auth login                  # or: export ANTHROPIC_API_KEY=...
    python 1_setup.py
"""

import anthropic

client = anthropic.Anthropic()

environment = client.beta.environments.create(name="quiet-robot", config={"type": "self_hosted"})

agent = client.beta.agents.create(
    name="Coder",
    model="claude-opus-5-5",
    system="You work in a Linux sandbox. Write and run code to finish the task, then answer briefly.",
    tools=[
        {
            "type": "agent_toolset_20260401",
            "default_config": {"permission_policy": {"type": "auto"}},
            # These two run on Anthropic's servers, not in your sandbox, so they're off.
            "configs": [{"name": "web_fetch", "enabled": False}, {"name": "web_search", "enabled": False}],
        }
    ],
)

print(f"export ANTHROPIC_ENVIRONMENT_ID={environment.id}")
print(f"export CLAUDE_AGENT_ID={agent.id}")
print("Then, in the Claude Console, open this environment and generate an environment key:")
print("export ANTHROPIC_ENVIRONMENT_KEY=sk-ant-oat01-...")
