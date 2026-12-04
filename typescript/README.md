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
const big = await sbx.resize({ cpus: 4, memoryMb: 8192 }); // running or paused: a copy at the new size, original destroyed
await sbx.rewind({ snapshotId: snap.id });            // files back as they were in the snapshot
const fresh = await qr.create({ snapshotId: snap.id });
```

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

Also `qr.graphs.templates()` (the playground's graphs; pass `{ template: id }`
instead of `graph`), `qr.runs.list({ limit })`, `qr.runs.get(id)` and
`qr.runs.cancel(id)`. For a loop you play yourself, create the run with
`mode: "external"`, report each step with `qr.runs.reportStep(id, { node,
status, sandboxId })` and stop when the answer says `stop: true`; end it with
`qr.runs.finish(id, { status: "done" })`.

## Everything else

- Sandboxes: `qr.get(id)` / `qr.connect(id)`, `qr.list(status)`, `sbx.refresh()`,
  `sbx.setTimeout(sec)`, `sbx.setEgress({...})`, `sbx.metrics(hours)`,
  `sbx.executions()`, `sbx.audit()`, `sbx.destroy()`.
- Create options: `template`, `region`, `cpus`, `memoryMb`, `timeoutSec`,
  `cpuClass`, `autoPauseSec`, `egress`, `secrets`, `env`, `snapshotId`, `name`, `durable`,
  `ifExists`, `volumes`.
- Account: `qr.snapshots()`, `qr.deleteSnapshot(id)`, `qr.reservations()`,
  `qr.usage(days)`, `qr.audit()`, `qr.secrets`, `qr.volumes`, `qr.webhooks`.
- Templates: start from one of ours with `template: "code-interpreter"` (or
  `browser`, `desktop`, `coding-agent`, `fullstack-js`, `go`, `rust`,
  `postgres`), or build your own from a Dockerfile:
  `await qr.createTemplate({ name: "my-agent", dockerfile })` waits for the
  build; also `qr.templates()`, `qr.template(name)`, `qr.rebuildTemplate()`,
  `qr.updateTemplate()`, `qr.deleteTemplate()`, `qr.templateBuild(id)`.
- Outbound learn mode: `sbx.learnEgress()`, run your workload,
  `sbx.learnedEgress()`, then `sbx.applyLearnedEgress()` (allow only what it
  reached) or `sbx.stopLearningEgress()`.
- After the fact: `sbx.report()` (or `sbx.reportPdf()`) says what the agent
  did; `qr.undo(executionId)` puts the files back to just before a command;
  `sbx.image()` lists the exact package versions; `sbx.setSpendCap(dollars)`.
- Webhooks: `await verifyWebhook(secret, headers, rawBody)` checks the
  signature and returns the event, or throws.

Pass `{ apiKey, baseUrl, fetch }` to the constructor to set the key, the
service address or the `fetch` implementation in code instead.

Errors throw `SandboxesError` with `.status`, `.code` and `.message`. The full
API is described at `https://api.quietrobot.ai/api/v1/openapi.json`.

## E2B-compatible mode

`import { Sandbox } from "@quietrobot/sandboxes/e2b"` gives the E2B and E2B
Code Interpreter API on top of this client. See the
[repository README](https://github.com/Quiet-Robot/sandboxes-sdk#coming-from-e2b).

For a command-line tool, install the Python package (`pipx install
quietrobot-sandboxes`) or download a standalone `qr` binary from this
repository's releases.

Licensed under Apache 2.0.
