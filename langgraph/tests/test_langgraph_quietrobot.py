"""Tests against a stand-in API (tests/fake_api.py), with the real SDK and real LangGraph.

    pip install -e 'langgraph[test]' && pytest langgraph/tests
"""

import os
import sys
from typing import Annotated, TypedDict

import pytest
from langchain_core.messages import AIMessage, AnyMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.types import Command
from quietrobot_sandboxes import Sandboxes

sys.path.insert(0, os.path.dirname(__file__))
from fake_api import FakeApi  # noqa: E402

from langgraph_quietrobot import (  # noqa: E402
    CommandDeniedError,
    CommandFailed,
    SandboxManager,
    sandbox_node,
    sandbox_retry,
    sandbox_tools,
)


class S(TypedDict, total=False):
    out: str
    log: str


@pytest.fixture
def api():
    a = FakeApi()
    yield a
    a.stop()


@pytest.fixture
def mgr(api):
    return SandboxManager(Sandboxes(api_key="qr_test", base_url=api.url), template="python")


def cfg(thread="t1"):
    return {"configurable": {"thread_id": thread}}


def one_node_graph(fn, mgr, saver=None, **kw):
    g = StateGraph(S)
    g.add_node("work", sandbox_node(fn, manager=mgr, **kw), retry_policy=sandbox_retry(initial_interval=0.01))
    g.add_edge(START, "work")
    g.add_edge("work", END)
    return g.compile(checkpointer=saver or InMemorySaver())


def test_node_gets_its_own_sandbox_and_destroys_it(api, mgr):
    def work(state, sbx):
        sbx.write_file("hello.txt", "hi there")
        return {"out": sbx.run("cat hello.txt").stdout}

    app = one_node_graph(work, mgr)
    assert app.invoke({}, cfg())["out"] == "hi there"
    (s,) = api.sandboxes.values()
    assert s["template"] == "python"
    assert s["metadata"] == {"langgraph_key": "t1:work", "langgraph_thread": "t1"}
    assert s["autoPauseSec"] == 300 and s["timeoutSec"] == 3600
    assert s["status"] == "destroyed"
    assert api.snapshots == {}, "the before-node snapshot is deleted on success"


def test_held_command_interrupts_then_resumes_without_rerunning(api, mgr):
    def work(state, sbx):
        sbx.run("echo built >> log")
        r = sbx.run("echo deploying; ./deploy.sh 2>/dev/null || echo deployed")
        return {"out": r.stdout, "log": sbx.read_file("log")}

    app = one_node_graph(work, mgr, approval_wait=0.2)
    r = app.invoke({}, cfg())
    (intr,) = r["__interrupt__"]
    assert intr.value["type"] == "quietrobot_approval"
    assert "deploy" in intr.value["command"] and intr.value["where"] == "work"
    assert intr.value["approve_at"].startswith("https://quietrobot.ai/app/")

    # Resuming before anyone decides just pauses again: the resume value can't approve.
    r = app.invoke(Command(resume="approve it"), cfg())
    assert r["__interrupt__"][0].value["execution_id"] == intr.value["execution_id"]
    assert len(api.pending()) == 1, "the held command was not sent twice"

    api.decide(intr.value["execution_id"], approve=True)
    r = app.invoke(Command(resume=True), cfg())
    assert r["out"] == "deploying\ndeployed\n"
    assert r["log"] == "built\n", "the first command ran once, not again on each resume"
    assert [c for _, c in api.ran].count("echo built >> log") == 1


def test_denied_command_fails_the_node_and_is_not_retried(api, mgr):
    def work(state, sbx):
        sbx.run("deploy now")
        return {"out": "unreachable"}

    app = one_node_graph(work, mgr, approval_wait=0.1)
    intr = app.invoke({}, cfg())["__interrupt__"][0]
    api.decide(intr.value["execution_id"], approve=False)
    with pytest.raises(CommandDeniedError, match="person@example.com: not today"):
        app.invoke(Command(resume=True), cfg())
    assert len([e for e in api.executions.values() if "deploy" in e["cmd"]]) == 1


def test_failure_rewinds_files_and_the_retry_starts_clean(api, mgr):
    attempts = []

    def work(state, sbx):
        seen = sbx.run("ls").stdout.split()
        attempts.append(seen)
        sbx.run("echo half-done > partial.txt")
        if len(attempts) == 1:
            sbx.run("exit 3", check=True)
        return {"out": "ok"}

    app = one_node_graph(work, mgr, after="keep")
    assert app.invoke({}, cfg())["out"] == "ok"
    assert attempts == [[], []], "the retry did not see the first attempt's file"
    assert api.snapshots == {}


def test_command_failed_carries_the_result(api, mgr):
    def work(state, sbx):
        sbx.run("echo nope >&2; exit 2", check=True)

    app = one_node_graph(work, mgr)
    with pytest.raises(CommandFailed, match="exited 2: nope"):
        app.invoke({}, cfg())


def test_shared_sandbox_carries_files_between_nodes(api, mgr):
    def make(state, sbx):
        sbx.run("echo 41 > n")
        return {}

    def use(state, sbx):
        return {"out": sbx.run("echo $(( $(cat n) + 1 ))").stdout.strip()}

    g = StateGraph(S)
    g.add_node("make", sandbox_node(make, manager=mgr, share="ws"))
    g.add_node("use", sandbox_node(use, manager=mgr, share="ws"))
    g.add_edge(START, "make")
    g.add_edge("make", "use")
    g.add_edge("use", END)
    app = g.compile(checkpointer=InMemorySaver())
    assert app.invoke({}, cfg())["out"] == "42"
    assert len(api.sandboxes) == 1 and len(api.live()) == 1, "shared sandboxes are kept"
    assert mgr.close("t1") == 1 and api.live() == []


def test_threads_get_separate_sandboxes(api, mgr):
    def work(state, sbx):
        return {"out": sbx.id}

    app = one_node_graph(work, mgr)
    assert app.invoke({}, cfg("a"))["out"] != app.invoke({}, cfg("b"))["out"]


def test_resume_in_a_new_process_finds_the_same_sandbox(api):
    saver = InMemorySaver()

    def work(state, sbx):
        sbx.run("echo state > f")
        sbx.run("deploy")
        return {"out": sbx.read_file("f") + sbx.id}

    first = SandboxManager(Sandboxes(api_key="k", base_url=api.url))
    intr = one_node_graph(work, first, saver, approval_wait=0.1).invoke({}, cfg())["__interrupt__"][0]
    api.decide(intr.value["execution_id"])
    second = SandboxManager(Sandboxes(api_key="k", base_url=api.url))  # empty cache, as after a restart
    r = one_node_graph(work, second, saver, approval_wait=0.1).invoke(Command(resume=True), cfg())
    assert r["out"] == "state\n" + intr.value["sandbox_id"]
    assert len(api.sandboxes) == 1


def test_wait_mode_blocks_instead_of_interrupting(api, mgr):
    import threading

    def approve_soon():
        import time

        for _ in range(100):
            if api.pending():
                api.decide(api.pending()[0]["id"])
                return
            time.sleep(0.05)

    threading.Thread(target=approve_soon).start()

    def work(state, sbx):
        return {"out": sbx.run("echo deploy").stdout}

    app = one_node_graph(work, mgr, approval="wait")
    assert app.invoke({}, cfg())["out"] == "deploy\n"


# -- tools -------------------------------------------------------------------


class M(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


def tool_graph(tools):
    g = StateGraph(M)
    g.add_node("tools", ToolNode(tools))
    g.add_edge(START, "tools")
    g.add_edge("tools", END)
    return g.compile(checkpointer=InMemorySaver())


def call(name, args, id="c1"):
    return {"messages": [AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": id}])]}


def test_tools_share_one_sandbox_per_thread(api, mgr):
    app = tool_graph(sandbox_tools(manager=mgr))
    app.invoke(call("write_file", {"path": "a.py", "content": "print(6 * 7)"}), cfg())
    r = app.invoke(call("run_command", {"command": "python3 a.py"}, "c2"), cfg())
    assert '"stdout": "42\\n"' in r["messages"][-1].content
    r = app.invoke(call("list_files", {}, "c3"), cfg())
    assert "a.py" in r["messages"][-1].content
    assert len(api.sandboxes) == 1
    assert next(iter(api.sandboxes.values()))["metadata"]["langgraph_key"] == "t1:tools"


def test_tool_held_command_interrupts_and_denial_goes_back_to_the_model(api, mgr):
    app = tool_graph(sandbox_tools(manager=mgr, approval_wait=0.1))
    r = app.invoke(call("run_command", {"command": "deploy --prod"}), cfg())
    intr = r["__interrupt__"][0]
    assert intr.value["where"] == "tools"
    api.decide(intr.value["execution_id"], approve=False)
    r = app.invoke(Command(resume=True), cfg())
    msg = r["messages"][-1].content
    assert msg.startswith("Denied: Command denied by person@example.com") and "Do not retry" in msg


def test_tool_names_are_checked(mgr):
    with pytest.raises(ValueError, match="Unknown tools: rm_rf"):
        sandbox_tools(manager=mgr, names=["run_command", "rm_rf"])


def test_retry_policy_skips_denials():
    from quietrobot_sandboxes import SandboxesError

    p = sandbox_retry()
    assert p.retry_on(CommandDeniedError({"approval": {}})) is False
    assert p.retry_on(SandboxesError(400, "bad", "bad")) is False
    assert p.retry_on(SandboxesError(503, "busy", "busy")) is True
    assert p.retry_on(CommandFailed.__new__(CommandFailed)) is True


def test_ship_example_runs_end_to_end(api, monkeypatch, capsys):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "examples"))
    import ship_with_approval as ex

    monkeypatch.setenv("QR_API_KEY", "qr_test")
    monkeypatch.setenv("QR_BASE_URL", api.url)
    monkeypatch.setattr("builtins.input", lambda _: api.decide(api.pending()[0]["id"]))
    ex.main()
    out = capsys.readouterr().out
    assert "Held for approval: sh deploy.sh" in out
    assert "Tests: OK" in out
    assert "ready to ship (approved by person@example.com)" in out
    assert api.live() == [], "the example cleans up its sandboxes"


# -- runs on the dashboard ----------------------------------------------------

from langgraph_quietrobot import RunStopped, RunTracker, graph_of, track_runs  # noqa: E402


class L(TypedDict, total=False):
    tries: int
    out: str


def loop_graph(mgr, saver=None, fail_until=2, **node_kw):
    """write -> test -> (fail) fix -> test ... -> (pass) END, with test and fix in sandboxes."""

    def test(state, sbx):
        tries = state.get("tries", 0) + 1
        r = sbx.run(f"test {tries} -gt {fail_until} && echo pass || echo fail")
        return {"tries": tries, "out": r.stdout.strip()}

    def fix(state, sbx):
        sbx.run("echo fixing >> log")
        return {}

    g = StateGraph(L)
    g.add_node("test", sandbox_node(test, manager=mgr, share="ws", **node_kw))
    g.add_node("fix", sandbox_node(fix, manager=mgr, share="ws", **node_kw))
    g.add_edge(START, "test")
    g.add_conditional_edges("test", lambda s: END if s["out"] == "pass" else "fix", ["fix", END])
    g.add_edge("fix", "test")
    return g.compile(checkpointer=saver or InMemorySaver())


def test_graph_of_draws_nodes_and_edges(mgr):
    g = graph_of(loop_graph(mgr), "Fix loop")
    assert g["name"] == "Fix loop" and g["start"] == "test"
    assert g["nodes"] == [
        {"id": "test", "kind": "run", "label": "test"},
        {"id": "fix", "kind": "run", "label": "fix"},
        {"id": "__end__", "kind": "end", "label": "End"},
    ]
    assert sorted((e["from"], e["to"]) for e in g["edges"]) == [("fix", "test"), ("test", "__end__"), ("test", "fix")]
    assert all("cmd" not in n for n in g["nodes"])
    assert all(e["when"] == "always" for e in g["edges"])


def test_untracked_graph_reports_nothing(api, mgr):
    assert loop_graph(mgr).invoke({}, cfg())["out"] == "pass"
    assert api.runs == {} and not [c for c in api.calls if c[1].startswith("/runs")]


def test_tracked_graph_reports_each_node_and_finishes_done(api, mgr):
    app = RunTracker(mgr.client, guards={"maxLoops": 5}, name="Fix loop").wrap(loop_graph(mgr))
    assert app.invoke({}, cfg("t9"))["out"] == "pass"
    (run,) = api.runs.values()
    assert run["mode"] == "external" and run["name"] == "Fix loop" and run["status"] == "done"
    assert run["metadata"] == {"langgraph_thread": "t9"} and run["guards"]["maxLoops"] == 5
    assert [(s["node"], s["status"]) for s in run["steps"]] == [
        ("test", "ok"), ("fix", "ok"), ("test", "ok"), ("fix", "ok"), ("test", "ok"),
    ]
    assert run["loops"] == 3
    sid = next(iter(api.sandboxes))
    assert all(s["sandboxId"] == sid and s["snapshotId"].startswith("snp_") and s["startedAt"] and s["finishedAt"] for s in run["steps"])
    assert app.get_state(cfg("t9")).values["out"] == "pass", "other calls go to the graph"


def test_a_guard_stops_the_loop(api, mgr):
    app = track_runs(loop_graph(mgr, fail_until=99), mgr.client, guards={"maxLoops": 2})
    with pytest.raises(RunStopped, match="loop guard") as err:
        app.invoke({}, cfg())
    # test, fix, test (loop 1), fix (loop 2: the guard)
    assert err.value.node == "fix"
    (run,) = api.runs.values()
    assert run["status"] == "stopped", "the server stopped it; the tracker doesn't mark it failed"
    assert [s["node"] for s in run["steps"]] == ["test", "fix", "test", "fix"]
    assert [c for _, c in api.ran].count("echo fixing >> log") == 1, "the step the guard stopped did not run"
    assert api.snapshots == {}, "the stopped step's snapshot is cleaned up"


def test_a_failing_node_reports_fail_and_the_run_fails(api, mgr):
    def work(state, sbx):
        sbx.run("echo nope >&2; exit 2", check=True)

    app = RunTracker(mgr.client).wrap(one_node_graph(work, mgr))
    with pytest.raises(CommandFailed):
        app.invoke({}, cfg())
    (run,) = api.runs.values()
    assert run["status"] == "failed" and "CommandFailed" in run["error"]
    # sandbox_retry ran it 3 times: each attempt is a step (two loops back to it)
    assert [(s["node"], s["status"]) for s in run["steps"]] == [("work", "fail")] * 3
    assert "exited 2: nope" in run["steps"][0]["message"]


def test_an_interrupted_graph_keeps_its_run_and_resumes_into_it(api, mgr):
    saver = InMemorySaver()

    def work(state, sbx):
        sbx.run("echo built")
        return {"out": sbx.run("deploy").stdout}

    tracker = RunTracker(mgr.client)
    app = tracker.wrap(one_node_graph(work, mgr, saver, approval_wait=0.1))
    intr = app.invoke({}, cfg())["__interrupt__"][0]
    (run,) = api.runs.values()
    assert run["status"] == "running"
    assert [(s["node"], s["status"]) for s in run["steps"]] == [("work", "waiting")]
    api.decide(intr.value["execution_id"])

    # A new process: a new tracker finds the open run by its thread tag.
    again = RunTracker(Sandboxes(api_key="k", base_url=api.url)).wrap(one_node_graph(work, mgr, saver, approval_wait=0.1))
    again.invoke(Command(resume=True), cfg())
    assert len(api.runs) == 1
    assert run["status"] == "done"
    assert [(s["node"], s["status"]) for s in run["steps"]] == [("work", "ok")], "the start was not reported twice"


def test_stream_is_tracked_too(api, mgr):
    app = RunTracker(mgr.client).wrap(loop_graph(mgr, fail_until=0))
    chunks = list(app.stream({}, cfg()))
    assert chunks and next(iter(api.runs.values()))["status"] == "done"


def test_retry_policy_never_retries_a_stopped_run():
    assert sandbox_retry().retry_on(RunStopped("run_1", "the loop guard")) is False
