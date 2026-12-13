"""Step 3: give Claude a task and watch it work.

    export CLAUDE_AGENT_ID=agent_... ANTHROPIC_ENVIRONMENT_ID=env_...
    python 3_ask.py "Write a script that prints the first 20 primes, then run it"
"""

import os
import sys

import anthropic

client = anthropic.Anthropic()
task = " ".join(sys.argv[1:]) or "Write a script that prints the first 20 primes, then run it."

session = client.beta.sessions.create(
    agent=os.environ["CLAUDE_AGENT_ID"],
    environment_id=os.environ["ANTHROPIC_ENVIRONMENT_ID"],
    title=task[:60],
    async_tools={"type": "enabled"},
    budget={"type": "limit", "max_list_cost": {"amount": "200", "currency": "USD"}},  # stop model spend at $2.00
)
print(f"Session {session.id}\nPlayground: https://quietrobot.ai/app/dashboard/graphs/runs\n")

with client.beta.sessions.events.stream(session_id=session.id) as stream:
    client.beta.sessions.events.send(
        session_id=session.id,
        events=[{"type": "user.message", "content": [{"type": "text", "text": task}]}],
    )
    for event in stream:
        if event.type == "agent.message":
            print("".join(block.text for block in event.content if block.type == "text"))
        elif event.type == "agent.tool_use":
            print(f"  -> {event.name}")
            if event.evaluated_permission == "ask":  # Claude's own check wants a person: you
                ok = input(f"     Allow {event.name} {event.input}? [y/N] ").strip().lower() == "y"
                client.beta.sessions.events.send(
                    session_id=session.id,
                    events=[{"type": "user.tool_confirmation", "tool_use_id": event.id, "result": "allow" if ok else "deny"}],
                )
        elif event.type == "session.status_idle" and event.stop_reason.type != "requires_action":
            break
        elif event.type == "session.status_terminated":
            break
