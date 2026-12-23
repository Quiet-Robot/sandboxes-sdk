"""Live checks of the Python SDK, its E2B mode and the qr CLI against the real API.

Needs QR_API_KEY. Starts three small sandboxes and destroys them.
    python tests/live_test.py
"""

import os
import subprocess
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python", "src"))

from quietrobot_sandboxes import Sandboxes  # noqa: E402
from quietrobot_sandboxes.e2b import CommandExitException, Sandbox as E2B  # noqa: E402
from quietrobot_sandboxes.integrations import SandboxTools  # noqa: E402

failed = 0


def ok(name, cond, extra=""):
    global failed
    print(("ok   " if cond else "FAIL ") + name + (f" ({extra})" if extra else ""), flush=True)
    if not cond:
        failed += 1


qr = Sandboxes()
sbx = qr.create(timeout_sec=300, metadata={"purpose": "sdk-live-test"})
try:
    ok("create", sbx.status == "running", sbx.id)
    r = sbx.exec("echo hi; echo err >&2; exit 3")
    ok("exec", r["stdout"] == "hi\n" and r["stderr"] == "err\n" and r["exitCode"] == 3)
    seen = []
    r = sbx.exec("for i in 1 2 3; do echo $i; sleep 0.4; done", on_stdout=seen.append)
    ok("exec streams", "".join(seen) == "1\n2\n3\n", repr(seen))
    # An org with any approval rule holds interactive sessions for approval; don't wait for a person here.
    p = sbx.spawn("read x; echo got:$x", interactive=True, wait_for_approval=False)
    if p.execution.get("status") == "pending_approval":
        print("skip spawn + stdin (this org holds interactive sessions for approval)")
    else:
        p.send_stdin("abc\n")
        ok("spawn + stdin", "got:abc" in p.wait()["stdout"])
    c = sbx.run_code("import json\ny = [1, 2]\njson.dumps(y)")
    ok("run_code", c["results"] and c["results"][0]["text"] == "'[1, 2]'", repr(c)[:200])
    ok("run_code keeps state", sbx.run_code("len(y)")["results"][0]["text"] == "2")
    sbx.files.write("work/x.txt", "x")
    port = sbx.ports.expose(8001)
    ok("private port has share link", bool(port.get("shareUrl")) and port["access"] == "private")
    # Fork leaves a snapshot behind. Clear ones earlier test runs left, so the plan's snapshot cap isn't hit.
    for s in qr.snapshots():
        if (s.get("name") or "").startswith("fork of sbx_"):
            print(f"     deleting leftover snapshot {s['id']} ({s.get('name')})")
            qr.delete_snapshot(s["id"])
    fork = sbx.fork(1)
    try:
        ok("fork", len(fork["sandboxes"]) == 1, str(fork.get("errors")))
        for f in fork["sandboxes"]:
            ok("fork has files", f.files.read_text("work/x.txt") == "x")
            f.destroy()
    finally:
        if fork.get("snapshot"):
            qr.delete_snapshot(fork["snapshot"]["id"])
finally:
    sbx.destroy()

with E2B(timeout=120) as e:
    ok("e2b create", bool(e.sandbox_id))
    ok("e2b run", e.commands.run("echo $A", envs={"A": "b"}).stdout == "b\n")
    try:
        e.commands.run("exit 5")
        ok("e2b CommandExitException", False)
    except CommandExitException as err:
        ok("e2b CommandExitException", err.exit_code == 5)
    h = e.commands.run("echo bg", background=True)
    ok("e2b background", h.wait().stdout == "bg\n")
    e.files.write("h.txt", "hi")
    ok("e2b files", e.files.read("h.txt") == "hi" and e.files.exists("h.txt"))
    ex = e.run_code("2 ** 10")
    ok("e2b run_code", ex.text == "1024", repr(ex))

with SandboxTools(create={"timeout_sec": 120}) as tools:
    out = tools.run_command("python3 -c 'print(6*7)'")
    ok("tools run_command", '"stdout": "42\\n"' in out, out)
    ok("tools write/read", "Wrote" in tools.write_file("t.txt", "abc") and tools.read_file("t.txt") == "abc")

# qr CLI: run with upload and download
with tempfile.TemporaryDirectory() as d:
    src = os.path.join(d, "src")
    os.makedirs(src)
    with open(os.path.join(src, "main.py"), "w") as f:
        f.write("import os\nos.makedirs('out', exist_ok=True)\nopen('out/r.txt','w').write('done')\nprint('ran')\n")
    env = dict(os.environ, PYTHONPATH=os.path.join(os.path.dirname(__file__), "..", "python", "src"))
    cp = subprocess.run(
        [sys.executable, "-m", "quietrobot_sandboxes", "run", "--timeout", "120", "--upload", f"{src}:app",
         "--download", f"app/out:{os.path.join(d, 'out')}", "--", "python3", "main.py"],
        capture_output=True, text=True, env=env, timeout=300,
    )
    ok("qr run", cp.returncode == 0 and "ran" in cp.stdout, cp.stderr[-300:])
    got = open(os.path.join(d, "out", "r.txt")).read() if os.path.exists(os.path.join(d, "out", "r.txt")) else ""
    ok("qr run --download", got == "done")

print(f"{failed} failed" if failed else "all passed")
sys.exit(1 if failed else 0)
