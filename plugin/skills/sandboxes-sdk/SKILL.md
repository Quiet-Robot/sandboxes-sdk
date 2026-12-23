---
name: sandboxes-sdk
description: Write code that uses Quiet Robot Sandboxes through its TypeScript or Python SDK, framework tools, or E2B-compatible mode. Use when building an agent, app, test harness or CI job that starts sandboxes and runs code in them, or when moving code from E2B to Quiet Robot.
license: Apache-2.0
metadata:
  homepage: https://github.com/Quiet-Robot/sandboxes-sdk
---

# Building with the Sandboxes SDKs

Packages (all read `QR_API_KEY`, and `QR_BASE_URL` if set; the default API
is `https://api.quietrobot.ai`):

| Need | Install |
| --- | --- |
| TypeScript / JavaScript (Node 20+, no dependencies) | `npm install @quietrobot/sandboxes` |
| Python | `pip install quietrobot-sandboxes` |
| Tools for Vercel AI SDK, OpenAI Agents SDK, LangChain, Mastra, ComputeSDK | `npm install @quietrobot/sandboxes-ai` |
| GitHub Actions | `uses: Quiet-Robot/sandboxes-sdk/action@v0` |

Keys come from https://quietrobot.ai/app (API keys). Never hard-code one:
read it from the environment or a secret store.

## TypeScript

```ts
import { Sandboxes, CommandDeniedError } from "@quietrobot/sandboxes";

const qr = new Sandboxes();
const sbx = await qr.create({ template: "code-interpreter", egress: { mode: "allowlist", allow: ["pypi.org", "files.pythonhosted.org"] }, timeoutSec: 600 });
try {
  await sbx.files.write("job.py", source);          // relative to /home/sandbox
  const r = await sbx.exec("python3 job.py", { timeoutMs: 120_000 });
  console.log(r.exitCode, r.stdout, r.stderr);

  const cell = await sbx.runCode("1 + 1");          // notebook kernel; state persists
  console.log(cell.results[0].text);

  const server = await sbx.spawn("python3 -m http.server 8000"); // background
  const port = await sbx.ports.expose(8000, "private", { expiresIn: "1h" });
  console.log(port.shareUrl);
} catch (e) {
  if (e instanceof CommandDeniedError) console.log("a person denied it:", e.message);
  else throw e;
} finally {
  await sbx.destroy();
}
```

## Python

```python
from quietrobot_sandboxes import Sandboxes, CommandDeniedError

qr = Sandboxes()
with qr.create(template="code-interpreter", egress={"mode": "allowlist", "allow": ["pypi.org"]}, timeout_sec=600) as sbx:
    sbx.files.write("job.py", source)
    r = sbx.exec("python3 job.py", timeout_ms=120_000)
    print(r["exitCode"], r["stdout"])
    print(sbx.run_code("1 + 1").text)
# leaving the block destroys the sandbox
```

## Rules of thumb

- **Always clean up**: `try/finally` with `destroy()` in TypeScript, a `with`
  block in Python. Set `timeoutSec` as a backstop.
- **Approvals**: by default `exec` waits while a policy rule holds a command
  for a person. In servers and request handlers pass `waitForApproval: false`
  (`wait_for_approval=False`), store the execution id, and check it later; or
  set `approvalTimeoutMs` / `approval_timeout`. Catch `CommandDeniedError`
  and surface it; never retry a denied command in another form.
- **Network**: start with `egress: { mode: "allowlist", allow: [...] }` or
  `"deny"`. To find out what a workload needs, run it on an allow list and
  add the hosts the audit log shows as blocked.
- **Secrets**: pass stored secret names in `secrets` so the sandbox can use a
  key without holding it. Don't write keys into files or commands.
- **Speed**: start from the closest template (`list` with `qr.templates()`),
  snapshot after installing dependencies and create later sandboxes with
  `snapshotId`, or build your own template from a Dockerfile with
  `qr.createTemplate({ name, dockerfile })`. `files` is the folder `COPY` takes
  from and `start` is what every new sandbox runs.
- **Long output**: stream with `onStdout` / `onStderr` (`on_stdout`) instead
  of waiting for the whole result.
- **Many at once**: `sbx.fork({ count: n })` copies a prepared sandbox,
  including memory, instead of setting up `n` from scratch.
- **Pause, don't rebuild**: `pause()` keeps memory and processes and isn't
  billed for running time; `resume()` picks up where it was.

## Moving from E2B

Change the import and the key; the policy, approvals and audit log apply.

```ts
import { Sandbox } from "@quietrobot/sandboxes/e2b"; // was "e2b"
```

```python
from quietrobot_sandboxes.e2b import Sandbox, AsyncSandbox  # was e2b
```

The other E2B packages have their own: `@quietrobot/sandboxes/e2b-code-interpreter`
and `/e2b-desktop`, `quietrobot_sandboxes.e2b_code_interpreter` and `.e2b_desktop`. Set `QR_API_KEY` instead of
`E2B_API_KEY`. `Template` is E2B's builder: build your own templates here under their names
before starting sandboxes from them. Code contexts, `fork` and `sandbox.git` work as in E2B, and so do
signed file links, which need a card on file. Use `sbx.raw` (the native sandbox) for the rest.

## Reference

- TypeScript: https://github.com/Quiet-Robot/sandboxes-sdk/tree/main/typescript
- Python and the `qr` command line: https://github.com/Quiet-Robot/sandboxes-sdk/tree/main/python
- Framework tools: https://github.com/Quiet-Robot/sandboxes-sdk/tree/main/ai
- Every API route: https://api.quietrobot.ai/api/v1/openapi.json
