// One project tried several ways, against an in-memory fetch that records each call.
// Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes } from "../dist/index.js";

function fake(answers) {
  const calls = [];
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    calls.push({ call: `${init.method} ${u.pathname.replace(/^\/api\/v1/, "")}${u.search}`, body: init.body && JSON.parse(init.body), key: init.headers["Idempotency-Key"] });
    return new Response(JSON.stringify(answers.length > 1 ? answers.shift() : answers[0]), { status: 200, headers: { "content-type": "application/json" } });
  };
  return { calls, tries: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }).tries };
}

const doing = (...ways) => ({ try: { id: "try_1", status: "open", ways: ways.map((status) => ({ status })) } });

test("start, list, get, stop, keep and close", async () => {
  const { calls, tries } = fake([{ ...doing("done"), tries: [], folder: "app" }]);
  assert.equal((await tries.start("sbx_1", { task: "Redesign", ways: ["Bold", { direction: "Quiet", agent: "codex" }], idempotencyKey: "k1" })).id, "try_1");
  assert.deepEqual(await tries.list("sbx_1"), []);
  await tries.get("try_1");
  await tries.get("try_1", { diff: true });
  await tries.stop("try_1", 2);
  assert.equal((await tries.keep("try_1", 2, { beside: true })).folder, "app");
  await tries.close("try_1");
  await tries.close("try_1", { keepSandboxes: true });
  assert.deepEqual(calls.map((c) => c.call), [
    "POST /sandboxes/sbx_1/tries",
    "GET /sandboxes/sbx_1/tries",
    "GET /tries/try_1",
    "GET /tries/try_1?diff=true",
    "POST /tries/try_1/stop",
    "POST /tries/try_1/keep",
    "DELETE /tries/try_1",
    "DELETE /tries/try_1?keepSandboxes=true",
  ]);
  assert.deepEqual(calls[0].body, { task: "Redesign", ways: ["Bold", { direction: "Quiet", agent: "codex" }] });
  assert.equal(calls[0].key, "k1");
  assert.deepEqual(calls[5].body, { way: 2, beside: true });
});

test("wait ends once no agent is working, also when one waits for approval", async () => {
  const { calls, tries } = fake([doing("working", "done"), doing("waiting", "done")]);
  assert.equal((await tries.wait("try_1", { pollMs: 1 })).ways[0].status, "waiting");
  assert.equal(calls.length, 2);
  await assert.rejects(fake([doing("working")]).tries.wait("try_1", { timeoutMs: -1 }), { code: "try_timeout" });
});
