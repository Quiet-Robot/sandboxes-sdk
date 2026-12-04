"""Live checks of langgraph-quietrobot against the real API.

Needs QR_API_KEY. Starts a few small sandboxes and destroys them.

    python langgraph/tests/live_test.py

To check approvals too, add an approval rule in the dashboard and set
QR_HOLD_CMD to a command it holds (for example QR_HOLD_CMD='echo deploy'
with a rule matching "deploy"). The script then waits for you to approve it.
"""

import os
import sys
import uuid
from typing import TypedDict

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command

from langgraph_quietrobot import SandboxManager, sandbox_node, sandbox_retry, sandbox_tools

failed = 0


def ok(name, cond, extra=""):
    global failed
    print(("ok   " if cond else "FAIL ") + name + (f" ({extra})" if extra else ""), flush=True)
    if not cond:
        failed += 1


class S(TypedDict, total=False):
    out: str
    seen: list


manager = SandboxManager(timeout_sec=600, create={"metadata": {"purpose": "langgraph-live-test"}})
thread = f"live-{uuid.uuid4().hex[:8]}"
cfg = {"configurable": {"thread_id": thread}}
attempts = []


def flaky(state, sbx):
    attempts.append(sbx.run("ls").stdout.split())
    sbx.write_file("partial.txt", "half done")
    if len(attempts) == 1:
        sbx.run("exit 4", check=True)
    return {"out": sbx.run("python3 -c 'print(6*7)'").stdout.strip(), "seen": attempts}


def held(state, sbx):
    r = sbx.run(os.environ["QR_HOLD_CMD"])
    return {"out": r.stdout.strip() + f" (approved by {(r.approval or {}).get('decidedBy')})"}


try:
    g = StateGraph(S)
    g.add_node("flaky", sandbox_node(flaky, manager=manager, after="keep"), retry_policy=sandbox_retry(initial_interval=0.5))
    g.add_edge(START, "flaky")
    g.add_edge("flaky", END)
    r = g.compile(checkpointer=InMemorySaver()).invoke({}, cfg)
    ok("node runs and a retry starts from rewound files", r["out"] == "42" and "partial.txt" not in r["seen"][1], repr(r["seen"]))

    tools = ToolNode(sandbox_tools(manager=manager))
    msg = AIMessage(content="", tool_calls=[{"name": "run_command", "args": {"command": "uname -s"}, "id": "c1"}])
    out = tools.invoke({"messages": [msg]}, cfg)
    ok("tools run in the thread's sandbox", "Linux" in out["messages"][-1].content)

    if os.environ.get("QR_HOLD_CMD"):
        g = StateGraph(S)
        g.add_node("held", sandbox_node(held, manager=manager))
        g.add_edge(START, "held")
        g.add_edge("held", END)
        app = g.compile(checkpointer=InMemorySaver())
        r = app.invoke({}, cfg)
        ok("a held command interrupts the graph", "__interrupt__" in r)
        while "__interrupt__" in r:
            ask = r["__interrupt__"][0].value
            input(f"Approve `{ask['command']}` at {ask['approve_at']}, then press Enter... ")
            r = app.invoke(Command(resume=True), cfg)
        ok("the graph resumes after approval", "approved by" in r["out"], r["out"])
    else:
        print("skip approvals (set QR_HOLD_CMD)")
finally:
    n = manager.close(thread)
    ok("close destroys the thread's sandboxes", n >= 1, f"{n} destroyed")

sys.exit(1 if failed else 0)
