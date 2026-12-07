// files.write: a large file goes in parts, and is sent whole to a server or
// sandbox from before parts. Build first: npm run build -w typescript.
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes } from "../dist/index.js";

const MiB = 1024 * 1024;
const bytes = (n) => Uint8Array.from({ length: n }, (_, i) => (i * 7) % 251);

/** A stand-in API that keeps one file. `parts`: it writes ?offset= parts and echoes the offset; else it ignores it. */
async function server({ parts = true } = {}) {
  const calls = [];
  let file = new Uint8Array(0);
  const json = (b) => new Response(JSON.stringify(b), { status: 200, headers: { "content-type": "application/json" } });
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    if ((init.method ?? "GET") === "GET") return json({ id: "sbx_1", status: "running" });
    const body = new Uint8Array(await new Response(init.body).arrayBuffer());
    const off = u.searchParams.get("offset");
    calls.push(off === null ? "whole" : `part@${off / MiB}MiB`);
    if (off === null || !parts) file = body;
    else {
      const next = new Uint8Array(Number(off) + body.length);
      next.set(file.subarray(0, Number(off)));
      next.set(body, Number(off));
      file = next;
    }
    return json({ path: "/home/sandbox/f", bytes: body.length, ...(off !== null && parts ? { offset: Number(off), size: file.length } : {}) });
  };
  const sbx = await new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }).get("sbx_1");
  return { calls, file: () => file, sbx };
}

test("a file up to 8 MiB goes in one request", async () => {
  const s = await server();
  const data = bytes(8 * MiB);
  assert.deepEqual(await s.sbx.files.write("f", data), { path: "/home/sandbox/f", bytes: 8 * MiB });
  assert.deepEqual(s.calls, ["whole"]);
  assert.deepEqual(s.file(), data);
});

test("a larger file goes in 8 MiB parts, in order", async () => {
  const s = await server();
  const data = bytes(20 * MiB + 5);
  assert.deepEqual(await s.sbx.files.write("f", data.buffer), { path: "/home/sandbox/f", bytes: data.length });
  assert.deepEqual(s.calls, ["part@0MiB", "part@8MiB", "part@16MiB"]);
  assert.deepEqual(s.file(), data);
});

test("a server or sandbox from before parts gets the file whole", async () => {
  const s = await server({ parts: false });
  const data = bytes(10 * MiB);
  await s.sbx.files.write("f", data);
  assert.deepEqual(s.calls, ["part@0MiB", "whole"]);
  assert.deepEqual(s.file(), data);
});
