# @quietrobot/sandboxes

TypeScript client for Quiet Robot Sandboxes: governed sandboxes for AI agents.
It needs Node.js 20 or newer (or any runtime with `fetch`) and has no
dependencies.

```sh
npm install @quietrobot/sandboxes
export QR_API_KEY=qr_live_...  # create one at quietrobot.ai/app → API keys
```

```ts
import { Sandboxes, CommandDeniedError } from "@quietrobot/sandboxes";

const qr = new Sandboxes(); // reads QR_API_KEY, and QR_BASE_URL if set

const sbx = await qr.create({ egress: { mode: "allowlist", allow: ["pypi.org"] }, timeoutSec: 600 });
try {
  await sbx.files.write("hello.py", "print('hello')"); // paths are relative to /home/sandbox
  const run = await sbx.exec("python3 hello.py");
  console.log(run.exitCode, run.stdout);

  try {
    await sbx.exec("curl https://example.com"); // waits if a policy rule holds it
  } catch (e) {
    if (e instanceof CommandDeniedError) console.log("denied:", e.message);
    else throw e;
  }
} finally {
  await sbx.destroy();
}
```

## Commands

```ts
// Wait for it
const r = await sbx.exec("make test", { cwd: "work", env: { CI: "1" }, timeoutMs: 120_000 });

// Stream output while it runs (up to an hour)
await sbx.exec("npm install", { onStdout: (d) => process.stdout.write(d), onStderr: (d) => process.stderr.write(d), timeoutMs: 600_000 });

// Run in the background, read output later, write to stdin, stop it
const p = await sbx.spawn("python3 -i", { interactive: true });
await p.sendStdin("print(1 + 1)\n");
for await (const { stream, data } of p) { console.log(stream, data); break; }
await p.kill();
const done = await p.wait();

// An interactive shell on a pseudo-terminal
const t = await sbx.terminal({ cols: 120, rows: 40 });
await t.sendStdin("ls\n");
await t.resize(100, 30);

// Pick up a background command again later, by its id
const again = await sbx.process(p.execution.id);
```

When a policy rule holds a command for approval, the SDK waits for the
decision. Pass `waitForApproval: false` to return at once (the execution's
status is `pending_approval`), `approvalTimeoutMs` to cap the wait, or
`onPending` to be told when a command starts waiting.

## Code

A notebook-style Python kernel. Variables persist between calls, the value of
the last line comes back, and matplotlib figures come back as PNG. The code is
part of the command, so policy rules and the audit log see every cell.

```ts
await sbx.runCode("import pandas as pd\ndf = pd.DataFrame({'a': [1, 2, 3]})");
const cell = await sbx.runCode("df.a.sum()");
console.log(cell.results[0].text); // "6"
if (cell.error) console.log(cell.error.traceback);
await sbx.restartCode(); // clears variables
await sbx.runCode("df = None", { context: "second" }); // a kernel of its own; createCodeContext({ cwd }) picks its folder
```

## Files, ports and state

```ts
await sbx.files.write("data/in.csv", csv);
const text = await sbx.files.readText("data/out.txt");
const { entries } = await sbx.files.list("data");

await sbx.spawn("python3 -m http.server 8000");
const port = await sbx.ports.expose(8000);           // private: port.shareUrl signs a browser in
await sbx.ports.expose(3000, "public");              // anyone with the URL
await sbx.ports.expose(5173, "public", { expiresIn: "24h" }); // stops answering in 24 hours
const link = await sbx.ports.link(8000, { expiresIn: "1h" }); // a private link that works for an hour
console.log(sbx.host(8000));                          // 8000-sbx-....quietrobot.dev

await sbx.pause();                                    // memory and processes kept, not billed
await sbx.resume();
const snap = await sbx.snapshot("with-deps");
const copies = await sbx.fork({ count: 3 });          // three copies of this machine, as it is now
const big = await sbx.resize({ cpus: 4, memoryMb: 8192 }); // running or paused: a copy at the new size, original destroyed; shared ports keep their addresses
// 409 busy while a command runs; stopRunning: true stops a streamed one, such as a dev server, and goes ahead
await sbx.rewind({ snapshotId: snap.id });            // files back as they were in the snapshot
const fresh = await qr.create({ snapshotId: snap.id });
```

### A terminal in your own web page

Your server makes a token for one sandbox, and the page uses it. The page never sees your API key.

```ts
// On your server
const { token } = await sbx.tokens.create({ allow: ["terminal"], origins: ["https://app.example.com"] });

// In the page
import { BrowserSandbox } from "@quietrobot/sandboxes/browser";
const box = new BrowserSandbox({ sandboxId, token });
const term = await box.openTerminal({ cols: 100, rows: 30, onData: (text) => xterm.write(text) });
xterm.onData((keys) => term.write(keys));
```

`allow` takes `terminal`, `files:read`, `files:write` and `output` (with `executions`, the commands it may read).
A token lasts 15 minutes unless you say, 24 hours at most; `sbx.tokens.extend(id)` moves its end and
`sbx.tokens.revoke(id)` ends it and closes its terminals. A terminal is full use of the sandbox, so give each of
your users a sandbox of their own. A token stops when the API key that made it does; a connected app's key lasts
an hour at a time, so use an API key of your own for longer tokens. Needs a card on file.

### SSH

```ts
const { command } = await sbx.ssh.create();            // ssh qr_ssh_…@… for an hour, shown this once
await sbx.ssh.create({ publicKey, expiresIn: "7d" });  // or let your own key in: ssh <sandbox id>@…
```

`scp`, `sftp`, `rsync`, `ssh -L` and editors that connect over SSH work too. A command an approval rule holds waits for a
person, as it does with `exec`. `sbx.ssh.list()` says who can connect; `sbx.ssh.revoke(id)` cuts their connections. Needs a
card on file.

### Many sandboxes at once

```ts
const { sandboxes, failed } = await qr.createMany(20, { name: "worker", metadata: { batch: "tests-42" } });
// worker-1 ... worker-20; failed has { code, message } for each that didn't start
await Promise.all(sandboxes.map((s) => s.exec("pytest -q")));
await qr.destroyMatching({ batch: "tests-42" });   // every one still running with that label
await qr.destroyMany({ ids: sandboxes.map((s) => s.id) }); // or by id, up to 200 a call
```

`createMany` takes 1 to 100 and the options `create` takes, except `run`.
Partial success is normal; when none start it throws the first failure. The
call counts as `count` creates against the per-minute create limit, all or
none: a 429 `rate_limited` starts nothing and has `retryAfter` in seconds. It
can take up to about three minutes. `destroyMany` needs `ids`, `metadata` or
both, never neither: it never destroys everything. Metadata alone takes 200
a call and answers `more: true` when others match; `destroyMatching` calls
again until none are left.

## Loops and graphs

A graph is JSON: steps that run commands, edges that branch on pass (the default), fail or always
and may loop back. A run plays it on real sandboxes, saves a checkpoint after
each step that passes, and stops itself at a guard (loops, time, spend)
checked on the server. Simulate it first to see what it will cost.

```ts
import type { Graph } from "@quietrobot/sandboxes";

const graph: Graph = {
  name: "Fix until tests pass",
  start: "test",
  nodes: [
    { id: "test", kind: "run", cmd: "python3 test.py", passRate: 0.4 },
    { id: "fix", kind: "run", cmd: "./fix.sh" },
    { id: "done", kind: "end" },
  ],
  edges: [
    { from: "test", to: "fix", when: "fail" },
    { from: "fix", to: "test", when: "always" },
    { from: "test", to: "done", when: "pass" },
  ],
};
const guards = { maxLoops: 5, timeSec: 300, budgetUsd: 0.25 };

const { forecast } = await qr.graphs.simulate({ graph, guards });
console.log(forecast.costUsd.p90, forecast.worstCaseUsd, forecast.worstCaseWhy);

const run = await qr.runs.create({ graph, guards });
const done = await qr.runs.wait(run.id, { onStep: (s) => console.log(s.node, s.status, s.message ?? "") });
console.log(done.status, done.loops, done.costUsd);
```

Also `qr.runs.list({ limit })`, `qr.runs.get(id)` and `qr.runs.cancel(id)`.
For a loop you play yourself, create the run with `mode: "external"`, report
each step with `qr.runs.reportStep(id, { node, status, sandboxId })` and stop
when the answer says `stop: true`; end it with
`qr.runs.finish(id, { status: "done" })`.

Besides `run`, a step's `kind` can be `code` (a script in `lang`: python, node
or bash), `model` (asks a model with your own key; with `output: "decision"`
it picks one of `choices` and the run follows the edge whose `when` is
`choice:<label>`), `branch` (a yes or no check), `approval` (waits for a
person), `wait`, `fork` and `judge` (copy the sandbox into lanes, keep the
best) and `end`.

### Flows and recipes

A flow is a graph saved with its guards, from the Agent Playground's builder
or from here. It keeps versions, and you run it by id. A recipe is a
ready-made flow to start from.

```ts
const recipes = await qr.recipes.list();                        // id, name, category, guards, graph
const flow = await qr.flows.create({ recipe: "fix-until-pass" }); // or { graph, guards, name }

await qr.flows.update(flow.id, { guards: { maxLoops: 3 } });    // fields left out keep their value
await qr.flows.saveVersion(flow.id, { note: "Three loops" });

const { forecast } = await qr.flows.simulate(flow.id);
const run = await qr.flows.run(flow.id);                        // same as qr.runs.create({ flow: flow.id })
const done = await qr.runs.wait(run.id);
console.log(done.status, done.flowVersion);
```

Also `qr.flows.list()`, `qr.flows.get(id)`, `qr.flows.delete(id)`,
`qr.flows.runs(id, { limit })`, `qr.recipes.get(id)`, and for versions
`qr.flows.versions(id)`, `qr.flows.version(id, n)` and
`qr.flows.restore(id, n)`. A flow may be a draft that can't run yet: `runnable`
is false and `problem` says why. `qr.runs.create` and `qr.graphs.simulate`
take `{ recipe: id }` or `{ flow: id }` in place of `graph`; `{ template: id }`
and `qr.graphs.templates()` are the old names for recipes and still work.

An agent is a flow with at least one agent step. `qr.agents.list()` gives
yours, each with a line on what it does, what it uses (memory, approvals,
skills, helpers, apps), its last run and `memoryWaiting`, the memory changes
waiting for a person. The Library is ready-made agents to copy:

```ts
const library = await qr.agents.library();                       // id, name, purpose, category, needsKey
const mine = await qr.agents.use("research-assistant", { name: "Research" }); // a new flow
await qr.flows.run(mine.id);
```

`qr.agents.libraryAgent(id)` gives one with its graph and guards. A Library
agent that is a recipe is copied from the recipe, so the flow keeps its id.

#### Flow JSON

A flow as JSON is `{ name, graph, guards, layout }`: the same document the
Playground's JSON editor shows. Export it, keep it in your repository, check
it and save it back:

```ts
const doc = await qr.flows.export(flow.id);       // no ids or timestamps
doc.guards = { ...doc.guards, maxLoops: 3 };

const check = await qr.flows.validate(doc);       // or { flow: id } or { recipe: id }
if (!check.valid) for (const p of check.problems) console.log(p.code, p.path, p.message);
console.log(check.sandboxes, check.policy);        // sandboxes at once vs your plan, steps your Policies will hold

const copy = await qr.flows.create(doc);          // a copy, here or in another organization
```

`validate` runs the same checks as a run (your plan's sandboxes at once,
model keys, switched-off steps) without saving or starting anything; a flow
that wouldn't run comes back with `valid: false` rather than an error. Each
problem has a `code` (`invalid_flow`, `plan_limit`, `missing_secret`, ...)
and, when it points at one, a `step` and a JSON `path` like
`/graph/nodes/2/cmd`. `qr.flows.schema()` is the JSON Schema for editors.

Not sure where to start? Describe it in plain words and get a flow back,
drafted with your own saved Claude key (a few cents) and checked like any other:

```ts
const d = await qr.flows.draft({ description: "Every Monday, summarize last week's issues and ask me before posting it", save: true });
d.summary.forEach((s, i) => console.log(`${i + 1}. ${s}`));   // one sentence per step
await qr.flows.run(d.flowId!);
```

A Decide (`branch`) step can take its condition in plain words too:
`{ kind: "branch", question: "the summary mentions pricing" }` has Claude
answer Yes or No, and `{ kind: "branch", question: "the tests passed", from: "test" }`
uses that step's result, with no AI. An agent's `doneIf` is the same kind of
check for when it says it is done.

## Messages between sandboxes (channels)

A channel is a named queue your sandboxes and your own code share. Start a
sandbox with the channels it may use; inside, `Channels.inSandbox()` needs no
key, and only that sandbox can use its address.

```ts
import { Channels, Sandboxes } from "@quietrobot/sandboxes";

const qr = new Sandboxes();
const worker = await qr.create({ channels: ["jobs", "results"] });

// From your code (API key):
await qr.channels.send("jobs", { file: "report.py" });
for await (const m of qr.channels.listen("results")) console.log(m.body);

// Inside the sandbox (no key; QR_CHANNELS_URL is set for you):
const ch = Channels.inSandbox();
const job = await ch.take("jobs", { wait: 25, leaseSec: 300 }); // one worker per job
if (job) {
  await ch.send("results", { done: job.body });
  await ch.ack("jobs", job.seq);
}
```

`read(name, { after, wait })` gives every reader every message, oldest first;
`take` hands each message to one caller only. Messages are any JSON up to
64 KB, kept 7 days. Sandboxes in deny mode can't use channels.

## Private network between sandboxes

Sandboxes that join the same private network connect to each other by name, over
TCP, with nothing open to the internet. Only the ports a sandbox lists answer.

```ts
const db = await qr.create({ template: "postgres", privateNetwork: { name: "shop", host: "db", ports: [5432] } });
const app = await qr.create({ privateNetwork: { name: "shop" } });
await app.run("nc -z db.internal 5432 && echo reached");

await db.setPrivateNetwork({ ports: [] }); // close it again
```

`qr.privateNetworks()` lists your networks and who is in them. Sandboxes in deny
mode can't join one.

## Everything else

- Sandboxes: `qr.get(id)` / `qr.connect(id)`, `qr.list({ status, metadata, limit })`, `sbx.refresh()`,
  `sbx.setTimeout(sec)`, `sbx.setEgress({...})`, `sbx.metrics(hours)`,
  `sbx.executions()`, `sbx.audit()`, `sbx.destroy()`.
- Create options: `template`, `region`, `cpus`, `memoryMb`, `diskGb` (8, 16 or 32), `timeoutSec`,
  `cpuClass`, `autoPauseSec`, `keepMachineSec`, `egress`, `secrets`, `secretBudgets`, `channels`, `env`, `snapshotId`, `name`, `ephemeral`,
  `durable`, `ifExists`, `volumes`. `timeoutSec: 0` (or `sbx.setTimeout(0)`) is no time limit: it runs until
  you destroy or pause it. It needs a card on file; Free allows sessions up to an hour.
- A paused persistent sandbox keeps its whole machine (memory, running programs, everything on its disk) for a day on a paid
  plan, then its home folder. `sbx.keepMachine(30 * 86400)` keeps it 30 days, `sbx.keepMachine(0)` until you delete it.
- Key rules and budgets: `qr.secrets.set(name, value, hosts, { rules, budget })`
  or `qr.secrets.update(name, { rules, budget })` limits which calls a key may
  make (`[{ methods: ["POST"], paths: ["/v1/chat/completions"] }]`) and how
  much it may be used per run and per month (`{ perRun: { requests: 200, usd: 2 },
  perMonth: { usd: 50 } }`). Past the budget, its calls are refused.
- Rolling a key: `qr.secrets.roll(name, newValue)` replaces the value and keeps
  its allowed hosts, rules and budget. Anthropic and OpenAI keys are tested
  first; a refused key throws `SandboxesError` with code `key_rejected` and the
  old value stays. `qr.secrets.test(name)` checks the saved key,
  `qr.secrets.test(name, candidate)` checks one without saving it.
- Held commands: `qr.approvals.list()` lists what's waiting for a person. Only a
  person signed in to the dashboard can approve or deny.
- Saved by default: a sandbox keeps its files through pauses and its time
  limit, and on a paid plan is kept until you delete it (on Free it is deleted 7 days after its last use). Pass `ephemeral: true`
  for a throwaway one that is deleted when it stops. Take a snapshot to keep
  files longer.
- Account: `qr.snapshots()`, `qr.deleteSnapshot(id)`, `qr.reservations()`,
  `qr.usage(days)`, `qr.aiKeyUsage({ days, key })` (what your own Claude and OpenAI
  keys were used for), `qr.storage()` (everything stored, with its monthly cost),
  `qr.policy()` (your organization's rules, read-only), `qr.outboundCheck()`,
  `qr.audit()`, `qr.secrets`, `qr.volumes`, `qr.webhooks`.
- Support: `qr.contactSupport({ message, topic, sandboxId })` asks a person at
  Quiet Robot for help (we answer by email), `qr.supportRequests()`,
  `qr.supportRequest(id)` (with the conversation), `qr.replyToSupport(id, message)`.
- Live clones: `await sbx.clone({ count: 3 })` starts running copies with
  memory and programs as they are this instant; the original keeps running.
- Memory snapshots: `await sbx.snapshot("ready", { memory: true })` saves a running
  sandbox whole, and `await qr.startSnapshot(snap.id, { count: 20 })` starts running
  copies of it any time in the next 7 days, also after the original is gone.
- Disk snapshots: `await sbx.snapshot("tools", { disk: true })` saves the whole disk
  (system packages, `/opt` and every folder, without memory), and
  `await qr.create({ snapshotId: snap.id, cpus: 4 })` starts a new sandbox from it, at any
  size. Leave out `template` and `region`: they follow from the snapshot. Env, secrets and
  network rules aren't carried over. It is kept until you delete it, at most 20 per
  organization, on the one machine that saved it, so it isn't a backup. To resize or fork a sandbox started from one, save its disk and start from
  that. Answers `disk_snapshots_unavailable` until it is on for your organization.
- Flow triggers: `qr.flows.triggers(id)`, `qr.flows.addTrigger(id, { kind:
  "schedule", schedule: { every: "day", hour: 9 } })` (or `"webhook"`,
  `"github"`), `updateTrigger`, `deleteTrigger`. Needs Pay as you go with a card.
- GitHub Actions runners: `qr.githubRunners.create({ repository, token })`,
  then put `runs-on: quietrobot` in a workflow; also `list`, `get`, `update`,
  `delete`, `rotateSecret`, and `cache(id)` / `purgeCache(id, repo)` for the runners' Actions cache, `recordedHosts(id)` / `keepRecordedHosts(id, repo, hosts)` for Audit, then block, and `job(id)`, `jobLog(id)` and `rerunJob(id)` to read a job's steps and GitHub's log and run it again, and `searchLogs(words)` to find words in every finished job's log. See [runners/](../runners/README.md).
- Recipes carry `links` (`open`, `simulate`, `run`): pages to hand a person
  that open the recipe in their Playground.
- Templates: start from one of ours with `template: "code-interpreter"` (or
  `browser`, `desktop`, `coding-agent`, `postgres`, `github-runner`,
  `browser-agent`, `ubuntu`), or build your own
  from a Dockerfile. `ubuntu` is Ubuntu 24.04 LTS with what `base` has
  (`ubuntu:24.04` also works); the rest are Debian. `go`, `mcp-toolbox`, `reverse-engineering`,
  `fullstack-js`, `rust`, `agent-frameworks` and `documents` are archived (December 2026) and answer with an error that names what to use instead. Build your own:
  `await qr.createTemplate({ name: "my-agent", dockerfile })` waits for the
  build, on one of ours or any public Linux image (`FROM node:24`).
  For a private image, save its registry's login first:
  `await qr.registries.add({ address: "ghcr.io/acme", username, password })`.
  `image: "ghcr.io/acme/app:1"` in place of `dockerfile` uses an image as it is.
  `files: "./app"` is the folder `COPY` takes from (Node.js 20.16 or later),
  `start: { cmd: "npm start", port: 3000 }` is what every new sandbox runs,
  and `cpus` and `memoryMb` are the size of a sandbox that names none; also `qr.templates()`, `qr.template(name)`, `qr.rebuildTemplate()`,
  `qr.updateTemplate()`, `qr.deleteTemplate()`, `qr.templateBuild(id)`.
- Not sure what to allow? Start with `egress: { mode: "allowlist", allow: [] }`,
  run your workload, and add the hosts the audit log shows as blocked with
  `sbx.setEgress({ allow: [...] })`.
- After the fact: `sbx.report()` (or `sbx.reportPdf()`) says what the agent
  did; `qr.undo(executionId)` puts the files back to just before a command;
  `sbx.image()` lists the exact package versions; `sbx.setSpendCap(dollars)`.
- Webhooks: `await verifyWebhook(secret, headers, rawBody)` checks the
  signature and returns the event, or throws.

Pass `{ apiKey, baseUrl, fetch }` to the constructor to set the key, the
service address or the `fetch` implementation in code instead.

Errors throw `SandboxesError` with `.status`, `.code` and `.message`. A 429
from a rate limit also sets `.retryAfter` in seconds. The full
API is described at `https://api.quietrobot.ai/api/v1/openapi.json`.

## E2B-compatible mode

`import { Sandbox } from "@quietrobot/sandboxes/e2b"` gives the E2B API on top
of this client. `@quietrobot/sandboxes/e2b-code-interpreter` and
`@quietrobot/sandboxes/e2b-desktop` stand in for `@e2b/code-interpreter` and
`@e2b/desktop`. See the
[repository README](https://github.com/Quiet-Robot/sandboxes-sdk#coming-from-e2b).

For a command-line tool, install the Python package (`pipx install
quietrobot-sandboxes`) or download a standalone `qr` binary from this
repository's releases.

Licensed under Apache 2.0.
