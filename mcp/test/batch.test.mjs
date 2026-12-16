// create_sandboxes and destroy_sandboxes against a stand-in for the API (an
// in-memory fetch): what each call sends and what the agent gets back.
// Build first: npm run build (the SDK and this server), then npm test -w mcp
import { test } from "node:test";
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { Sandboxes } from "@quietrobot/sandboxes";
import { createServer } from "../dist/server.js";

function fake() {
  const calls = [];
  const json = (status, body, headers = {}) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", ...headers } });
  const fetch = async (url, init = {}) => {
    const path = new URL(url).pathname.replace(/^\/api\/v1/, "");
    const method = init.method ?? "GET";
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({ method, path, body, key: init.headers?.["Idempotency-Key"] });
    if (path === "/sandboxes/batch" && body.count > 10) return json(429, { error: { code: "rate_limited", message: "Too many creates" } }, { "retry-after": "20" });
    if (path === "/sandboxes/batch")
      return json(201, {
        sandboxes: Array.from({ length: body.count - 1 }, (_, i) => ({ id: `sbx_${i + 1}`, name: body.sandbox.name ? `${body.sandbox.name}-${i + 1}` : null, status: "running", region: "us", durable: true })),
        failed: [{ code: "capacity", message: "No room" }],
      });
    if (path === "/sandboxes/destroy") return json(200, { destroyed: body.ids ?? ["sbx_1", "sbx_2"], notFound: [], failed: [], more: !body.ids });
    if (path === "/sandboxes" && method === "POST") return json(201, { id: "sbx_cur", status: "running", durable: true });
    if (path.startsWith("/sandboxes/")) return json(200, { id: path.split("/")[2], status: "running", durable: true });
    return json(404, { error: { code: "not_found", message: "no" } });
  };
  return { calls, fetch };
}

async function connect(api) {
  const { server } = createServer({ client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch: api.fetch }), keep: true });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await server.connect(a);
  const c = new Client({ name: "test", version: "1" });
  await c.connect(b);
  return c;
}
const call = async (c, name, args = {}) => {
  const r = await c.callTool({ name, arguments: args });
  return { error: r.isError === true, text: r.content[0].text, data: (() => { try { return JSON.parse(r.content[0].text); } catch { return null; } })() };
};

test("the batch tools are listed with honest hints", async () => {
  const c = await connect(fake());
  const tools = Object.fromEntries((await c.listTools()).tools.map((t) => [t.name, t]));
  assert.equal(tools.create_sandboxes.annotations.destructiveHint, false);
  assert.equal(tools.destroy_sandboxes.annotations.destructiveHint, true);
  assert.ok(tools.create_sandboxes.inputSchema.properties.template, "takes create_sandbox's options");
  assert.deepEqual(tools.create_sandboxes.inputSchema.required, ["count"]);
});

test("create_sandboxes sends count, the options and metadata, and reports the failed", async () => {
  const api = fake();
  const c = await connect(api);
  const r = await call(c, "create_sandboxes", { count: 3, name: "w", template: "base", metadata: { batch: "t1" } });
  assert.equal(r.error, false);
  assert.equal(r.data.started, 2);
  assert.deepEqual(r.data.sandboxes.map((s) => s.name), ["w-1", "w-2"]);
  assert.deepEqual(r.data.failed, [{ code: "capacity", message: "No room" }]);
  const sent = api.calls.find((x) => x.path === "/sandboxes/batch").body;
  assert.equal(sent.count, 3);
  assert.equal(sent.sandbox.name, "w");
  assert.equal(sent.sandbox.template, "base");
  assert.equal(sent.sandbox.metadata.batch, "t1");
  assert.equal(sent.sandbox.metadata.startedBy, "mcp");
  assert.equal(sent.sandbox.run, undefined);

  const limited = await call(c, "create_sandboxes", { count: 50 });
  assert.equal(limited.error, true);
  assert.match(limited.text, /429 rate_limited/);
});

test("destroy_sandboxes needs ids or metadata, and says when more match", async () => {
  const api = fake();
  const c = await connect(api);
  const none = await call(c, "destroy_sandboxes", {});
  assert.equal(none.error, true);
  const empty = await call(c, "destroy_sandboxes", { metadata: {} });
  assert.equal(empty.error, true);
  assert.equal(api.calls.filter((x) => x.path === "/sandboxes/destroy").length, 0);

  const byIds = await call(c, "destroy_sandboxes", { ids: ["sbx_1"] });
  assert.deepEqual(byIds.data.destroyed, ["sbx_1"]);
  assert.equal(byIds.data.note, undefined);
  const byMeta = await call(c, "destroy_sandboxes", { metadata: { batch: "t1" } });
  assert.equal(byMeta.data.more, true);
  assert.match(byMeta.data.note, /call again/);
  assert.deepEqual(api.calls.filter((x) => x.path === "/sandboxes/destroy").map((x) => x.body), [{ ids: ["sbx_1"] }, { metadata: { batch: "t1" } }]);
});

test("create_sandbox still sends what it did", async () => {
  const api = fake();
  const c = await connect(api);
  const r = await call(c, "create_sandbox", { template: "base", allow: ["pypi.org"] });
  assert.equal(r.data.id, "sbx_cur");
  const sent = api.calls.find((x) => x.path === "/sandboxes" && x.method === "POST").body;
  assert.equal(sent.template, "base");
  assert.deepEqual(sent.egress, { mode: "allowlist", allow: ["pypi.org"] });
  assert.equal(sent.timeoutSec, 1800);
  assert.equal(sent.metadata.startedBy, "mcp");
});

test("idempotencyKey on create_sandboxes goes out as the Idempotency-Key header", async () => {
  const api = fake();
  const c = await connect(api);
  await call(c, "create_sandboxes", { count: 2, idempotencyKey: "k-mcp" });
  const sent = api.calls.find((x) => x.path === "/sandboxes/batch");
  assert.equal(sent.key, "k-mcp");
  assert.equal(sent.body.idempotencyKey, undefined);
  assert.equal(sent.body.sandbox.idempotencyKey, undefined);
});
