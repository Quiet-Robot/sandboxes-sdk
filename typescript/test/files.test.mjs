// files.write sends a file over 8 MiB in parts, one after another (?offset=), against an
// in-memory fetch. Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes, FILE_PART_BYTES } from "../dist/index.js";

function fake() {
  const calls = [];
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    const path = u.pathname.replace(/^\/api\/v1/, "");
    const size = init.body ? (typeof init.body === "string" ? init.body.length : init.body.byteLength) : 0;
    calls.push({ method: init.method ?? "GET", path, offset: u.searchParams.get("offset"), size });
    const out = path === "/sandboxes/sbx_1" ? { id: "sbx_1", status: "running" } : { path: "/home/sandbox/f.bin", bytes: size };
    return new Response(JSON.stringify(out), { status: 200, headers: { "content-type": "application/json" } });
  };
  return { calls, client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }) };
}

test("a small file goes in one request with no offset", async () => {
  const { calls, client } = fake();
  const sb = await client.get("sbx_1");
  const r = await sb.files.write("f.bin", "hello");
  const puts = calls.filter((c) => c.method === "PUT");
  assert.deepEqual(puts.map((c) => [c.offset, c.size]), [[null, 5]]);
  assert.equal(r.bytes, 5);
});

test("a 20 MiB file goes in three parts, in order, each at the byte the last ended", async () => {
  const { calls, client } = fake();
  const sb = await client.get("sbx_1");
  const data = new Uint8Array(20 * 1024 * 1024);
  const r = await sb.files.write("f.bin", data);
  const puts = calls.filter((c) => c.method === "PUT");
  assert.deepEqual(puts.map((c) => [Number(c.offset), c.size]), [
    [0, FILE_PART_BYTES],
    [FILE_PART_BYTES, FILE_PART_BYTES],
    [2 * FILE_PART_BYTES, 20 * 1024 * 1024 - 2 * FILE_PART_BYTES],
  ]);
  assert.deepEqual(r, { path: "/home/sandbox/f.bin", bytes: data.length });
});
