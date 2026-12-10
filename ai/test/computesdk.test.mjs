// The ComputeSDK provider against a stand-in API that records each call.
// Build first: npm run build, then node --test ai/test
import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { quietrobot } from "../dist/computesdk.js";

const calls = [];
let refuseDestroy = false;
let baseUrl = "";
const info = { id: "sbx_1", status: "running", createdAt: new Date().toISOString(), deadlineAt: new Date(Date.now() + 6e5).toISOString(), metadata: {} };
const server = createServer((req, res) => {
  let raw = "";
  req.on("data", (d) => (raw += d));
  req.on("end", () => {
    const body = raw ? JSON.parse(raw) : null;
    calls.push({ method: req.method, path: req.url.replace(/^\/api\/v1/, ""), body });
    res.setHeader("content-type", "application/json");
    const path = req.url.replace(/^\/api\/v1/, "");
    if (req.method === "POST" && path === "/sandboxes") return res.end(JSON.stringify(info));
    if (req.method === "POST" && path === "/sandboxes/destroy")
      return res.end(
        JSON.stringify(
          refuseDestroy
            ? { destroyed: [], notFound: [], failed: [{ id: body.ids[0], code: "provider", message: "the host refused" }] }
            : { destroyed: body.ids, notFound: [], failed: [] },
        ),
      );
    if (req.method === "POST" && path.endsWith("/exec"))
      return res.end(JSON.stringify({ id: "ex_1", status: "completed", exitCode: 0, stdout: "v24\n", stderr: "", durationMs: 3 }));
    res.statusCode = 404;
    res.end(JSON.stringify({ error: { code: "not_found", message: "no" } }));
  });
});

before(async () => {
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  baseUrl = `http://127.0.0.1:${server.address().port}`;
});
after(() => server.close());

/** The body of the one create this provider and these options make. */
async function created(config, options) {
  calls.length = 0;
  await quietrobot({ apiKey: "qr_test", baseUrl, ...config }).sandbox.create(options);
  assert.deepEqual(calls.map((c) => `${c.method} ${c.path}`), ["POST /sandboxes"]);
  return calls[0].body;
}

test("the provider's defaults reach a create, and the create's own options win", async () => {
  const defaults = { create: { cpuClass: "standard", region: "us-virginia", cpus: 1, memoryMb: 2048, diskGb: 16 } };
  const a = await created(defaults);
  assert.deepEqual([a.cpuClass, a.region, a.cpus, a.memoryMb, a.diskGb], ["standard", "us-virginia", 1, 2048, 16]);
  const b = await created(defaults, { cpuClass: "performance", region: "eu-frankfurt", cpus: 4, memoryMb: 8192, diskGb: 32 });
  assert.deepEqual([b.cpuClass, b.region, b.cpus, b.memoryMb, b.diskGb], ["performance", "eu-frankfurt", 4, 8192, 32]);
  assert.equal((await created({}, { diskSizeGb: 16 })).diskGb, 16);
});

test("a templateId that names one of our templates is used; any other is left to the provider's own", async () => {
  assert.equal((await created({}, { templateId: "docker" })).template, "docker");
  assert.equal((await created({}, { templateId: "ubuntu" })).template, "ubuntu");
  assert.equal((await created({}, { templateId: "node-20" })).template, undefined);
  assert.equal((await created({ create: { template: "my-own" } }, { templateId: "node-20" })).template, "my-own");
  assert.equal((await created({ create: { template: "my-own" } }, { templateId: "base" })).template, "base");
});

test("a sandbox is ephemeral unless it is asked to be saved, and only one of the two is ever sent", async () => {
  const sent = async (config, options) => {
    const b = await created(config, options);
    return { durable: b.durable, ephemeral: b.ephemeral };
  };
  assert.deepEqual(await sent({}), { durable: undefined, ephemeral: true });
  assert.deepEqual(await sent({}, { timeout: 240_000 }), { durable: undefined, ephemeral: true });
  assert.deepEqual(await sent({}, { durable: true }), { durable: true, ephemeral: undefined });
  assert.deepEqual(await sent({ create: { ephemeral: false } }), { durable: true, ephemeral: undefined });
  assert.deepEqual(await sent({ create: { durable: true } }, { ephemeral: true }), { durable: undefined, ephemeral: true });
  assert.deepEqual(await sent({ create: { ephemeral: true } }, { durable: true }), { durable: true, ephemeral: undefined });
});

test("a timeout in milliseconds becomes the session length in seconds", async () => {
  assert.equal((await created({}, { timeout: 240_000 })).timeoutSec, 240);
});

test("a command is one call, and so is a destroy; a destroy that fails says why", async () => {
  const compute = quietrobot({ apiKey: "qr_test", baseUrl });
  const sandbox = await compute.sandbox.create();
  calls.length = 0;
  const r = await sandbox.runCommand("node -v");
  assert.deepEqual([r.exitCode, r.stdout], [0, "v24\n"]);
  assert.deepEqual(calls.map((c) => `${c.method} ${c.path}`), ["POST /sandboxes/sbx_1/exec"]);
  calls.length = 0;
  await sandbox.destroy();
  assert.deepEqual(calls, [{ method: "POST", path: "/sandboxes/destroy", body: { ids: ["sbx_1"] } }]);
  refuseDestroy = true;
  try {
    await assert.rejects(sandbox.destroy(), /Sandbox sbx_1 couldn't be destroyed: the host refused/);
  } finally {
    refuseDestroy = false;
  }
});
