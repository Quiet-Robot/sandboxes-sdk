# langgraph-quietrobot

Run LangGraph nodes and tools in [Quiet Robot Sandboxes](https://quietrobot.ai/sandboxes),
with approvals as graph interrupts.

LangGraph decides which step runs next. Quiet Robot gives each step a
Firecracker microVM to run in, network rules, and approvals a person makes
outside the model. When your rules hold a command, the graph pauses with an
interrupt and picks up once someone approves it in Quiet Robot. The agent
can't approve its own command: an API key can't approve anything, and the
value you resume the graph with only means "look again".

```sh
pip install langgraph-quietrobot
export QR_API_KEY=qr_live_...      # https://quietrobot.ai/app/dashboard/keys
```

## A sandbox per node

```python
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph_quietrobot import sandbox_node, sandbox_retry

def run_tests(state, sbx):
    sbx.write_file("app.py", state["code"])
    r = sbx.run("python3 -m pytest -q", check=True)
    return {"tests": r.stdout}

def deploy(state, sbx):
    r = sbx.run("./deploy.sh")      # a rule holds this: the graph pauses here
    return {"deployed": r.stdout}

g = StateGraph(State)
g.add_node("test", sandbox_node(run_tests, template="python"), retry_policy=sandbox_retry())
g.add_node("deploy", sandbox_node(deploy))
g.add_edge(START, "test"); g.add_edge("test", "deploy"); g.add_edge("deploy", END)
app = g.compile(checkpointer=InMemorySaver())
```

Your function gets the state and `sbx`, the node's sandbox:

| | |
| --- | --- |
| `sbx.run(cmd, cwd=, env=, timeout=, check=)` | Runs a shell command and returns `stdout`, `stderr`, `exit_code`, `approval`. `check=True` raises `CommandFailed` on a non-zero exit. |
| `sbx.read_file(path)`, `sbx.write_file(path, text)` | Files; relative paths are in `/home/sandbox`. |
| `sbx.sandbox` | The full SDK object (ports, egress, `run_code`, ...). |

`sandbox_node` options:

- `template`: `"python"`, `"browser"`, your own template, ...
- `share="workspace"`: nodes with the same name share one sandbox per
  thread, so files from one are there in the next. Without it each node gets
  its own.
- `after`: `"destroy"` when the node succeeds (the default for its own
  sandbox), `"pause"`, or `"keep"` (the default when shared).
- `rewind_on_error=True`: the node's files are snapshotted when it starts and
  put back if it raises, so a LangGraph retry starts clean. Snapshots cover
  the home folder.
- `approval`: `"interrupt"` (the default, needs a checkpointer) or `"wait"`
  to block inside the node until a person decides.

`sandbox_retry()` is a `RetryPolicy` that retries failures and
`CommandFailed`, but never a command a person denied.

## Approvals

```python
from langgraph.types import Command

config = {"configurable": {"thread_id": "deploy-42"}}
result = app.invoke({"code": code}, config)
while "__interrupt__" in result:
    ask = result["__interrupt__"][0].value
    # {"type": "quietrobot_approval", "command": "./deploy.sh", "reason": ...,
    #  "execution_id": ..., "sandbox_id": ..., "where": "deploy",
    #  "approve_at": "https://quietrobot.ai/app/dashboard/approvals", "message": ...}
    notify_someone(ask)
    ...                                       # later, once they've decided
    result = app.invoke(Command(resume=True), config)
```

What happens on resume:

- **Approved**: the command has run; `sbx.run` returns its output and the
  node carries on.
- **Denied**: `sbx.run` raises `CommandDeniedError` (a tool returns
  "Denied: ..." to the model instead).
- **Not decided yet**: the graph pauses again with the same request. The
  command is never sent twice.

When a graph resumes, LangGraph runs the interrupted node again from the
top. `sbx.run` is replay-safe: commands that already ran return their saved
results instead of running again. Calls through `sbx.sandbox` are not, so
keep those idempotent. Use a database-backed checkpointer in production so a
graph can wait hours for a decision and resume in another process; the
sandbox is found again by its tags.

## Tools for agents

```python
from langchain.agents import create_agent
from langgraph_quietrobot import sandbox_tools

agent = create_agent(model, tools=sandbox_tools(template="python"), checkpointer=saver)
```

`run_command`, `read_file`, `write_file` and `list_files`. Each thread gets
one sandbox for its tools, found again when the graph resumes. Held commands
interrupt the same way as in a node. Pass `names=[...]` for fewer tools, or
`group=` to give a second tool set its own sandbox.

## Loops and graphs on the dashboard

Wrap the compiled graph in a `RunTracker` to see each execution as a run on
the Quiet Robot dashboard, with server-side guards that stop a loop that runs
too long or spends too much. It is off unless you use one.

```python
from langgraph_quietrobot import RunStopped, RunTracker

tracker = RunTracker(guards={"maxLoops": 5, "timeSec": 600, "budgetUsd": 0.50})
app = tracker.wrap(g.compile(checkpointer=InMemorySaver()))

try:
    app.invoke({"code": code}, {"configurable": {"thread_id": "fix-42"}})
except RunStopped as stop:
    print("stopped:", stop.reason)        # e.g. the loop guard (5 loops)
```

When the graph starts, the tracker creates an external run whose graph is
your graph's nodes and edges. Each `sandbox_node` reports when it starts and
finishes, with its sandbox and the snapshot it took on entry; a node paused
at an approval shows as waiting. Going back to a node is one loop. Once a
guard is reached the server stops the run and the node raises `RunStopped`
(never retried by `sandbox_retry()`), which ends the graph. A graph that
completes finishes its run as done, one that raises as failed, and one paused
at an interrupt keeps it open: resuming with `Command(resume=...)`, even in
another process, carries on with the same run. `track_runs(app, guards=...)`
is the same in one call. Nodes that aren't sandbox nodes are drawn but not
reported.

## Cleaning up

Every sandbox is tagged with its thread. `SandboxManager.close(thread_id)`
destroys a thread's sandboxes:

```python
from langgraph_quietrobot import SandboxManager

manager = SandboxManager(template="python", create={"egress": {"mode": "allowlist", "allow": ["pypi.org"]}})
node = sandbox_node(run_tests, manager=manager)
tools = sandbox_tools(manager=manager)
...
manager.close("deploy-42")
```

Sandboxes this package starts pause after 5 idle minutes (paused time isn't
billed for CPU; any command wakes them) and end after an hour. Change that
with `SandboxManager(auto_pause_sec=..., timeout_sec=...)`.

## Examples

- [`examples/ship_with_approval.py`](examples/ship_with_approval.py): test in
  one sandbox, deploy from another, wait for a person before the deploy. No
  AI model needed.
- [`examples/agent_with_tools.py`](examples/agent_with_tools.py): an agent
  that writes and runs code in a sandbox.

## Tests

```sh
pip install -e python -e 'langgraph[test]'
pytest langgraph/tests
```

The tests run the real SDK and LangGraph against a stand-in for the API
(`tests/fake_api.py`). `tests/live_test.py` runs the same flow against the
real service with `QR_API_KEY`.

Python 3.10+, LangGraph 1.0+. Nodes and tools are sync; LangGraph runs them
in a thread when you call the graph with `ainvoke`.
