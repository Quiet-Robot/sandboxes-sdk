# quietrobot-sandboxes (Python)

Python client and `qr` command-line tool for Quiet Robot Sandboxes: governed
sandboxes for AI agents. It needs Python 3.9 or newer and has no dependencies
beyond the standard library.

```sh
pip install quietrobot-sandboxes   # or: pipx install quietrobot-sandboxes, for just the qr command
export QR_API_KEY=qr_live_...      # create one at quietrobot.ai/app → API keys
```

## Library

```python
from quietrobot_sandboxes import Sandboxes, CommandDeniedError

qr = Sandboxes()  # reads QR_API_KEY, and QR_BASE_URL if set

with qr.create(egress={"mode": "allowlist", "allow": ["pypi.org"]}, timeout_sec=600) as sbx:
    sbx.files.write("hello.py", "print('hello')")  # paths are relative to /home/sandbox
    run = sbx.exec("python3 hello.py")
    print(run["exitCode"], run["stdout"])

    try:
        sbx.exec("curl https://example.com")  # waits if a policy rule holds it
    except CommandDeniedError as e:
        print("denied:", e)
# leaving the block destroys the sandbox
```

### Async

`AsyncSandboxes` has the same methods to `await`:

```python
import asyncio
from quietrobot_sandboxes import AsyncSandboxes

async def main():
    async with AsyncSandboxes() as qr:
        async with await qr.create() as sbx:
            run = await sbx.exec("python3 --version")
            print(run["stdout"])

asyncio.run(main())
```

### Commands

```python
sbx.exec("make test", cwd="work", env={"CI": "1"}, timeout_ms=120_000)

# Stream output while it runs (up to an hour)
sbx.exec("pip install -r requirements.txt", on_stdout=print, timeout_ms=600_000)

# Background: read output later, write to stdin, stop it
p = sbx.spawn("python3 -i", interactive=True)
p.send_stdin("print(1 + 1)\n")
for stream, data in p:
    print(stream, data)
    break
p.kill()
p.wait()

# An interactive shell on a pseudo-terminal
t = sbx.terminal(cols=120, rows=40)
t.send_stdin("ls\n")
t.resize(100, 30)
```

When a policy rule holds a command, the SDK waits for a person's decision.
Pass `wait_for_approval=False` to return at once, `approval_timeout` (seconds)
to cap the wait, or `on_pending` to be told when a command starts waiting.

### Code

A notebook-style Python kernel: variables persist between calls, the value of
the last line comes back, and matplotlib figures come back as base64 PNG. The
code is part of the command, so policy rules and the audit log see every cell.
A line that starts with `!`, such as `!pip install httpx`, runs in the shell, and
`await` works at the top level.

```python
sbx.run_code("import pandas as pd\ndf = pd.DataFrame({'a': [1, 2, 3]})")
cell = sbx.run_code("df.a.sum()")
print(cell["results"][0]["text"])  # 6
if cell["error"]:
    print(cell["error"]["traceback"])
sbx.restart_code()  # clears variables
sbx.run_code("df = None", context="second")  # a kernel of its own; create_code_context(cwd=...) picks its folder
```

### Files, ports and state

```python
sbx.files.write("data/in.csv", csv_text)
text = sbx.files.read_text("data/out.txt")
sbx.files.list("data")

sbx.spawn("python3 -m http.server 8000")
port = sbx.ports.expose(8000)           # private: port["shareUrl"] signs a browser in
sbx.ports.expose(3000, "public")        # anyone with the URL
sbx.ports.expose(5173, "public", expires_in="24h")  # stops answering in 24 hours
link = sbx.ports.link(8000, expires_in="1h")       # a private link that works for an hour
print(sbx.host(8000))                   # 8000-sbx-....quietrobot.dev

sbx.pause()                             # memory and processes kept, not billed
sbx.resume()
snap = sbx.snapshot("with-deps")
copies = sbx.fork(count=3)              # three copies of this machine, as it is now
big = sbx.resize(cpus=4, memory_mb=8192)  # running or paused: a copy at the new size, original destroyed; shared ports keep their addresses
# 409 busy while a command runs; stop_running=True stops a streamed one, such as a dev server, and goes ahead
sbx.rewind(snapshot_id=snap["id"])      # files back as they were in the snapshot
fresh = qr.create(snapshot_id=snap["id"])
```

A terminal in your own web page: make a token for one sandbox and use it in the page with
`@quietrobot/sandboxes/browser` (npm). The page never sees your API key.

```python
t = sbx.tokens.create(["terminal"], ["https://app.example.com"])   # t["token"] is shown this once
sbx.tokens.extend(t["id"], expires_in="1h")                         # the page keeps the token it has
sbx.tokens.revoke(t["id"])                                          # ends it and closes its terminals
```

A terminal is full use of the sandbox, so give each of your users a sandbox of their own. Needs a card on file.

SSH, with `scp`, `rsync`, `ssh -L` and editors that connect over it:

```python
print(sbx.ssh.create()["command"])                                  # ssh qr_ssh_...@... for an hour, shown this once
sbx.ssh.create(public_key=open("id_ed25519.pub").read(), expires_in="7d")   # or let your own key in
```

`sbx.ssh.list()` says who can connect; `sbx.ssh.revoke(id)` cuts their connections. Needs a card on file.

Many sandboxes at once:

```python
r = qr.create_many(20, name="worker", metadata={"batch": "tests-42"})
# worker-1 ... worker-20; r["failed"] has {"code", "message"} for each that didn't start
for sbx in r["sandboxes"]:
    sbx.exec("pytest -q")
qr.destroy_matching({"batch": "tests-42"})        # every one still running with that label
qr.destroy_many([s.id for s in r["sandboxes"]])   # or by id, up to 200 a call
```

`create_many` takes 1 to 100 and the keyword arguments `create` takes, except
`run`. Partial success is normal; when none start it raises the first failure.
The call counts as `count` creates against the per-minute create limit, all or
none: a 429 `rate_limited` starts nothing and has `retry_after`. It can take up
to about three minutes and waits up to 330 seconds, whatever the client's
`timeout`. `destroy_many` needs ids, `metadata=` or both, never neither: it
never destroys everything. Metadata alone takes 200 a call and answers
`"more": True` when others match; `destroy_matching` calls again until none
are left.

`timeout_sec=0` (or `sbx.set_timeout(0)`, `qr timeout <id> 0`) runs a sandbox with no time limit, until you
destroy or pause it: for agents, bots and dev servers that run for days. It needs a card on file; Free allows
sessions up to an hour.

Other calls: `qr.get(id)` / `qr.connect(id)`, `qr.list(status, metadata=..., limit=...)`,
`sbx.set_timeout(sec)`, `sbx.set_egress(...)`, `sbx.metrics(hours)`,
`sbx.sync_volumes()`, `sbx.executions()`, `sbx.audit()`, `qr.audit()`,
`qr.usage(days)`, `qr.ai_key_usage(days, key)` (what your own Claude and OpenAI keys were used for),
`qr.storage()`, `qr.policy()` (your organization's rules, read-only), `qr.outbound_check()`,
support requests (`qr.contact_support(message, topic=..., sandbox_id=...)`, `qr.support_requests()`,
`qr.support_request(id)`, `qr.reply_to_support(id, message)`),
`sbx.clone(count)` (running copies with memory and programs as they are this instant),
memory snapshots (`sbx.snapshot("ready", memory=True)`, then `qr.start_snapshot(snap["id"], 20)` within 7 days, also after
the original is gone),
disk snapshots (`sbx.snapshot("tools", disk=True)` saves the whole disk, system packages and `/opt` included, then
`qr.create(snapshot_id=snap["id"], cpus=4)` starts from it at any size, without `template` or `region`; kept until you
delete it, at most 20 per organization, and `disk_snapshots_unavailable` until it is on for your organization),
flow triggers (`qr.flows.triggers()`, `qr.flows.add_trigger(flow_id, "schedule", schedule={"every": "day", "hour": 9})`,
`update_trigger()`, `delete_trigger()`), GitHub Actions runner pools (`qr.github_runners.create(token, repository="owner/name")`
and `list`, `get`, `update`, `delete`, `rotate_secret`), `qr.snapshots()`, `qr.reservations()`, secrets
(`qr.secrets()`, `qr.set_secret()`, `qr.update_secret()` for a key's call
rules and budget; `secret_budgets=` on create for tighter per-run limits), volumes (`qr.volumes()`,
`qr.create_volume()`), webhooks (`qr.webhooks()`, `qr.create_webhook()` and
the rest), and `verify_webhook(secret, headers, body)` to check a webhook's
signature.

### Private network between sandboxes

Sandboxes that join the same private network connect to each other by name, over
TCP, with nothing open to the internet. Only the ports a sandbox lists answer.

```python
db = qr.create(template="postgres", private_network={"name": "shop", "host": "db", "ports": [5432]})
app = qr.create(private_network={"name": "shop"})
app.run("nc -z db.internal 5432 && echo reached")

db.set_private_network(ports=[])   # close it again
```

`qr.private_networks()` lists your networks and who is in them.

### Messages between sandboxes (channels)

```python
from quietrobot_sandboxes import Channels, Sandboxes

qr = Sandboxes()
worker = qr.create(channels=["jobs", "results"])
qr.channels.send("jobs", {"file": "report.py"})          # from your code
for m in qr.channels.listen("results"):                   # waits for each one
    print(m["body"])

# Inside the sandbox: no key, QR_CHANNELS_URL is set for you
ch = Channels.in_sandbox()
job = ch.take("jobs", wait=25, lease_sec=300)            # one worker per job
if job:
    ch.send("results", {"done": job["body"]})
    ch.ack("jobs", job["seq"])
```

`read(name, after=..., wait=...)` gives every reader every message; `take`
hands each one to one caller. Messages are any JSON up to 64 KB, kept 7 days.

Templates: `qr.create(template="code-interpreter")` (or `browser`, `desktop`,
`coding-agent`, `postgres`, `github-runner`, `browser-agent`, `ubuntu`) starts from one of ours. `ubuntu` is Ubuntu
24.04 LTS with what `base` has (`ubuntu:24.04` also works); the rest are Debian. `go`, `mcp-toolbox`, `reverse-engineering`,
`fullstack-js`, `rust`, `agent-frameworks` and `documents` are archived (December 2026) and answer with an error that names what to use instead. `qr.create_template("my-agent", dockerfile)` builds your own and waits
for it, on one of ours or any public Linux image (`FROM node:24`). For a private image, save its registry's login first:
`qr.add_registry("ghcr.io/acme", username, password)`. `image="ghcr.io/acme/app:1"` in place of the Dockerfile uses an image as it is. `files="./app"` is the folder `COPY` takes from,
`start={"cmd": "npm start", "port": 3000}` is what every new sandbox runs, and `cpus` and `memory_mb` are the size of a
sandbox that names none; also `qr.templates()`, `qr.template()`, `qr.rebuild_template()`,
`qr.update_template()`, `qr.delete_template()`, `qr.template_build()`.

Not sure what to allow? Start with an allow list, run your workload, and add the
hosts the audit log shows as blocked with `sbx.set_egress(allow=[...])`.
After the fact: `sbx.report()` /
`sbx.report_pdf()`, `qr.undo(execution_id)`, `sbx.image()`,
`sbx.set_spend_cap(dollars)`.

A paused persistent sandbox keeps its whole machine (memory, running programs,
everything on its disk) for a day on a paid plan, then its home folder.
`sbx.keep_machine(30 * 86400)` keeps it 30 days, `sbx.keep_machine(0)` until you
delete it.

Each client keeps one connection open per thread and reuses it, so only the
first call pays for connecting. `qr.close()` closes it. Requests honor
`HTTPS_PROXY` and `NO_PROXY`.

Errors raise `SandboxesError` with `.status`, `.code` and `.message`. A 429
from the rate limit also sets `.retry_after` in seconds.

## Loops and graphs

A graph is JSON: steps that run commands, edges that branch on pass (the default), fail or always
and may loop back. A run plays it on real sandboxes, saves a checkpoint after
each step that passes, and stops itself at a guard (loops, time, spend)
checked on the server. Simulate it first to see what it will cost.

```python
graph = {
    "name": "Fix until tests pass",
    "start": "test",
    "nodes": [
        {"id": "test", "kind": "run", "cmd": "python3 test.py", "passRate": 0.4},
        {"id": "fix", "kind": "run", "cmd": "./fix.sh"},
        {"id": "done", "kind": "end"},
    ],
    "edges": [
        {"from": "test", "to": "fix", "when": "fail"},
        {"from": "fix", "to": "test", "when": "always"},
        {"from": "test", "to": "done", "when": "pass"},
    ],
}
guards = {"maxLoops": 5, "timeSec": 300, "budgetUsd": 0.25}

forecast = qr.graphs.simulate(graph, guards=guards)["forecast"]
print(forecast["costUsd"]["p90"], forecast["worstCaseUsd"], forecast["worstCaseWhy"])

run = qr.runs.create(graph, guards=guards)
run = qr.runs.wait(run["id"], on_step=lambda s, r: print(s["node"], s["status"]))
print(run["status"], run["loops"], run["costUsd"])
```

Also `qr.runs.list(limit)`, `qr.runs.get(id)` and `qr.runs.cancel(id)`. For a
loop you play yourself, create the run with `mode="external"`, report each
step with `qr.runs.report_step(id, node, status, sandbox_id=...)`, stop when
the answer says `"stop": True`, and end it with `qr.runs.finish(id, "done")`.
From the command line:

```sh
qr graph simulate fix.json --budget 0.10       # or --recipe fix-until-pass, or --flow flw_123
qr run start fix.json --max-loops 3 --wait     # prints each step as it happens
qr run list
qr run show run_123
qr run cancel run_123
```

`qr run start|list|show|cancel` manage graph runs; `qr run -- CMD` still runs
a command in a new sandbox.

Besides `run`, a step's `kind` can be `code` (a script in `lang`: python, node
or bash), `model` (asks a model with your own key; with `"output":
"decision"` it picks one of `choices` and the run follows the edge whose
`when` is `choice:<label>`), `branch` (a yes or no check), `approval` (waits
for a person), `wait`, `fork` and `judge` (copy the sandbox into lanes, keep
the best) and `end`.

### Flows and recipes

A flow is a graph saved with its guards, from the Agent Playground's builder
or from here. It keeps versions, and you run it by id. A recipe is a
ready-made flow to start from.

```python
recipes = qr.recipes.list()                          # id, name, category, guards, graph
flow = qr.flows.create(recipe="fix-until-pass")      # or qr.flows.create(graph, guards=..., name=...)

qr.flows.update(flow["id"], guards={"maxLoops": 3})  # arguments left out keep their value
qr.flows.save_version(flow["id"], "Three loops")

forecast = qr.flows.simulate(flow["id"])["forecast"]
run = qr.flows.run(flow["id"])                       # same as qr.runs.create(flow=flow["id"])
run = qr.runs.wait(run["id"])
print(run["status"], run["flowVersion"])
```

Also `qr.flows.list()`, `qr.flows.get(id)`, `qr.flows.delete(id)`,
`qr.flows.runs(id, limit)`, `qr.recipes.get(id)`, and for versions
`qr.flows.versions(id)`, `qr.flows.version(id, n)` and
`qr.flows.restore(id, n)`. A flow may be a draft that can't run yet:
`"runnable"` is false and `"problem"` says why. `qr.runs.create` and
`qr.graphs.simulate` take `recipe="..."` or `flow="..."` in place of a graph;
`template="..."` and `qr.graphs.templates()` are the old names for recipes and
still work.

An agent is a flow with at least one agent step. `qr.agents.list()` gives
yours, each with a line on what it does, what it uses (memory, approvals,
skills, helpers, apps), its last run and `"memoryWaiting"`, the memory changes
waiting for a person. The Library is ready-made agents to copy:

```python
library = qr.agents.library()                        # id, name, purpose, category, needsKey
mine = qr.agents.use("research-assistant", name="Research")  # a new flow
qr.flows.run(mine["id"])
```

`qr.agents.library_agent(id)` gives one with its graph and guards. A Library
agent that is a recipe is copied from the recipe, so the flow keeps its id.

Flow JSON is `{"name", "graph", "guards", "layout"}`, the same document the
Playground's JSON editor shows:

```python
doc = qr.flows.export(flow["id"])                   # no ids or timestamps
check = qr.flows.validate(doc)                      # or flow="flw_..." or recipe="..."
if not check["valid"]:
    for p in check["problems"]:
        print(p["code"], p.get("path"), p["message"])
copy = qr.flows.import_flow(doc, name="Copy")       # here or in another organization
```

`validate` runs the same checks as a run (your plan's sandboxes at once, model
keys, the steps your Policies will likely hold) without saving or starting
anything; a flow that wouldn't run comes back `valid` False with its problems,
not as an error. `qr.flows.schema()` is the JSON Schema for editors.

Describe a flow in plain words and get one back, drafted with your own saved
Claude key (a few cents) and checked like any other. A Decide (`branch`) step
takes a plain-words `question` too ("the summary mentions pricing"; add
`"from": "test"` to answer it with that step's result, no AI), and an agent a
plain-words `doneIf`:

```python
d = qr.flows.draft("Every Monday, summarize last week's issues and ask me before posting it", save=True)
for i, s in enumerate(d["summary"], 1):
    print(i, s)                                     # one sentence per step
qr.flows.run(d["flowId"])
```

```sh
qr recipes list
qr agents library                              # ready-made agents; qr agents: yours
qr agents use research-assistant               # copy one into your flows
qr flows draft "every Monday, summarize last week's issues"   # a flow from plain words, saved
qr flows export flw_123 -o flow.json           # edit it, then
qr flows validate flow.json                    # exits 1 with the problems when it wouldn't run
qr flows update flw_123 flow.json              # save it back (or qr flows create flow.json for a new one)
qr flows create --recipe fix-until-pass        # or a graph file; prints the flow's id
qr flows list
qr flows get flw_123                           # --json for its whole graph
qr flows run flw_123 --max-loops 3 --wait      # prints each step as it happens
qr flows delete flw_123
```

## E2B-compatible mode

```python
from quietrobot_sandboxes.e2b import Sandbox   # instead of: from e2b import Sandbox

with Sandbox() as sbx:
    print(sbx.commands.run("echo hi").stdout)
    print(sbx.run_code("1 + 1").text)
```

`AsyncSandbox` is there too. `quietrobot_sandboxes.e2b_code_interpreter` and `quietrobot_sandboxes.e2b_desktop` stand
in for `e2b_code_interpreter` and `e2b_desktop`. What the layer covers and what it doesn't: [Switch from E2B](https://quietrobot.ai/docs/sandboxes/switch-from-e2b).

## Agent frameworks

`SandboxTools` gives an agent six tools on one sandbox, started on first use:
`run_command`, `run_code`, `read_file`, `write_file`, `list_files` and
`expose_port`.

```python
# OpenAI Agents SDK (pip install openai-agents)
from agents import Agent
from quietrobot_sandboxes.integrations.openai_agents import openai_agents_tools
agent = Agent(name="coder", tools=openai_agents_tools())

# LangChain (pip install langchain-core)
from quietrobot_sandboxes.integrations.langchain import langchain_tools
tools = langchain_tools()

# Anything else: plain functions with docstrings
from quietrobot_sandboxes.integrations import SandboxTools
with SandboxTools(create={"egress": {"mode": "allowlist", "allow": ["pypi.org"]}}) as box:
    fns = box.functions()
```

Pass your own `SandboxTools(...)` as the first argument to choose the
sandbox's settings, and call `.close()` (or use `with`) to destroy it.

## Command line

Install `qr` on its own with one command (no Python needed), or use the one this package installs:

```sh
curl -fsSL https://quietrobot.ai/install.sh | sh      # Linux and macOS
irm https://quietrobot.ai/install.ps1 | iex           # Windows PowerShell
npm install -g @quietrobot/cli                        # or from npm
```

```sh
qr login                                      # sign in with your browser; or qr login --with-key
qr whoami
qr secrets roll OPENAI_API_KEY                # paste the new key: it's tested, then swapped in
qr secrets test OPENAI_API_KEY                # exit 0 accepted, 1 refused, 3 can't be tested
qr secrets set STRIPE_KEY --allowed-host api.stripe.com
qr approvals                                  # commands waiting for a person
qr approvals approve exe_456 --wait           # opens it in the dashboard, waits for the decision
qr flows run flw_123 --wait && qr flows logs run_789
qr run --upload . --download out -- pytest -q            # start, copy in, run, copy out, destroy
qr create --egress allowlist --allow pypi.org --timeout 600   # prints the id
qr exec sbx_123 python3 -c "print(42)"
qr exec --background sbx_123 -- npm run dev              # prints the execution id
qr logs -f exe_456                                       # follow its output
qr shell sbx_123                                          # an interactive terminal
qr ssh sbx_123                                            # the same with your own ssh; -L 3000:localhost:3000 opens a port
qr ssh-access create sbx_123 --public-key ~/.ssh/id_ed25519.pub --expires 7d   # for scp, rsync and editors
echo "1 + 1" | qr code sbx_123                            # the notebook kernel (or a .py file)
qr cp ./src sbx_123:app && qr cp sbx_123:app/dist ./dist # files or whole folders
qr file-link sbx_123 report.pdf --expires 24h            # a link that downloads it with no key; --upload for the other way
qr expose sbx_123 8000                                    # prints the preview URL
qr link sbx_123 8000 --expires 1h                         # a private link that expires
qr pause sbx_123 && qr resume sbx_123
qr snapshot sbx_123 --name with-deps
qr snapshot sbx_123 --disk                                # the whole disk, once on for your organization; then qr create --snapshot dsk_123
qr fork sbx_123 --count 3
qr create --count 20 --name worker --meta batch=tests-42   # 20 at once; prints their ids
qr rm --meta batch=tests-42                               # every one still running with that label
qr resize sbx_123 --cpus 4 --memory-mb 8192 # running or paused; prints the new id (--stop-running stops a dev server first)
qr rewind sbx_123
qr ls --status running
qr metrics sbx_123
qr audit sbx_123
qr usage --days 7
qr ai-usage --days 30                         # what your own Claude/OpenAI keys paid for
qr templates                                  # ours and yours
qr build my-agent ./Dockerfile                # build your own template (waits)
qr registries add ghcr.io/acme --username me  # a login for private images (asks for the password)
qr build my-app --image ghcr.io/acme/app:1    # a template of an image as it is
qr build my-app Dockerfile --files . --start "npm start" --port 3000
qr build my-app e2b.Dockerfile --e2b          # a Dockerfile written for E2B
qr report sbx_123 --pdf report.pdf            # what the agent did
qr undo exe_456                               # files back to before that command
qr exec sbx_123 --preview -- rm -rf build     # what it would change, tried on a copy (Pro)
qr spend-cap sbx_123 5
qr keep-machine sbx_123 30d                   # a pause keeps memory and programs for 30 days (or: forever)
qr create --channel jobs --channel results     # programs inside use $QR_CHANNELS_URL, no key
qr channels send jobs '{"file": "a.py"}' --json-body
qr channels read results -f                    # print messages as they arrive
qr channels take jobs --lease 300 --wait 25    # inside a sandbox: no key needed
qr secrets                                    # stored keys: allowed hosts, rules, budgets, when rolled
qr secret-limits OPENAI_KEY --rule 'POST /v1/chat/completions' --per-run requests=200 --per-month requests=5000
qr create --secret OPENAI_KEY --secret-budget OPENAI_KEY:requests=100
qr rm sbx_123                                 # or several ids at once
```

`qr exec` and `qr run` exit with the command's exit code and wait when a
command needs approval (`--no-wait` returns at once). Add `--json` after any
command for machine-readable output, and `qr <command> --help` for its
options.

Standalone `qr` binaries for Linux, macOS and Windows, which need no Python,
are attached to each release.

Licensed under Apache 2.0.
