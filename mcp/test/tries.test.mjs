// try_ways, check_try and finish_try, against an in-memory API.
// Build first: npm run build (the SDK and this server), then npm test -w mcp
import { test } from "node:test";
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { Sandboxes } from "@quietrobot/sandboxes";
import { createServer } from "../dist/server.js";

async function connect(ways) {
  const calls = [];
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    const path = u.pathname.replace(/^\/api\/v1/, "") + u.search;
    if (path !== "/sandboxes/sbx_1") calls.push([init.method, path, init.body ? JSON.parse(init.body) : undefined]);
    const t = { id: "try_1", status: "open", ways: ways.map((status, i) => ({ way: i + 1, status })) };
    return new Response(JSON.stringify({ id: "sbx_1", status: "running", folder: "app", try: t }), { status: 200, headers: { "content-type": "application/json" } });
  };
  const { server } = createServer({ client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }) });
  const [a, b] = InMemoryTransport.createLinkedPair();
  const client = new Client({ name: "test", version: "1" });
  await Promise.all([server.connect(a), client.connect(b)]);
  const call = async (name, args) => {
    const r = await client.callTool({ name, arguments: args });
    return { isError: r.isError, text: r.content[0].text };
  };
  return { calls, call };
}

test("try_ways starts the copies and says to check back", async () => {
  const { calls, call } = await connect(["working", "working"]);
  const ways = [{ direction: "Bold" }, { direction: "Quiet", agent: "codex" }];
  const r = await call("try_ways", { sandboxId: "sbx_1", task: "Redesign", ways });
  assert.match(JSON.parse(r.text).next, /check_try again/);
  assert.deepEqual(calls, [["POST", "/sandboxes/sbx_1/tries", { task: "Redesign", ways }]]);
});

test("check_try says what to do next", async () => {
  assert.match(JSON.parse((await (await connect(["waiting", "done"])).call("check_try", { tryId: "try_1" })).text).next, /approve/);
  const { calls, call } = await connect(["done", "failed"]);
  assert.match(JSON.parse((await call("check_try", { tryId: "try_1", diff: true })).text).next, /finish_try/);
  assert.equal(calls[0][1], "/tries/try_1?diff=true");
});

test("finish_try stops, keeps and closes, and never keeps without a way", async () => {
  const { calls, call } = await connect(["done", "done"]);
  assert.equal((await call("finish_try", { tryId: "try_1", action: "keep" })).isError, true);
  assert.equal(calls.length, 0);
  await call("finish_try", { tryId: "try_1", action: "stop" });
  await call("finish_try", { tryId: "try_1", action: "keep", way: 2 });
  await call("finish_try", { tryId: "try_1", action: "close", keepSandboxes: true });
  assert.deepEqual(calls, [
    ["POST", "/tries/try_1/stop", {}],
    ["POST", "/tries/try_1/keep", { way: 2 }],
    ["DELETE", "/tries/try_1?keepSandboxes=true", undefined],
  ]);
});
