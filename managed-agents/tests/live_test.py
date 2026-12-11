"""Live checks of managed-agents-quietrobot's tools against the real Quiet Robot API.

Needs QR_API_KEY (no Anthropic key: it calls the tools directly, as the worker
would). Starts one small sandbox, shows one run in the Agent Playground, and
deletes the sandbox at the end.

    python managed-agents/tests/live_test.py
"""

import sys
import uuid

import anyio
from anthropic.lib.tools import ToolError
from quietrobot_sandboxes import Sandboxes

from managed_agents_quietrobot import SessionSandbox, close_session, quietrobot_toolset

failed = 0


def ok(name, cond, extra=""):
    global failed
    print(("ok   " if cond else "FAIL ") + name + (f" ({extra})" if extra else ""), flush=True)
    failed += 0 if cond else 1


def call(tool, **input):
    try:
        return anyio.run(tool.call, input)
    except ToolError as e:
        return f"ToolError: {e}"


def main() -> int:
    qr = Sandboxes()
    session = f"sesn_live_{uuid.uuid4().hex[:8]}"
    box = SessionSandbox(qr, session, name="Claude: live test", guards={"timeSec": 300, "budgetUsd": 0.05})
    t = {tool.name: tool for tool in quietrobot_toolset(box)}
    try:
        ok("bash", call(t["bash"], command="echo hello") == "hello\n")
        ok("exit code", "[exit code 2]" in call(t["bash"], command="exit 2"))
        ok("bash, not sh", call(t["bash"], command="[[ 1 == 1 ]] && a=(x y) && echo ${#a[@]}") == "2\n")
        call(t["bash"], command="mkdir -p proj/sub")
        call(t["bash"], command="cd proj")
        ok("lone cd", call(t["bash"], command="pwd").strip() == "/home/sandbox/proj")
        ok("write", "wrote" in call(t["write"], file_path="proj/a.py", content="needle = 1\nx = 2\n"))
        call(t["write"], file_path="proj/sub/b.py", content="hay\n")
        ok("read", call(t["read"], file_path="proj/a.py") == "needle = 1\nx = 2\n")
        ok("read range", call(t["read"], file_path="proj/a.py", view_range=[2, 2]) == "x = 2")
        ok("edit", "edited" in call(t["edit"], file_path="proj/a.py", old_string="x = 2", new_string="x = 3"))
        found = call(t["glob"], pattern="**/*.py", path="proj")
        ok("glob", "/home/sandbox/proj/a.py" in found and "/home/sandbox/proj/sub/b.py" in found, found)
        ok("glob none", call(t["glob"], pattern="*.md", path="proj") == "no matches")
        hit = call(t["grep"], pattern="need+le", path="proj")
        ok("grep", "a.py:1:needle = 1" in hit, hit)
        ok("grep none", call(t["grep"], pattern="zzz", path="proj") == "no matches")
        ok("missing file", "no such file" in call(t["read"], file_path="nope.txt"))
        ok("run opened", bool(box.run_id), box.problem or "")
        if box.run_id:
            run = qr.request("GET", f"/runs/{box.run_id}")
            ok("one step, no loops", len(run["steps"]) == 1 and run.get("loops", 0) == 0, str(run.get("loops")))
    finally:
        anyio.run(t["bash"].aclose)
        if box.run_id:
            run = qr.request("GET", f"/runs/{box.run_id}")
            ok("run finished", run["status"] == "done", run["status"])
            out = run["steps"][-1].get("output") or ""
            ok("call log kept", out.splitlines()[0].startswith("ok      bash: echo hello") and "failed  bash: exit 2" in out, out[:120])
            print(f"     https://quietrobot.ai/app/dashboard/graphs/{box.run_id}")
        ok("cleaned up", len(close_session(session, qr)) == 1)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
