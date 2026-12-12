# Claude Managed Agents on Quiet Robot

Run a [Claude Managed Agent](https://platform.claude.com/docs/en/managed-agents/overview)'s tools in Quiet Robot
sandboxes. Your approval rules hold risky commands for a person, and every task shows as a live run in the
Agent Playground.

```bash
pip install managed-agents-quietrobot
```

## How it works

```
Claude (Anthropic runs the agent: model, loop, history)
   │   "bash: pytest -q"
   ▼
QuietRobotWorker (your machine or server)
   │   runs the call through the Quiet Robot API
   ▼
A Quiet Robot sandbox, one per session  ───►  a live run in the Agent Playground
```

- The agent uses a **self-hosted environment**, so Anthropic sends its tool calls to your worker instead of
  running them itself.
- The worker runs Claude's `bash`, `read`, `write`, `edit`, `glob` and `grep` in the session's sandbox. Nothing
  runs on the worker's machine, and the worker's Anthropic key never enters the sandbox.
- The worker only calls out (to Anthropic and to Quiet Robot). Nothing needs to reach it.

## Quick start

You need a Quiet Robot API key (`QR_API_KEY`) and a Claude Console account. The [examples](examples/) are the
three steps, in order.

**1. Once: make an environment and an agent.** Run [`1_setup.py`](examples/1_setup.py). It prints two IDs. Then
open the environment in the Claude Console and generate an environment key.

```bash
export ANTHROPIC_ENVIRONMENT_ID=env_... CLAUDE_AGENT_ID=agent_...
export ANTHROPIC_ENVIRONMENT_KEY=sk-ant-oat01-...
```

**2. Run the worker.** This is all of [`2_worker.py`](examples/2_worker.py):

```python
import asyncio
from managed_agents_quietrobot import QuietRobotWorker

asyncio.run(QuietRobotWorker(template="python").run())
```

**3. Give Claude a task.** [`3_ask.py`](examples/3_ask.py) starts a session, sends the task and prints what
Claude says:

```bash
python examples/3_ask.py "Write a script that prints the first 20 primes, then run it"
```

Open **Agent Playground → Runs** to watch it work. When you're done with the session,
[`4_done.py`](examples/4_done.py) deletes its sandbox.

## What you see in the Playground

Each task, from your message until Claude stops, is one run named `Claude: <session title>` with one step,
**Claude**. The step says what Claude is doing right now:

| The step says | Meaning |
| --- | --- |
| `bash: pytest -q` | A tool call is running. |
| `Waiting for a person to approve: bash: git push` | A rule held the command. Decide on it in **Approvals**. |
| `Done: 12 tool calls` | The task finished. The sandbox is paused with its files. |

Open the step to see its **Output**: one line for each finished call, such as `ok      bash: pytest -q` or
`denied  bash: git push` (the newest 2,000 characters). The worker also logs each run's link.

## Approvals

A tool call can be checked twice before it runs:

1. **Claude's own check.** The agent in `1_setup.py` uses the `auto` permission policy, so Anthropic may pause
   a call and ask your app. `3_ask.py` asks you in the terminal.
2. **Your Quiet Robot rules.** A command that matches one of your organization's approval rules waits for a
   person in **Approvals**. Approved, it runs. Denied, or not decided within 30 minutes, it doesn't run, and
   Claude is told not to work around it.

Commands run in bash. Claude's command goes to Quiet Robot word for word inside a `bash -c` wrapper, so your
rules match it and an approver reads it as Claude wrote it.

## Limits

| Limit | What it caps | Set it |
| --- | --- | --- |
| Playground guards: `timeSec`, `budgetUsd` | Each task's time and sandbox spend. Default 30 minutes and $1. | `QuietRobotWorker(guards={"timeSec": 600, "budgetUsd": 0.5})` |
| Session budget | The model's spend for the whole session | `sessions.create(budget=...)`, as in `3_ask.py` |

When a guard stops a run, every later tool call in that task tells Claude to stop and say what is left.

## Sandboxes

- **One per session.** It starts on the session's first tool call, pauses when a task ends, and is found again
  (by its `claude_session` tag) on the next message, even by another worker. Files carry over.
- **Choose what it is:** `QuietRobotWorker(template="python", create={...})`. `create` takes any
  `Sandboxes.create` argument, for example `egress` (network rules) or `secrets`. A secret arrives in the
  sandbox as a stand-in value, so Claude can call an API without ever holding the key.
- **Delete it** with `close_session(session_id)`. A paused sandbox uses no CPU but keeps its files until then.

## Good to know

- **One task at a time per worker, by default.** `QuietRobotWorker(concurrency=4)` takes four at once, or run
  more workers.
- **Each `bash` call starts a new shell.** Variables don't carry over to the next call, but a command that is
  only `cd some/dir` does: later calls run there.
- **Web search and web fetch** run on Anthropic's servers, not in your sandbox. `1_setup.py` turns them off.
- **Async tools** are on in `3_ask.py`, so calls of different tools can run at the same time. This can add cost.
  Leave out `async_tools` to turn them off.
- **Self-hosted environments** don't take vault credentials or file and GitHub resources: use sandbox `secrets`
  and clone in the sandbox. Memory stores aren't carried into the sandbox, so don't attach them.
- **Billing:** Anthropic bills the model and the session. Quiet Robot bills the sandbox.

## Reference

`QuietRobotWorker(**options)`, with `.run()` (serve until stopped) and `.handle_item()` (one claimed task):

| Option | Default | |
| --- | --- | --- |
| `environment_id`, `environment_key` | `ANTHROPIC_ENVIRONMENT_ID`, `ANTHROPIC_ENVIRONMENT_KEY` | The self-hosted environment and its key. |
| `sandboxes` | `Sandboxes()`, which reads `QR_API_KEY` | The Quiet Robot client. |
| `template`, `create` | your account's default | What each session's sandbox is made with. |
| `guards` | `{"timeSec": 1800, "budgetUsd": 1.0}` | The Playground run's guards. |
| `playground` | `True` | `False` runs the tools without a Playground run. |
| `concurrency` | `1` | How many tasks the worker takes at once. |
| anything else | | Passed to Anthropic's `EnvironmentWorker`, such as `max_idle`. |

To build your own worker, `quietrobot_toolset(SessionSandbox(Sandboxes(), session_id))` returns the six tools
for Anthropic's `EnvironmentWorker(tools=...)`.

## Tests

```bash
pip install -e 'managed-agents[test]' && pytest managed-agents/tests   # a stand-in API, no keys
QR_API_KEY=... python managed-agents/tests/live_test.py                 # the real API: one small sandbox
```
