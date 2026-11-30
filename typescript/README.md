# @quietrobot/sandboxes

TypeScript client for Quiet Robot Sandboxes: governed sandboxes for AI agents.
It needs Node.js 18 or newer (or any runtime with `fetch`) and has no
dependencies.

```sh
npm install @quietrobot/sandboxes
export QR_API_KEY=qr_live_...  # create one under Dashboard → API keys
```

```ts
import { Sandboxes, CommandDeniedError } from "@quietrobot/sandboxes";

const qr = new Sandboxes(); // reads QR_API_KEY, and QR_BASE_URL if set

const sbx = await qr.create({ egress: { mode: "allowlist", allow: ["pypi.org"] }, timeoutSec: 600 });
try {
  await sbx.files.write("/home/user/hello.py", "print('hello')");
  const run = await sbx.exec("python3 /home/user/hello.py");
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

Other calls: `qr.get(id)`, `qr.list()`, `sbx.pause()`, `sbx.resume()`,
`sbx.snapshot(name)`, `qr.create({ snapshotId })`, `sbx.setTimeout(sec)`,
`sbx.setEgress(...)`, `sbx.files.read/readText/list/remove`,
`sbx.executions()`, `sbx.audit()`, `qr.audit()`, `qr.snapshots()`,
`qr.reservations()`.

Pass `{ apiKey, baseUrl, fetch }` to the constructor to set the key, the
service address or the `fetch` implementation in code instead.

Errors throw `SandboxesError` with `.status`, `.code` and `.message`. The full
API is described at `/api/v1/openapi.json`.

For a command-line tool, install the Python package (`pipx install
quietrobot-sandboxes`) or download a standalone `qr` binary from this repository's releases.

Licensed under Apache 2.0.
