// A command its sandbox's network rules stopped: what the agent is told.
// Build first: npm run build (the SDK and this server), then npm test -w mcp
import { test } from "node:test";
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { Sandboxes } from "@quietrobot/sandboxes";
import { createServer } from "../dist/server.js";

const network = { blocked: [{ host: "deb.debian.org", port: 80 }], help: "Blocked by this sandbox's network rules: deb.debian.org." };

async function connect(execution) {
  const json = (body) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  let reads = 0;
  const fetch = async (url, init = {}) => {
    const path = new URL(url).pathname.replace(/^\/api\/v1/, "");
    if (path.endsWith("/output")) return json({ stdout: "", stderr: "E: Failed", out: 0, err: 9, missed: 0, done: true, exitCode: 100, timedOut: false });
    // Running when first read, and once more after its output ended: the record is finished just after.
    if (path.startsWith("/executions/")) return json(reads++ > 1 ? execution : { ...execution, status: "running", exitCode: null, network: null });
    if (init.method === "POST" && path.endsWith("/exec")) return json(execution);
    return json({ id: "sbx_1", status: "running", durable: true });
  };
  const { server } = createServer({ client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }), keep: true });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await server.connect(a);
  const c = new Client({ name: "test", version: "1" });
  await c.connect(b);
  return async (name, args) => JSON.parse((await c.callTool({ name, arguments: args })).content[0].text);
}

const ran = { id: "exe_1", sandboxId: "sbx_1", status: "completed", cmd: "apt-get update", exitCode: 100, stdout: "", stderr: "E: Failed", timedOut: false };

test("run_command and get_command pass on which site was blocked", async () => {
  const call = await connect({ ...ran, network });
  assert.deepEqual((await call("run_command", { sandboxId: "sbx_1", command: "apt-get update" })).network, network);
  assert.deepEqual((await call("get_command", { executionId: "exe_1" })).network, network, "read as it ended");
  assert.deepEqual((await call("get_command", { executionId: "exe_1" })).network, network, "read after it ended");
});

test("nothing is said when nothing was blocked", async () => {
  const call = await connect({ ...ran, exitCode: 0, network: null });
  assert.ok(!("network" in (await call("run_command", { sandboxId: "sbx_1", command: "true" }))));
});
