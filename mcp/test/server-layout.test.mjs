// Verifies server module layout, VERSION agreement, current-sandbox store round-tripping, and cleanup().
// Build first: npm run build (the SDK and this server), then npm test -w mcp
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { Sandboxes } from "@quietrobot/sandboxes";
import { VERSION, createServer } from "../dist/server.js";

const mcpRoot = fileURLToPath(new URL("..", import.meta.url));

function fakeApi() {
  const destroyed = [];
  const durable = new Map();
  let seq = 0;
  const json = (status, body) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  const fetch = async (url, init = {}) => {
    const path = new URL(url).pathname.replace(/^\/api\/v1/, "");
    const method = init.method ?? "GET";
    const body = init.body ? JSON.parse(init.body) : undefined;
    if (path === "/sandboxes" && method === "POST") {
      const id = `sbx_${++seq}`;
      durable.set(id, !body?.ephemeral);
      return json(201, { id, status: "running", region: "us", durable: durable.get(id) });
    }
    const del = /^\/sandboxes\/([^/]+)$/.exec(path);
    if (del && method === "DELETE") {
      destroyed.push(del[1]);
      return json(200, { id: del[1], status: "stopped" });
    }
    if (del && method === "GET") {
      return json(200, { id: del[1], status: "running", region: "us", durable: durable.get(del[1]) ?? true });
    }
    return json(404, { error: { code: "not_found", message: "no" } });
  };
  return { destroyed, fetch };
}

test("VERSION matches mcp/package.json", () => {
  const pkg = JSON.parse(readFileSync(join(mcpRoot, "package.json"), "utf8"));
  assert.equal(VERSION, pkg.version);
});

test("server.ts delegates all tool registrations to tool-groups/ with unique names", async () => {
  const serverSrc = readFileSync(join(mcpRoot, "src/server.ts"), "utf8");
  assert.equal((serverSrc.match(/\.registerTool\(/g) ?? []).length, 0, "server.ts should not register tools directly");

  const groupsDir = join(mcpRoot, "src/tool-groups");
  const files = readdirSync(groupsDir).filter((f) => f.endsWith(".ts")).sort();
  assert.ok(files.length >= 2, "expected multiple modules in src/tool-groups/");

  const seen = new Map();
  for (const file of files) {
    const src = readFileSync(join(groupsDir, file), "utf8");
    for (const m of src.matchAll(/\.registerTool\(\s*"([^"]+)"/g)) {
      assert.ok(!seen.has(m[1]), `duplicate tool ${m[1]} in ${seen.get(m[1])} and ${file}`);
      seen.set(m[1], file);
    }
  }

  const api = fakeApi();
  const { server } = createServer({ client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch: api.fetch }), keep: true });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await server.connect(a);
  const client = new Client({ name: "layout-test", version: "1" });
  await client.connect(b);
  const listed = (await client.listTools()).tools.map((t) => t.name);
  assert.equal(new Set(listed).size, listed.length, "listed tools must be unique");
  const loopTools = ["pause_sandbox", "resume_sandbox", "destroy_sandbox"];
  for (const name of loopTools) {
    assert.ok(listed.includes(name), `expected lifecycle tool ${name} in listTools()`);
    assert.ok(!seen.has(name), `lifecycle tool ${name} should be registered via the lifecycle loop, not duplicated`);
  }
  assert.equal(seen.size + loopTools.length, listed.length, "expected every listed tool to be accounted for in src/tool-groups/");
  await client.close();
  await server.close();
});

test("current store round-trips across create_sandbox and destroy_sandbox, and cleanup destroys only ephemeral sandboxes", async () => {
  const api = fakeApi();
  let stored = undefined;
  let gets = 0;
  const sets = [];
  const { server, cleanup } = createServer({
    client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch: api.fetch }),
    keep: false,
    current: {
      async get() {
        gets += 1;
        return stored;
      },
      async set(id) {
        stored = id;
        sets.push(id);
      },
    },
  });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await server.connect(a);
  const client = new Client({ name: "lifecycle-test", version: "1" });
  await client.connect(b);

  const saved = JSON.parse((await client.callTool({ name: "create_sandbox", arguments: {} })).content[0].text);
  assert.equal(saved.id, "sbx_1");
  assert.equal(stored, "sbx_1");

  const eph = JSON.parse((await client.callTool({ name: "create_sandbox", arguments: { ephemeral: true } })).content[0].text);
  assert.equal(eph.id, "sbx_2");
  assert.equal(stored, "sbx_2");

  const eph2 = JSON.parse((await client.callTool({ name: "create_sandbox", arguments: { ephemeral: true } })).content[0].text);
  assert.equal(eph2.id, "sbx_3");
  assert.equal(stored, "sbx_3");

  const destroyed = JSON.parse((await client.callTool({ name: "destroy_sandbox", arguments: {} })).content[0].text);
  assert.equal(destroyed.id, "sbx_3");
  assert.equal(stored, undefined);
  assert.deepEqual(sets, ["sbx_1", "sbx_2", "sbx_3", undefined]);
  assert.equal(gets, 0, "create_sandbox sets current directly without calling store.get()");

  await cleanup();
  assert.deepEqual(api.destroyed, ["sbx_3", "sbx_2"], "cleanup should destroy remaining ephemeral sandboxes and leave saved sbx_1 alone");

  await client.close();
  await server.close();
});

// Tools that publish something, type a saved credential, hand out a signed-in link or write to a person
// are marked destructive, so a client that auto-approves quiet tools still asks before running them.
test("tools with outside effects are not marked harmless", async () => {
  const { server } = createServer({ client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch: async () => new Response("{}") }), keep: true });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await server.connect(a);
  const c = new Client({ name: "test", version: "1" });
  await c.connect(b);
  const tools = Object.fromEntries((await c.listTools()).tools.map((t) => [t.name, t]));
  for (const name of ["expose_port", "fill_login", "fill_card", "open_editor", "open_t3_code", "open_screens", "contact_support", "reply_to_support", "destroy_sandboxes"]) {
    assert.equal(tools[name].annotations.destructiveHint, true, name);
  }
});
