"""Test in one sandbox, deploy from another, and wait for a person before the deploy.

No AI model needed: the graph is three plain steps, so you can watch the
sandbox and approval parts on their own.

    pip install langgraph-quietrobot
    export QR_API_KEY=qr_live_...
    python ship_with_approval.py

Before you run it, add an approval rule on the Policies page
(https://quietrobot.ai/app/dashboard/policy) that matches `deploy.sh`. The
deploy step then pauses the graph until you approve it on the Approvals page
or from the approval email.
"""

from __future__ import annotations

import uuid
from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from langgraph_quietrobot import SandboxManager, sandbox_node, sandbox_retry

APP = '''
def slug(title):
    return "-".join(title.lower().split())
'''

TEST = '''
import unittest
from app import slug

class T(unittest.TestCase):
    def test_slug(self):
        self.assertEqual(slug("Hello Quiet Robot"), "hello-quiet-robot")

unittest.main()
'''

DEPLOY = '''#!/bin/sh
# Stands in for a real deploy: packs the app and says where it would go.
tar czf release.tgz app.py && echo "release.tgz ($(wc -c < release.tgz) bytes) ready to ship"
'''


class State(TypedDict, total=False):
    tests: str
    release: str


def write_and_test(state: State, sbx) -> State:
    """Runs in its own Python sandbox. Rewound and retried if it fails."""
    sbx.write_file("app.py", APP)
    sbx.write_file("test_app.py", TEST)
    r = sbx.run("python3 test_app.py", check=True)
    return {"tests": r.stderr.strip().splitlines()[-1]}


def deploy(state: State, sbx) -> State:
    """Runs in a second sandbox. The approval rule holds deploy.sh until a person decides."""
    sbx.write_file("app.py", APP)
    sbx.write_file("deploy.sh", DEPLOY)
    r = sbx.run("sh deploy.sh", check=True)
    who = (r.approval or {}).get("decidedBy") or "your rules"
    return {"release": f"{r.stdout.strip()} (approved by {who})"}


def build(manager: SandboxManager):
    g = StateGraph(State)
    g.add_node("test", sandbox_node(write_and_test, template="python", manager=manager), retry_policy=sandbox_retry())
    g.add_node("deploy", sandbox_node(deploy, manager=manager))
    g.add_edge(START, "test")
    g.add_edge("test", "deploy")
    g.add_edge("deploy", END)
    # Interrupts need a checkpointer. Use a database-backed one in production,
    # so a graph can wait hours for an approval and resume in another process.
    return g.compile(checkpointer=InMemorySaver())


def main() -> None:
    manager = SandboxManager()
    app = build(manager)
    config = {"configurable": {"thread_id": f"ship-{uuid.uuid4().hex[:8]}"}}
    try:
        result = app.invoke({}, config)
        while "__interrupt__" in result:
            ask = result["__interrupt__"][0].value
            print(f"\nHeld for approval: {ask['command']}\n  {ask['message']}\n  {ask['approve_at']}")
            input("Press Enter once you've decided... ")
            result = app.invoke(Command(resume=True), config)
        print(f"\nTests: {result['tests']}\nDeploy: {result['release']}")
    finally:
        manager.close(config["configurable"]["thread_id"])


if __name__ == "__main__":
    main()
