// A call given no sandboxId names the sandbox it started, and the runner report leaves out each job's steps.
// Build first: npm run build (the SDK and this server), then npm test -w mcp
import { test } from "node:test";
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { Sandboxes } from "@quietrobot/sandboxes";
import { createServer } from "../dist/server.js";

const ANSWERS = [
  [/\/exec$/, { id: "exe_1", sandboxId: "sbx_new", status: "completed", exitCode: 0, stdout: JSON.stringify({ stdout: "", stderr: "", results: [{ text: "42" }], error: null }), stderr: "" }],
  [/\/files$/, { path: "/home/sandbox/a.txt", bytes: 5 }],
  [/\/github-runners\/summary$/, { jobs: 1 }],
  [/\/github-runners\/jobs$/, { jobs: [{ id: "ghj_1", status: "done", costUsd: 0.01, steps: [{ name: "Set up job", seconds: 3 }] }] }],
  [/\/github-runners$/, { pools: [] }],
  [/./, { id: "sbx_new", status: "running", durable: true }],
];

async function connect({ failing } = {}) {
  const fetch = async (url) => {
    const { pathname } = new URL(url);
    if (failing?.test(pathname)) return new Response(JSON.stringify({ error: { code: "not_found", message: "No such file" } }), { status: 404 });
    const [, body] = ANSWERS.find(([path]) => path.test(pathname));
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  };
  const { server } = createServer({ client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }), keep: true });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await server.connect(a);
  const c = new Client({ name: "test", version: "1" });
  await c.connect(b);
  return async (name, args) => (await c.callTool({ name, arguments: args })).content.map((x) => x.text);
}

test("run_code names the sandbox it started, once", async () => {
  const call = await connect();
  const first = await call("run_code", { code: "42" });
  assert.equal(first[0], "[result]\n42");
  assert.match(first[1], /Started a new sandbox for this call: sbx_new\./);
  assert.deepEqual(await call("run_code", { code: "42" }), ["[result]\n42"]);
});

test("write_file names the sandbox it started, and stays quiet when given one", async () => {
  assert.match((await (await connect())("write_file", { path: "a.txt", content: "hello" })).join("\n"), /sbx_new/);
  assert.doesNotMatch((await (await connect())("write_file", { sandboxId: "sbx_new", path: "a.txt", content: "hello" })).join("\n"), /Started a new sandbox/);
});

test("a call that fails after starting a sandbox still names it", async () => {
  const [error, started] = await (await connect({ failing: /\/files$/ }))("read_file", { path: "missing.txt" });
  assert.match(error, /not_found/);
  assert.match(started, /Started a new sandbox for this call: sbx_new\./);
});

test("github_runners_report leaves out each job's steps", async () => {
  const [report] = await (await connect())("github_runners_report", {});
  assert.deepEqual(JSON.parse(report).jobs, [{ id: "ghj_1", status: "done", costUsd: 0.01 }]);
});
