// snapshot_sandbox saves the files, the memory or the whole disk, and create_sandbox starts from a disk snapshot
// without naming a template or a region, which follow from it.
// Build first: npm run build (the SDK and this server), then npm test -w mcp
import { test } from "node:test";
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { Sandboxes } from "@quietrobot/sandboxes";
import { createServer } from "../dist/server.js";

async function connect() {
  const sent = [];
  const fetch = async (url, init) => {
    const { pathname } = new URL(url);
    if (init?.method === "POST") sent.push(JSON.parse(init.body));
    const body = pathname.endsWith("/snapshots") ? { id: "dsk_1", kind: "disk", expiresAt: null } : { id: "sbx_1", status: "running", durable: true };
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  };
  const { server } = createServer({ client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }), keep: true });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await server.connect(a);
  const c = new Client({ name: "test", version: "1" });
  await c.connect(b);
  return { sent, call: (name, args) => c.callTool({ name, arguments: args }) };
}

test("snapshot_sandbox sends disk or memory only when asked", async () => {
  const { sent, call } = await connect();
  const r = await call("snapshot_sandbox", { sandboxId: "sbx_1", name: "tools", disk: true });
  assert.equal(JSON.parse(r.content[0].text).kind, "disk");
  await call("snapshot_sandbox", { sandboxId: "sbx_1", memory: true });
  await call("snapshot_sandbox", { sandboxId: "sbx_1", name: "files", disk: false });
  assert.deepEqual(sent, [{ name: "tools", disk: true }, { memory: true }, { name: "files" }]);
});

test("create_sandbox from a disk snapshot names no template or region of its own", async () => {
  const { sent, call } = await connect();
  await call("create_sandbox", { snapshotId: "dsk_1", cpus: 4 });
  assert.deepEqual([sent[0].snapshotId, sent[0].cpus], ["dsk_1", 4]);
  assert.ok(!("template" in sent[0]) && !("region" in sent[0]) && !("memoryMb" in sent[0]));
});
