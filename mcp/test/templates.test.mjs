// build_template and check_template against an API that answers from memory.
// Build first: npm run build (the SDK and this server), then npm test -w mcp
import { test } from "node:test";
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { Sandboxes } from "@quietrobot/sandboxes";
import { createServer } from "../dist/server.js";

test("a template is built, built again under the same name, and followed", async () => {
  const calls = [];
  let made = false;
  const build = { id: "tbl_1", status: "failed", error: "npm: exit code 1", log: `${"x".repeat(5000)}end` };
  const fetch = async (url, init) => {
    const at = `${init.method} ${new URL(url).pathname.replace("/api/v1", "")}`;
    calls.push([at, init.body && JSON.parse(init.body)]);
    if (at === "POST /templates" && made) return Response.json({ error: { code: "conflict", message: "taken" } }, { status: 409 });
    made = true;
    if (at.endsWith("/builds")) return Response.json({ build: { ...build, status: "queued" }, warnings: [] });
    return Response.json(at.startsWith("GET /template-builds") ? build : { id: "tpl_1", name: "mine", status: "building", base: null, image: "node:24", builds: [build] });
  };
  const { server } = createServer({ client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }), keep: true });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await server.connect(a);
  const client = new Client({ name: "templates-test", version: "1" });
  await client.connect(b);
  const call = async (name, args) => JSON.parse((await client.callTool({ name, arguments: args })).content[0].text);

  const asked = { name: "mine", dockerfile: "FROM node:24", start: { cmd: "npm start", port: 3000 }, cpus: 2 };
  assert.equal((await call("build_template", asked)).status, "building");
  assert.deepEqual(calls.at(-1), ["POST /templates", asked]);
  assert.equal((await call("build_template", asked)).rebuilding, true);
  assert.deepEqual(calls.slice(-2), [["PATCH /templates/mine", { cpus: 2 }], ["POST /templates/mine/builds", { dockerfile: "FROM node:24", start: asked.start }]]);
  const before = calls.length;
  for (const name of ["3d-render", "a", "a".repeat(49)]) {
    const refused = await client.callTool({ name: "build_template", arguments: { ...asked, name } }).catch((e) => ({ isError: true, content: [{ text: e.message }] }));
    assert.ok(refused.isError && /Invalid|pattern/i.test(refused.content[0].text) && calls.length === before, name);
  }
  const r = await call("check_template", { name: "mine" });
  assert.deepEqual([r.from, r.build.status, r.build.error, r.build.log.length, r.build.log.endsWith("end")], ["node:24", "failed", "npm: exit code 1", 4000, true]);
  await client.close();
  await server.close();
});
