// list()'s filters, and what runCode() makes of a cell's command: an answer on the line, one in a file, one cut off by
// its time limit, and no answer. (The kernel itself is tested in python/tests/test_kernel.py.)
// Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes } from "../dist/index.js";

const json = (body) => new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });

async function run(execution, file, opts = {}) {
  const read = [], removed = [];
  const fetch = async (url, init) => {
    const u = new URL(url);
    if (u.pathname.endsWith("/files")) {
      if (init?.method === "DELETE") {
        removed.push(u.searchParams.get("path"));
        return json({});
      }
      read.push(u.searchParams.get("path"));
      return new Response(file);
    }
    if (u.pathname.endsWith("/exec")) return json({ id: "exe_1", status: "completed", exitCode: 0, stdout: "", stderr: "", ...execution });
    return json({ id: "sbx_1", status: "running" });
  };
  const s = await new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }).get("sbx_1");
  return { r: await s.runCode("1", { timeoutMs: 4000, ...opts }), read, removed };
}
const answer = { stdout: "hi\n", stderr: "", results: [], error: null };

test("an answer on the line is used as it is", async () => {
  const { r, read } = await run({ stdout: JSON.stringify(answer) + "\n" });
  assert.equal(r.stdout, "hi\n");
  assert.equal(r.execution.id, "exe_1");
  assert.deepEqual(read, []);
});

test("a long answer is read from the file the line names", async () => {
  const long = { ...answer, stdout: "a".repeat(100_000) };
  const { r, read } = await run({ stdout: '{"file": "/home/sandbox/.qr/reply-1.json"}\n' }, JSON.stringify(long));
  assert.equal(r.stdout.length, 100_000);
  assert.deepEqual(read, ["/home/sandbox/.qr/reply-1.json"]);
});

test("the file is removed once read, unless a retry may read it again", async () => {
  const line = { stdout: '{"file": "/home/sandbox/.qr/reply-1.json"}\n' };
  assert.deepEqual((await run(line, JSON.stringify(answer))).removed, ["/home/sandbox/.qr/reply-1.json"]);
  assert.deepEqual((await run(line, JSON.stringify(answer), { idempotencyKey: "k" })).removed, []);
});

test("a cell past its time limit is a TimeoutError that says what to do", async () => {
  const { r } = await run({ timedOut: true, exitCode: 137 });
  assert.equal(r.error.name, "TimeoutError");
  assert.match(r.error.value, /4 s limit.*timeoutMs/);
});

test("no answer at all is a KernelError with what the command printed", async () => {
  const { r } = await run({ exitCode: 127, stderr: "sh: python3: not found\n" });
  assert.deepEqual([r.error.name, r.error.value], ["KernelError", "sh: python3: not found"]);
});

test("list() sends a status, or several with metadata and a limit", async () => {
  const urls = [];
  const c = new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch: async (u) => (urls.push(new URL(u).search), json({ sandboxes: [] })) });
  await c.list();
  await c.list("running");
  await c.list({ status: ["running", "paused"], metadata: { task: "a b", url: "x=y" }, limit: 5 });
  assert.deepEqual(urls, ["", "?status=running", "?status=running%2Cpaused&limit=5&metadata=task%3Da%20b&metadata=url%3Dx%3Dy"]);
});
