// Agent Preview: previewCommand asks for the command with preview: true and waits for the report, never for the approval.
// Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes } from "../dist/index.js";

const preview = (status) => ({ preview: { id: "prv_1", executionId: "exe_1", sandboxId: "sbx_1", status, verdict: status === "ready" ? "changes" : null, headline: status === "ready" ? "Deletes 2 files." : null } });

function fake(answers) {
  const calls = [];
  const fetch = async (url, init = {}) => {
    const path = new URL(url).pathname.replace(/^\/api\/v1/, "");
    calls.push([init.method ?? "GET", path, init.body ? JSON.parse(init.body) : undefined]);
    const [status, body] = path.endsWith("/exec") ? [202, { id: "exe_1", status: "pending_approval" }] : path.endsWith("/preview") ? answers.shift() : [200, { id: "sbx_1", status: "running" }];
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  };
  return { calls, client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }) };
}

test("a command is asked for with preview, and its report is waited for", async () => {
  const none = [404, { error: { code: "no_preview", message: "This command hasn't been previewed" } }];
  const { calls, client } = fake([none, [200, preview("running")], [200, preview("ready")]]);
  const s = await client.get("sbx_1");
  const r = await s.previewCommand("rm -rf build", { stdin: "y\n" });
  assert.equal(r.execution.status, "pending_approval");
  assert.equal(r.preview.headline, "Deletes 2 files.");
  assert.deepEqual(calls[1], ["POST", "/sandboxes/sbx_1/exec", { cmd: "rm -rf build", stdin: "y\n", preview: true }]);
  assert.deepEqual(calls.slice(2).map((c) => c.slice(0, 2)), Array(3).fill(["GET", "/executions/exe_1/preview"]));
});

test("a held command is previewed by its id; a refusal is thrown", async () => {
  const { calls, client } = fake([[202, preview("running")], [403, { error: { code: "plan_limit", message: "Agent Preview is on Pro" } }]]);
  assert.equal((await client.previewExecution("exe_1", { waitMs: 0 })).status, "running");
  assert.deepEqual(calls[0].slice(0, 2), ["POST", "/executions/exe_1/preview"]);
  await assert.rejects(client.previewExecution("exe_1"), (e) => e.code === "plan_limit");
});
