// run_code's figures: shown when they fit in an answer, saved in the sandbox when they don't.
// Build first: npm run build (the SDK and this server), then npm test -w mcp
import { test } from "node:test";
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { Sandboxes } from "@quietrobot/sandboxes";
import { createServer } from "../dist/server.js";

async function runCode(pngs, args = {}) {
  const json = (body) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  const written = [];
  const ran = [];
  const answer = { stdout: "", stderr: "", results: pngs.map((png) => ({ text: "<Figure>", png })), error: null };
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    if (u.pathname.endsWith("/files") && init.method === "PUT") {
      const path = `/home/sandbox/${u.searchParams.get("path")}`;
      const bytes = (await new Response(init.body).arrayBuffer()).byteLength;
      written.push({ path, bytes });
      return json({ path, bytes });
    }
    if (u.pathname.endsWith("/exec")) ran.push(JSON.parse(init.body).cmd);
    if (u.pathname.endsWith("/exec")) return json({ id: "exe_1", sandboxId: "sbx_1", status: "completed", exitCode: 0, stdout: JSON.stringify(answer), stderr: "" });
    return json({ id: "sbx_1", status: "running", durable: true });
  };
  const { server } = createServer({ client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }), keep: true });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await server.connect(a);
  const c = new Client({ name: "test", version: "1" });
  await c.connect(b);
  return { content: (await c.callTool({ name: "run_code", arguments: { sandboxId: "sbx_1", code: "1", ...args } })).content, written, ran };
}

test("figures that fit are images, and the one that doesn't is a file the answer names", async () => {
  const small = "a".repeat(1000), big = "a".repeat(4_000_000);
  const { content, written } = await runCode([small, big, small]);
  assert.deepEqual(content.map((x) => x.type), ["text", "image", "text", "image"]);
  assert.deepEqual(written, [{ path: "/home/sandbox/figure-exe_1-2.png", bytes: 3_000_000 }]);
  assert.match(content[2].text, /image 2: 3\.0 MB, too large.*saved at \/home\/sandbox\/figure-exe_1-2\.png/);
});

test("a picture that isn't a string is told as text", async () => {
  const { content } = await runCode([["aaaa", { width: 9 }]]);
  assert.deepEqual(content, [{ type: "text", text: "[result]\n<Figure>" }]);
});

test("a cell runs in the context it names", async () => {
  assert.match((await runCode([], { context: "second" })).ran[0], / run second <</);
  assert.match((await runCode([])).ran[0], / run <</);
});
