// Many sandboxes in one call: createMany, destroyMany and destroyMatching,
// and retryAfter on a 429, against an in-memory fetch that records each call.
// Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes, SandboxesError } from "../dist/index.js";

function fake(handler) {
  const calls = [];
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    const body = init.body ? JSON.parse(init.body) : undefined;
    const path = u.pathname.replace(/^\/api\/v1/, "");
    calls.push({ method: init.method ?? "GET", path, body });
    const [status, out, headers = {}] = handler(init.method ?? "GET", path, body, calls.length);
    return new Response(JSON.stringify(out), { status, headers: { "content-type": "application/json", ...headers } });
  };
  return { calls, client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }) };
}

test("createMany sends count and the create options, and returns the started and the failed", async () => {
  const { calls, client } = fake(() => [
    201,
    { sandboxes: [{ id: "sbx_1", name: "w-1", status: "running" }, { id: "sbx_2", name: "w-2", status: "running" }], failed: [{ code: "capacity", message: "No room" }] },
  ]);
  const r = await client.createMany(3, { name: "w", template: "base", metadata: { batch: "b1" } });
  assert.deepEqual(calls, [{ method: "POST", path: "/sandboxes/batch", body: { count: 3, sandbox: { name: "w", template: "base", metadata: { batch: "b1" } } } }]);
  assert.deepEqual(r.sandboxes.map((s) => s.id), ["sbx_1", "sbx_2"]);
  assert.equal(typeof r.sandboxes[0].exec, "function");
  assert.deepEqual(r.failed, [{ code: "capacity", message: "No room" }]);
});

test("createMany refuses run before sending anything", async () => {
  const { calls, client } = fake(() => [201, { sandboxes: [], failed: [] }]);
  await assert.rejects(client.createMany(2, { run: { cmd: "ls" } }), /run isn't taken/);
  assert.equal(calls.length, 0);
});

test("a 429 carries retryAfter; other errors don't", async () => {
  const { client } = fake((m, p, b) =>
    b.count === 50
      ? [429, { error: { code: "rate_limited", message: "Too many creates" } }, { "retry-after": "17", "x-ratelimit-remaining": "3" }]
      : [402, { error: { code: "no_credit", message: "Add credit" } }],
  );
  await assert.rejects(client.createMany(50), (e) => e instanceof SandboxesError && e.status === 429 && e.code === "rate_limited" && e.retryAfter === 17);
  await assert.rejects(client.createMany(1), (e) => e instanceof SandboxesError && e.code === "no_credit" && e.retryAfter === undefined);
});

test("destroyMany sends ids and/or metadata, and never an empty request", async () => {
  const { calls, client } = fake(() => [200, { destroyed: ["sbx_1"], notFound: ["gone"], failed: [], more: false }]);
  const r = await client.destroyMany({ ids: ["sbx_1", "gone"] });
  assert.deepEqual(r, { destroyed: ["sbx_1"], notFound: ["gone"], failed: [], more: false });
  await client.destroyMany({ ids: ["sbx_1"], metadata: { batch: "b1" } });
  assert.deepEqual(calls.map((c) => c.body), [{ ids: ["sbx_1", "gone"] }, { ids: ["sbx_1"], metadata: { batch: "b1" } }]);
  await assert.rejects(client.destroyMany({}), /give ids, metadata or both/);
  await assert.rejects(client.destroyMany({ ids: [] }), /never means all/);
  await assert.rejects(client.destroyMany({ metadata: {} }), /never means all/);
  await assert.rejects(client.destroyMatching({}), /never means all/);
  assert.equal(calls.length, 2);
});

test("discardVolumeChanges is sent only when asked for", async () => {
  const urls = [];
  const fetch = async (url, init = {}) => {
    urls.push([init.method ?? "GET", String(url).replace(/^.*\/sandboxes/, ""), init.body ? JSON.parse(init.body) : undefined]);
    return new Response(JSON.stringify({ id: "sbx_1", status: "stopped", destroyed: ["sbx_1"] }), { status: 200, headers: { "content-type": "application/json" } });
  };
  const client = new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch });
  const s = await client.get("sbx_1");
  await s.destroy();
  await s.destroy({ discardVolumeChanges: true });
  await client.destroyMatching({ a: "b" }, { discardVolumeChanges: true });
  assert.deepEqual(urls.slice(1), [
    ["DELETE", "/sbx_1", undefined],
    ["DELETE", "/sbx_1?discardVolumeChanges=true", undefined],
    ["POST", "/destroy", { metadata: { a: "b" }, discardVolumeChanges: true }],
  ]);
});

test("destroyMatching calls again while more match, and stops when a call destroys none", async () => {
  const pages = [
    { destroyed: ["sbx_1", "sbx_2"], notFound: [], failed: [{ id: "sbx_3", code: "internal", message: "x" }], more: true },
    { destroyed: ["sbx_3", "sbx_4"], notFound: [], failed: [], more: true },
    { destroyed: ["sbx_5"], notFound: [], failed: [], more: false },
  ];
  const a = fake((m, p, b, n) => [200, pages[n - 1]]);
  const r = await a.client.destroyMatching({ batch: "b1" });
  assert.deepEqual(r, { destroyed: ["sbx_1", "sbx_2", "sbx_3", "sbx_4", "sbx_5"], notFound: [], failed: [], more: false });
  assert.deepEqual(a.calls.map((c) => c.body), [{ metadata: { batch: "b1" } }, { metadata: { batch: "b1" } }, { metadata: { batch: "b1" } }]);

  const stuck = fake(() => [200, { destroyed: [], notFound: [], failed: [{ id: "sbx_9", code: "internal", message: "x" }], more: true }]);
  const s = await stuck.client.destroyMatching({ batch: "b1" });
  assert.equal(stuck.calls.length, 1);
  assert.equal(s.more, true);
  assert.deepEqual(s.failed.map((f) => f.id), ["sbx_9"]);
});

test("create and createMany send diskGb, and a sandbox says what it has", async () => {
  const { calls, client } = fake((method, path) =>
    path === "/sandboxes/batch" ? [201, { sandboxes: [], failed: [] }] : [201, { id: "sbx_1", status: "running", diskGb: 16 }],
  );
  const s = await client.create({ diskGb: 16 });
  assert.equal(s.info.diskGb, 16);
  await client.createMany(2, { diskGb: 32 });
  assert.deepEqual(calls.map((c) => c.body), [{ diskGb: 16 }, { count: 2, sandbox: { diskGb: 32 } }]);
});
