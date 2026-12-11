"""Tests against a stand-in API (langgraph/tests/fake_api.py), with the real SDKs.

    pip install -e 'managed-agents[test]' && pytest managed-agents/tests
"""

import os
import shutil
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import anyio
import pytest
from anthropic.lib.tools import ToolError
from quietrobot_sandboxes import Sandboxes

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "langgraph", "tests"))
from fake_api import FakeApi  # noqa: E402

from managed_agents_quietrobot import (  # noqa: E402
    QuietRobotWorker,
    SessionSandbox,
    close_session,
    quietrobot_toolset,
)
from managed_agents_quietrobot._tools import in_bash  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


@pytest.fixture
def api():
    a = FakeApi()
    yield a
    a.stop()


@pytest.fixture
def qr(api):
    return Sandboxes(api_key="qr_test", base_url=api.url)


def toolset(qr, session="sesn_1", **kw):
    box = SessionSandbox(qr, session, name="Claude: primes", agent_id="agent_1", template="python", **kw)
    return box, {t.name: t for t in quietrobot_toolset(box)}


def call(tool, **input):
    return anyio.run(tool.call, input)


def refused(tool, **input):
    with pytest.raises(ToolError) as e:
        call(tool, **input)
    return str(e.value)


def the_run(api):
    (run,) = api.runs.values()
    return run


def test_the_six_tools_have_claude_names(qr):
    _, tools = toolset(qr)
    assert sorted(tools) == ["bash", "edit", "glob", "grep", "read", "write"]
    assert tools["bash"].to_dict()["input_schema"]["properties"]["command"]


def test_bash_runs_in_a_tagged_sandbox_and_shows_in_the_playground(api, qr):
    box, t = toolset(qr)
    assert call(t["bash"], command="echo hi") == "hi\n"

    (s,) = api.sandboxes.values()
    assert s["template"] == "python"
    assert s["metadata"] == {"claude_session": "sesn_1", "claude_agent": "agent_1"}
    assert s["timeoutSec"] == 3600 and s["autoPauseSec"] == 300

    run = the_run(api)
    assert run["mode"] == "external" and run["metadata"]["claude_session"] == "sesn_1"
    assert run["graph"]["name"] == "Claude: primes"
    (step,) = run["steps"]
    assert step["node"] == "claude" and step["status"] == "running"
    assert step["message"] == "bash: echo hi" and step["sandboxId"] == s["id"]

    call(t["bash"], command="echo again")
    assert len(run["steps"]) == 1 and run["loops"] == 0, "every call updates the one step: no loops"
    assert run["steps"][0]["message"] == "bash: echo again"


@pytest.mark.skipif(not shutil.which("dash"), reason="needs dash, the /bin/sh sandboxes run commands with")
@pytest.mark.parametrize(
    "command, out, code",
    [
        ("[[ 1 == 1 ]] && a=(x y z) && echo ${#a[@]}", "3\n", 0),
        ("echo 'a' \"b\" `echo c` $(echo d) \\e ')'", "a b c d e )\n", 0),
        ("cat <<EOF\ninner $((1+1))\nEOF", "inner 2\n", 0),
        ("read x; echo got:$x", "got:piped\n", 0),
        ("exit 7", "", 7),
    ],
)
def test_commands_run_in_bash_under_sh_unchanged(command, out, code):
    wrapped = in_bash(command)
    assert command in wrapped, "the rules and the approver see the command as written"
    r = subprocess.run(["dash", "-c", wrapped], capture_output=True, text=True, input="piped\n")
    assert (r.stdout, r.returncode) == (out, code)


def test_a_failing_command_is_a_tool_error_with_its_exit_code(qr):
    _, t = toolset(qr)
    msg = refused(t["bash"], command="echo oops >&2; exit 3")
    assert "oops" in msg and "[exit code 3]" in msg


def test_a_lone_cd_moves_later_commands(qr):
    box, t = toolset(qr)
    call(t["bash"], command="mkdir -p work/deep")
    call(t["bash"], command="cd work")
    assert box.cwd == "/home/sandbox/work"
    assert call(t["bash"], command="pwd").strip().endswith("/work")
    call(t["bash"], command="cd deep && true")  # not lone: the shell after it is gone
    assert box.cwd == "/home/sandbox/work"
    call(t["bash"], restart=True)
    assert box.cwd == "/home/sandbox"


def test_write_read_and_edit_files(qr):
    _, t = toolset(qr)
    assert "wrote" in call(t["write"], file_path="src/app.py", content="a = 1\nb = 2\nc = 3\n")
    assert call(t["read"], file_path="/home/sandbox/src/app.py") == "a = 1\nb = 2\nc = 3\n"
    assert call(t["read"], file_path="~/src/app.py", view_range=[2, 3]) == "b = 2\nc = 3"
    assert call(t["read"], file_path="src/app.py", view_range=[2, -1]) == "b = 2\nc = 3\n"

    call(t["edit"], file_path="src/app.py", old_string="b = 2", new_string="b = 20")
    assert "b = 20" in call(t["read"], file_path="src/app.py")
    assert "appears 3 times" in refused(t["edit"], file_path="src/app.py", old_string=" = ", new_string="=")
    call(t["edit"], file_path="src/app.py", old_string=" = ", new_string="=", replace_all=True)
    assert call(t["read"], file_path="src/app.py") == "a=1\nb=20\nc=3\n"
    assert "not found" in refused(t["edit"], file_path="src/app.py", old_string="zzz", new_string="y")
    assert "no such file" in refused(t["read"], file_path="nope.txt")


def test_read_returns_images_as_image_blocks(qr):
    box, t = toolset(qr)
    box.sandbox().files.write("/home/sandbox/dot.png", PNG)
    (block,) = call(t["read"], file_path="dot.png")
    assert block["type"] == "image" and block["source"]["media_type"] == "image/png"


def test_glob_and_grep(qr):
    _, t = toolset(qr)
    call(t["write"], file_path="proj/a.py", content="needle = 1\n")
    call(t["write"], file_path="proj/sub/b.py", content="hay\n")
    found = call(t["glob"], pattern="**/*.py", path="proj")
    assert "a.py" in found and "sub/b.py" in found
    assert call(t["glob"], pattern="*.md", path="proj") == "no matches"
    assert "a.py:1:needle = 1" in call(t["grep"], pattern="need+le", path="proj")
    assert call(t["grep"], pattern="zzz", path="proj") == "no matches"


def test_glob_pattern_is_not_run_as_a_command(api, qr):
    _, t = toolset(qr)
    call(t["glob"], pattern="$(touch pwned)*")
    assert not any(os.path.exists(os.path.join(api.dir(s), "pwned")) for s in api.sandboxes)


def run_in_thread(fn):
    out = {}

    def go():
        try:
            out["value"] = fn()
        except Exception as e:  # noqa: BLE001
            out["error"] = e

    th = threading.Thread(target=go)
    th.start()
    return th, out


def wait_for(cond, timeout=5.0):
    until = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < until, "timed out"
        time.sleep(0.02)


def test_a_held_command_shows_waiting_then_runs_once_approved(api, qr):
    _, t = toolset(qr)
    th, out = run_in_thread(lambda: call(t["bash"], command="echo deploying"))
    wait_for(lambda: api.pending())
    wait_for(lambda: the_run(api)["steps"][0]["status"] == "waiting")
    assert "Waiting for a person to approve: bash: echo deploying" == the_run(api)["steps"][0]["message"]

    api.decide(api.pending()[0]["id"], approve=True)
    th.join(10)
    assert out == {"value": "deploying\n"}
    assert the_run(api)["steps"][0]["status"] == "running"


def test_a_denied_command_tells_claude_not_to_work_around_it(api, qr):
    _, t = toolset(qr)
    th, out = run_in_thread(lambda: call(t["bash"], command="./deploy.sh"))
    wait_for(lambda: api.pending())
    api.decide(api.pending()[0]["id"], approve=False)
    th.join(10)
    assert isinstance(out["error"], ToolError)
    assert "refused" in str(out["error"]) and "Don't work around it" in str(out["error"])


def test_once_the_run_is_stopped_tools_refuse(api, qr):
    _, t = toolset(qr)
    call(t["bash"], command="echo one")
    run = the_run(api)
    qr.request("POST", f"/runs/{run['id']}/cancel")
    ran = len(api.ran)

    msg = refused(t["bash"], command="echo two")
    assert msg.startswith("Quiet Robot stopped this run") and "Don't call any more tools" in msg
    assert "stopped this run" in refused(t["write"], file_path="x", content="y")
    assert len(api.ran) == ran, "nothing ran after the stop"


def test_closing_finishes_the_run_and_pauses_the_sandbox_and_the_next_message_finds_it(api, qr):
    box, t = toolset(qr)
    call(t["write"], file_path="notes.txt", content="kept")
    call(t["bash"], command="echo hi")
    for tool in t.values():  # the worker closes every tool when the work ends
        anyio.run(tool.aclose)

    run = the_run(api)
    assert run["status"] == "done"
    assert run["steps"][-1]["status"] == "ok" and run["steps"][-1]["message"] == "Done: 2 tool calls"
    assert run["steps"][-1]["output"] == "ok      write: notes.txt\nok      bash: echo hi"
    (s,) = api.sandboxes.values()
    assert s["status"] == "paused"

    # The session's next message: a new box (maybe another worker) finds the same sandbox.
    _, t2 = toolset(qr)
    assert call(t2["read"], file_path="notes.txt") == "kept"
    assert len(api.sandboxes) == 1 and len(api.runs) == 2, "same sandbox, a new run for the new work"


def test_without_the_playground_the_tools_still_run(api, qr):
    _, t = toolset(qr, playground=False)
    assert call(t["bash"], command="echo hi") == "hi\n"
    assert api.runs == {}


def test_close_session_deletes_the_sessions_sandbox(api, qr):
    _, t = toolset(qr, session="sesn_a")
    call(t["bash"], command="true")
    _, other = toolset(qr, session="sesn_b")
    call(other["bash"], command="true")

    (gone,) = close_session("sesn_a", qr)
    assert api.sandboxes[gone]["status"] == "destroyed"
    assert [s["metadata"]["claude_session"] for s in api.live()] == ["sesn_b"]


def test_the_worker_builds_a_toolset_per_session(api, qr):
    worker = QuietRobotWorker(environment_id="env_1", environment_key="sk-ant-oat01-test", sandboxes=qr, template="python")
    ctx = SimpleNamespace(session=SimpleNamespace(id="sesn_w", title=None, agent=SimpleNamespace(id="agent_9", name="Coder")))
    tools = {t.name: t for t in worker.tools_for(ctx)}
    assert call(tools["bash"], command="echo from-worker") == "from-worker\n"
    assert the_run(api)["graph"]["name"] == "Claude: Coder"
    assert worker.known == {"sesn_w": next(iter(api.sandboxes))}


def test_the_worker_needs_its_environment(monkeypatch, qr):
    monkeypatch.delenv("ANTHROPIC_ENVIRONMENT_ID", raising=False)
    monkeypatch.delenv("ANTHROPIC_ENVIRONMENT_KEY", raising=False)
    with pytest.raises(ValueError, match="ANTHROPIC_ENVIRONMENT_ID"):
        QuietRobotWorker(sandboxes=qr)


def test_the_step_output_logs_each_finished_call(api, qr):
    box, t = toolset(qr)
    call(t["bash"], command="echo one")
    refused(t["bash"], command="exit 4")
    refused(t["read"], file_path="x", view_range=[1])  # bad input: never reached the sandbox
    call(t["bash"], command="echo three")
    (step,) = the_run(api)["steps"]
    assert step["message"] == "bash: echo three", "the message is the call now running"
    assert step["output"] == "ok      bash: echo one\nfailed  bash: exit 4", "the output is the calls already finished"


def test_a_long_log_keeps_the_newest_calls(qr):
    box = SessionSandbox(qr, "sesn_log")
    for i in range(100):
        box.finish_call("ok", f"bash: echo {i} " + "x" * 40)
    out = box.output()
    assert len(out) <= 2000
    assert out.startswith("(") and "earlier calls not shown" in out.splitlines()[0]
    assert out.endswith("bash: echo 99 " + "x" * 40)


def test_concurrency_runs_that_many_workers_each_with_its_own_id(qr):
    w = QuietRobotWorker(environment_id="env_1", environment_key="sk-ant-oat01-test", sandboxes=qr, concurrency=3, worker_id="box")
    assert [x._worker_id for x in w.workers] == ["box-0", "box-1", "box-2"]
    assert w.worker is w.workers[0]
    with pytest.raises(ValueError):
        QuietRobotWorker(environment_id="env_1", environment_key="k", sandboxes=qr, concurrency=0)
