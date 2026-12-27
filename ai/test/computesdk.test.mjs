// The ComputeSDK provider against a stand-in API that records each call.
// Build first: npm run build, then node --test ai/test
import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { quietrobot } from "../dist/computesdk.js";

const calls = [];
let refuseDestroy = false;
let holder = "running";
let baseUrl = "";
let noTimeLimit = false;
const info = { id: "sbx_1", status: "running", createdAt: new Date().toISOString(), deadlineAt: new Date(Date.now() + 6e5).toISOString(), metadata: {} };
const snap = (id, from, name) => ({ id, name: name ?? null, status: "ready", sizeBytes: 12, sourceSandboxId: from, createdAt: "2026-12-10T00:00:00.000Z" });
const vol = { id: "vol_1", name: "cache", sizeBytes: null, createdAt: "2026-12-10T00:00:00.000Z" };
const server = createServer((req, res) => {
  let raw = "";
  req.on("data", (d) => (raw += d));
  req.on("end", () => {
    const body = raw ? JSON.parse(raw) : null;
    calls.push({ method: req.method, path: req.url.replace(/^\/api\/v1/, ""), body });
    res.setHeader("content-type", "application/json");
    const path = req.url.replace(/^\/api\/v1/, "");
    if (req.method === "POST" && path === "/sandboxes" && body.volumes?.[0]?.name === "taken") {
      res.statusCode = 409;
      return res.end(JSON.stringify({ error: { code: "volume_in_use", message: "Volume taken is attached to sandbox sbx_2, or is being saved." } }));
    }
    if (req.method === "POST" && path === "/sandboxes") return res.end(JSON.stringify(info));
    if (req.method === "GET" && path === "/volumes/taken") return res.end(JSON.stringify({ ...vol, name: "taken", attachedTo: "sbx_2" }));
    if (req.method === "GET" && path === "/sandboxes/sbx_1") return res.end(JSON.stringify({ ...info, noTimeLimit }));
    if (req.method === "POST" && path === "/sandboxes/sbx_1/timeout") return res.end(JSON.stringify(info));
    if (req.method === "GET" && path === "/sandboxes/sbx_2") return res.end(JSON.stringify({ ...info, id: "sbx_2", status: holder }));
    if (req.method === "POST" && path === "/sandboxes/destroy")
      return res.end(
        JSON.stringify(
          refuseDestroy
            ? { destroyed: [], notFound: [], failed: [{ id: body.ids[0], code: "provider", message: "the host refused" }] }
            : { destroyed: body.ids, notFound: [], failed: [] },
        ),
      );
    if (req.method === "POST" && path === "/sandboxes/sbx_1/snapshots") return res.end(JSON.stringify(snap("snp_1", "sbx_1", body.name)));
    if (req.method === "GET" && path === "/snapshots")
      return res.end(JSON.stringify({ snapshots: [{ ...snap("snp_0", "sbx_1", "with memory"), kind: "memory" }, snap("snp_1", "sbx_1", "one"), snap("snp_2", "sbx_2", null), snap("snp_3", "sbx_1", "three")] }));
    if (req.method === "DELETE" && path === "/snapshots/snp_1") return res.end(JSON.stringify(snap("snp_1", "sbx_1", "one")));
    if (req.method === "POST" && path === "/volumes") return res.end(JSON.stringify(vol));
    if (req.method === "GET" && path === "/volumes") return res.end(JSON.stringify({ volumes: [vol] }));
    if (path === "/volumes/cache" || path === "/volumes/vol_1") return res.end(JSON.stringify(vol));
    // A command with sudo is held by a rule; asked about again, it has been approved and has run.
    const heldExec = { id: "ex_held", status: "pending_approval", exitCode: null, stdout: null, stderr: null, durationMs: null, approval: { reason: "Privilege escalation" } };
    if (req.method === "POST" && path.endsWith("/exec") && /\bsudo\b/.test(body.cmd)) return res.end(JSON.stringify(heldExec));
    if (req.method === "GET" && path === "/executions/ex_held")
      return res.end(JSON.stringify({ ...heldExec, status: "completed", exitCode: 0, stdout: "root\n", stderr: "", durationMs: 5 }));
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
  assert.equal((await created({}, { templateId: "rust" })).template, "rust", "an archived one is sent, so the API can say what to use instead");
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

test("a sandbox says when it ends, and is extended from there; one with no time limit is left alone", async () => {
  const sandbox = await quietrobot({ apiKey: "qr_test", baseUrl }).sandbox.create();
  assert.equal((await sandbox.getExpiresAt()).toISOString(), info.deadlineAt);
  calls.length = 0;
  await sandbox.extendLifetime(60_000);
  const set = calls.filter((c) => c.method !== "GET");
  assert.equal(set.length, 1);
  // The 600 seconds it had left, less what the tests before took, and 60 more.
  assert.ok(set[0].body.timeoutSec > 600 && set[0].body.timeoutSec <= 660, JSON.stringify(set[0]));
  noTimeLimit = true;
  assert.equal(await sandbox.getExpiresAt(), null);
  calls.length = 0;
  await sandbox.extendLifetime(60_000);
  noTimeLimit = false;
  assert.deepEqual(calls.map((c) => c.method), ["GET"]);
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

test("an image we have as a template is used; any other image is left alone, and a templateId of ours wins", async () => {
  assert.equal((await created({}, { image: "ubuntu:24.04" })).template, "ubuntu");
  assert.equal((await created({}, { image: "node:22" })).template, undefined);
  assert.equal((await created({ create: { template: "my-own" } }, { image: "node:22" })).template, "my-own");
  assert.equal((await created({}, { image: "ubuntu:24.04", templateId: "docker" })).template, "docker");
  assert.equal((await created({}, { image: { ref: "ubuntu:24.04" } })).template, undefined);
});

test("a volume is named by its id or its name, and a mount we can't make is refused before anything is created", async () => {
  const handle = { id: "vol_1", name: "cache" };
  const sent = await created({}, { volumes: [{ volume: handle, mountPath: "/home/sandbox/data" }, { volume: "models", mountPath: "models" }, { volume: "vol_9", mountPath: "~/nine" }] });
  assert.deepEqual(sent.volumes, [{ id: "vol_1", path: "/home/sandbox/data" }, { name: "models", path: "models" }, { id: "vol_9", path: "~/nine" }]);
  const defaults = { create: { volumes: [{ name: "kept", path: "kept" }] } };
  assert.deepEqual((await created(defaults)).volumes, [{ name: "kept", path: "kept" }]);
  assert.deepEqual((await created(defaults, { volumes: [{ volume: "other", mountPath: "other" }] })).volumes, [{ name: "other", path: "other" }]);
  calls.length = 0;
  const compute = quietrobot({ apiKey: "qr_test", baseUrl });
  await assert.rejects(compute.sandbox.create({ volumes: [{ volume: "cache", mountPath: "data", readOnly: true }] }), /can't be read-only/);
  await assert.rejects(compute.sandbox.create({ volumes: [{ volume: {}, mountPath: "data" }] }), /needs an id or a name/);
  assert.deepEqual(calls, []);
});

test("a snapshot is one call, says what it keeps, and is listed for its sandbox", async () => {
  const compute = quietrobot({ apiKey: "qr_test", baseUrl });
  calls.length = 0;
  const made = await compute.snapshot.create("sbx_1", { name: "before", scope: "full" });
  assert.deepEqual(calls, [{ method: "POST", path: "/sandboxes/sbx_1/snapshots", body: { name: "before" } }]);
  assert.deepEqual([made.id, made.provider, made.createdAt.toISOString(), made.metadata.name], ["snp_1", "quietrobot", "2026-12-10T00:00:00.000Z", "before"]);
  assert.deepEqual((await compute.snapshot.list()).map((s) => s.id), ["snp_1", "snp_2", "snp_3"]);
  assert.deepEqual((await compute.snapshot.list({ instanceId: "sbx_1" })).map((s) => s.id), ["snp_1", "snp_3"]);
  assert.deepEqual((await compute.snapshot.list({ instanceId: "sbx_1", limit: 1 })).map((s) => s.id), ["snp_1"]);
  calls.length = 0;
  await compute.snapshot.delete("snp_1");
  assert.deepEqual(calls.map((c) => `${c.method} ${c.path}`), ["DELETE /snapshots/snp_1"]);
  const keeps = compute.snapshot.capabilities;
  assert.deepEqual([keeps.scope, keeps.path, keeps.memory, keeps.source, keeps.readiness], ["volume", "/home/sandbox", false, "kept", "immediate"]);
  assert.equal((await created({}, { snapshotId: "snp_1" })).snapshotId, "snp_1");
});

test("a create from a disk snapshot leaves out the provider's default template and region, which follow from it", async () => {
  const defaults = { create: { template: "browser", region: "us-virginia", cpus: 2 } };
  const disk = await created(defaults, { snapshotId: "dsk_1" });
  assert.deepEqual([disk.snapshotId, disk.template, disk.region, disk.cpus], ["dsk_1", undefined, undefined, 2]);
  const files = await created(defaults, { snapshotId: "snp_1" });
  assert.deepEqual([files.template, files.region], ["browser", "us-virginia"]);
});

test("volumes are made, found by id or name, listed and deleted; one that isn't there is null", async () => {
  const compute = quietrobot({ apiKey: "qr_test", baseUrl });
  calls.length = 0;
  const made = await compute.volume.create({ name: "cache" });
  assert.deepEqual(calls, [{ method: "POST", path: "/volumes", body: { name: "cache" } }]);
  assert.deepEqual([made.id, made.name], ["vol_1", "cache"]);
  assert.equal((await compute.volume.get("cache")).id, "vol_1");
  assert.equal((await compute.volume.get("vol_1")).name, "cache");
  assert.equal(await compute.volume.get("gone"), null);
  assert.deepEqual((await compute.volume.list()).map((v) => v.id), ["vol_1"]);
  calls.length = 0;
  await compute.volume.delete("cache");
  assert.deepEqual(calls.map((c) => `${c.method} ${c.path}`), ["DELETE /volumes/cache"]);
});

test("a volume a running sandbox holds is refused at once; one being let go is left for ComputeSDK to try again", async () => {
  const compute = quietrobot({ apiKey: "qr_test", baseUrl });
  const taken = { volumes: [{ volume: "taken", mountPath: "data" }] };
  holder = "running";
  const t = Date.now();
  await assert.rejects(compute.sandbox.create(taken), (e) => e.code === "volume_in_use" && e.volumeHeld === true);
  assert.ok(Date.now() - t < 2000, "refused without waiting");
  // A stopping sandbox lets go in a moment: the error is not marked, so ComputeSDK waits and tries again. It is
  // stopped here after its first wait, with a signal, as a caller would.
  holder = "stopped";
  calls.length = 0;
  await assert.rejects(compute.sandbox.create({ ...taken, signal: AbortSignal.timeout(500) }), (e) => e.name === "AbortError" || e.name === "TimeoutError");
  assert.ok(calls.filter((c) => c.method === "POST" && c.path === "/sandboxes").length >= 1);
});

test("a command an approval rule holds fails at once and names the rule, unless the provider is told to wait", async () => {
  const sandbox = await quietrobot({ apiKey: "qr_test", baseUrl }).sandbox.create();
  const t = Date.now();
  await assert.rejects(sandbox.runCommand("sudo id -un"), /didn't run: the organization's approval rule "Privilege escalation" holds it for a person \(ex_held\)/);
  await assert.rejects(sandbox.runCommand("sudo id -un", { timeout: 600_000 }), /approval rule "Privilege escalation"/);
  await assert.rejects(sandbox.runCommand("sudo id -un", { background: true }), /approval rule "Privilege escalation"/);
  assert.ok(Date.now() - t < 2000, "none of the three waited");
  const waiting = await quietrobot({ apiKey: "qr_test", baseUrl, waitForApproval: true }).sandbox.create();
  const r = await waiting.runCommand("sudo id -un");
  assert.deepEqual([r.exitCode, r.stdout], [0, "root\n"]);
});
