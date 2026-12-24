// idempotencyKey on create, createMany, exec and fork goes out as the Idempotency-Key header, never in the body,
// and no key sends no header. Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes } from "../dist/index.js";

function fake() {
  const calls = [];
  const fetch = async (url, init = {}) => {
    const path = new URL(url).pathname.replace(/^\/api\/v1/, "");
    calls.push({ path, key: init.headers["Idempotency-Key"], body: init.body ? JSON.parse(init.body) : undefined });
    const out = path.endsWith("/exec")
      ? { id: "exe_1", status: "completed", exitCode: 0, stdout: "", stderr: "" }
      : path === "/sandboxes/batch"
        ? { sandboxes: [{ id: "sbx_1", status: "running" }] }
        : path.endsWith("/fork")
          ? { snapshot: null, sandboxes: [], errors: [] }
          : { id: "sbx_1", status: "running" };
    return new Response(JSON.stringify(out), { status: 201, headers: { "content-type": "application/json" } });
  };
  return { calls, client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }) };
}

test("the key travels as a header, not in the body", async () => {
  const { calls, client } = fake();
  const s = await client.create({ name: "a", idempotencyKey: "k-create" });
  await client.createMany(2, { name: "b", idempotencyKey: "k-batch" });
  await s.exec("echo hi", { idempotencyKey: "k-exec" });
  const fork = await s.fork({ count: 2, idempotencyKey: "k-fork" });
  assert.equal(fork.snapshot, null); // no snapshotId was named, so there is none to hand back
  assert.deepEqual(calls.map((c) => [c.path, c.key]), [
    ["/sandboxes", "k-create"],
    ["/sandboxes/batch", "k-batch"],
    ["/sandboxes/sbx_1/exec", "k-exec"],
    ["/sandboxes/sbx_1/fork", "k-fork"],
  ]);
  assert.deepEqual(calls[0].body, { name: "a" });
  assert.deepEqual(calls[1].body, { count: 2, sandbox: { name: "b" } });
  assert.deepEqual(calls[3].body, { count: 2 });
});

test("without a key no header is sent", async () => {
  const { calls, client } = fake();
  await client.create({ name: "a" });
  assert.equal(calls[0].key, undefined);
});

test("runCode: the second cell run gets its own key, the kernel copy none", async () => {
  const calls = [];
  let n = 0;
  const fetch = async (url, init = {}) => {
    const path = new URL(url).pathname.replace(/^\/api\/v1/, "");
    calls.push({ path, key: init.headers["Idempotency-Key"] });
    const out = path.endsWith("/exec")
      ? { id: "exe_1", status: "completed", exitCode: 0, stdout: n++ === 0 ? "QR_NO_KERNEL\n" : n === 2 ? "" : '{"stdout":"","stderr":"","results":[],"error":null}\n', stderr: "" }
      : { id: "sbx_1", status: "running" };
    return new Response(JSON.stringify(out), { status: 201, headers: { "content-type": "application/json" } });
  };
  const client = new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch });
  const s = await client.create({ name: "a" });
  await s.runCode("1+1", { idempotencyKey: "k-code" });
  const keys = calls.filter((c) => c.path.endsWith("/exec")).map((c) => c.key);
  assert.deepEqual(keys, ["k-code", undefined, "k-code:cell-2"]);
});

test("exec: a retry whose first answer is not kept reads the execution by id", async () => {
  const calls = [];
  const fetch = async (url, init = {}) => {
    const path = new URL(url).pathname.replace(/^\/api\/v1/, "");
    calls.push(`${init.method ?? "GET"} ${path}`);
    if (path.endsWith("/exec")) {
      const err = { error: { code: "idempotency_replay_not_stored", message: "The first request finished. Read it at GET /v1/executions/exe_7.", executionId: "exe_7" } };
      return new Response(JSON.stringify(err), { status: 409, headers: { "content-type": "application/json" } });
    }
    if (path === "/executions/exe_7") return new Response(JSON.stringify({ id: "exe_7", status: "completed", exitCode: 0, stdout: "hi\n", stderr: "" }), { status: 200, headers: { "content-type": "application/json" } });
    return new Response(JSON.stringify({ id: "sbx_1", status: "running" }), { status: 201, headers: { "content-type": "application/json" } });
  };
  const client = new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch });
  const s = await client.create({ name: "a" });
  const e = await s.exec("echo hi", { idempotencyKey: "k" });
  assert.equal(e.stdout, "hi\n");
  assert.ok(calls.includes("GET /executions/exe_7"));
});
