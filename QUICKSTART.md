# Quickstart: your first sandbox in 5 minutes

A sandbox is a small Linux computer that starts in about half a second. Your agent
can run code in it, install packages, start a web server and read files, all
under your organization's policy: the policy decides which commands run, which
sites the sandbox can reach, and which commands wait for a person to approve.

## 1. Get an API key (1 minute)

Sign in at [quietrobot.ai/app](https://quietrobot.ai/app), open **API keys**
and create one. Then, in your terminal:

```sh
export QR_API_KEY=qr_live_...
```

## 2. Install (1 minute)

Pick one:

```sh
npm install @quietrobot/sandboxes        # TypeScript / JavaScript
pip install quietrobot-sandboxes         # Python, and the qr command
```

## 3. Run something (2 minutes)

**From the command line:**

```sh
qr run -- python3 -c "print(6 * 7)"      # starts a sandbox, runs it, cleans up
```

**TypeScript:**

```ts
import { Sandboxes } from "@quietrobot/sandboxes";

const qr = new Sandboxes(); // reads QR_API_KEY
const sbx = await qr.create();
try {
  const run = await sbx.exec("uname -a && python3 --version");
  console.log(run.stdout);

  const cell = await sbx.runCode("x = 21\nx * 2"); // variables persist, like a notebook
  console.log(cell.results[0].text);              // "42"
} finally {
  await sbx.destroy();
}
```

**Python:**

```python
from quietrobot_sandboxes import Sandboxes

with Sandboxes().create() as sbx:
    print(sbx.exec("uname -a && python3 --version")["stdout"])
    print(sbx.run_code("x = 21\nx * 2")["results"][0]["text"])  # 42
```

## 4. Try the things agents need (1 minute)

```ts
// Stream output from a long command
await sbx.exec("npm install", { onStdout: (d) => process.stdout.write(d), timeoutMs: 600_000 });

// Start a web server and get a link to it
await sbx.spawn("python3 -m http.server 8000");
const port = await sbx.ports.expose(8000);
console.log(port.shareUrl); // https://8000-sbx-....quietrobot.dev/?token=...

// Save the whole machine (memory included), try something risky, roll back
const snap = await sbx.snapshot("before");
await sbx.exec("rm -rf ~/work");
await sbx.rewind({ snapshotId: snap.id });

// Pause when idle (paused time isn't billed) and pick up where you left off
await sbx.pause();
await sbx.resume();
```

## Next

- **Use it from Claude Code, Cursor or any MCP client:** [mcp/](mcp/README.md)
- **Give it to your agent framework** (Vercel AI SDK, OpenAI Agents SDK,
  LangChain, Mastra, ComputeSDK): [ai/](ai/README.md), and for Python,
  [python/](python/README.md#agent-frameworks)
- **Coming from E2B?** Change one import: [E2B-compatible mode](README.md#coming-from-e2b)
- **Run tests or an agent in CI:** [the GitHub Action](action/README.md)
- **Start from a working example:** [templates/](templates/) has a coding
  agent, a browser agent and a data notebook
- **Lock it down:** in the dashboard, set which sites sandboxes may reach and
  which commands need a person's approval. When a rule holds a command, the
  SDKs wait for the decision (or pass `waitForApproval: false` to return at once).
