"""An agent whose shell and file tools run in a Quiet Robot sandbox.

    pip install langgraph-quietrobot langchain
    pip install langchain-<provider>          # for the model you pick
    export QR_API_KEY=qr_live_... MODEL=<provider>:<model>
    python agent_with_tools.py "Write a script that prints the first 20 primes, then run it"

MODEL is any string LangChain's init_chat_model takes. The agent gets one
sandbox for the conversation. A command your rules hold pauses the agent
until a person approves or denies it in Quiet Robot; a denied command goes
back to the model as "Denied", so it can try another way.
"""

from __future__ import annotations

import os
import sys
import uuid

from langchain.agents import create_agent
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from langgraph_quietrobot import SandboxManager, sandbox_tools


def main() -> None:
    task = " ".join(sys.argv[1:]) or "Write a script that prints the first 20 primes, then run it."
    manager = SandboxManager(template="python")
    agent = create_agent(
        os.environ["MODEL"],
        tools=sandbox_tools(manager=manager),
        system_prompt="You work in a Linux sandbox. Use the tools to write and run code, then answer briefly.",
        checkpointer=InMemorySaver(),
    )
    config = {"configurable": {"thread_id": f"agent-{uuid.uuid4().hex[:8]}"}}
    try:
        result = agent.invoke({"messages": [{"role": "user", "content": task}]}, config)
        while "__interrupt__" in result:
            ask = result["__interrupt__"][0].value
            print(f"\nHeld for approval: {ask['command']}\n  {ask['approve_at']}")
            input("Press Enter once you've decided... ")
            result = agent.invoke(Command(resume=True), config)
        print(result["messages"][-1].content)
    finally:
        manager.close(config["configurable"]["thread_id"])


if __name__ == "__main__":
    main()
