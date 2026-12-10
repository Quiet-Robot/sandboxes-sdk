// Writing a file: whole when small, in parts when large, against an in-memory fetch that records each call.
// Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes } from "../dist/index.js";

const MIB = 1024 * 1024;

/** A client whose sandbox takes parts, or (old: true) answers like an image from before them. */
async function sandbox({ old = false } = {}) {
  const calls = [];
  const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    const p = u.pathname.replace(/^\/api\/v1/, "");
    if (!p.endsWith("/files")) return json({ id: "sbx_1", status: "running" });
    const bytes = typeof init.body === "string" ? Buffer.byteLength(init.body) : init.body.byteLength;
    const offset = u.searchParams.get("offset");
    calls.push({ offset: offset === null ? null : Number(offset), bytes, first: typeof init.body === "string" ? init.body.charCodeAt(0) : init.body[0] });
    if (old && Number(offset) > 0) return json({ error: { code: "offset_unsupported", message: "This sandbox's image predates writing a file in parts" } }, 409);
    return json({ path: "/home/sandbox/big.bin", bytes, ...(offset === null ? {} : { offset: Number(offset), size: Number(offset) + bytes }) });
  };
  const client = new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch });
  return { calls, sbx: await client.get("sbx_1") };
}

test("a file of 8 MiB or less is one request, with no offset", async () => {
  const { calls, sbx } = await sandbox();
  assert.deepEqual(await sbx.files.write("a.txt", "hello"), { path: "/home/sandbox/big.bin", bytes: 5 });
  await sbx.files.write("b.bin", new Uint8Array(8 * MIB));
  assert.deepEqual(calls.map((c) => [c.offset, c.bytes]), [[null, 5], [null, 8 * MIB]]);
});

test("a larger file goes in 8 MiB parts, in order, and the answer counts the whole file", async () => {
  const { calls, sbx } = await sandbox();
  const data = new Uint8Array(20 * MIB);
  data[0] = 1;
  data[8 * MIB] = 2;
  data[16 * MIB] = 3;
  assert.deepEqual(await sbx.files.write("big.bin", data), { path: "/home/sandbox/big.bin", bytes: 20 * MIB });
  assert.deepEqual(calls, [
    { offset: 0, bytes: 8 * MIB, first: 1 },
    { offset: 8 * MIB, bytes: 8 * MIB, first: 2 },
    { offset: 16 * MIB, bytes: 4 * MIB, first: 3 },
  ]);
  calls.length = 0;
  await sbx.files.write("big.bin", data.buffer);
  assert.deepEqual(calls.map((c) => c.offset), [0, 8 * MIB, 16 * MIB]);
});

test("a string is measured in bytes, not characters", async () => {
  const { calls, sbx } = await sandbox();
  // 3 million three-byte characters: 9 MB, over one part, though far fewer than 8 Mi characters.
  const r = await sbx.files.write("text.txt", "€".repeat(3_000_000));
  assert.equal(r.bytes, 9_000_000);
  assert.deepEqual(calls.map((c) => [c.offset, c.bytes]), [[0, 8 * MIB], [8 * MIB, 9_000_000 - 8 * MIB]]);
  calls.length = 0;
  // 4 million one-byte characters could be 12 MB by the quick count, and are 4 MB: one request.
  await sbx.files.write("ascii.txt", "a".repeat(4_000_000));
  assert.deepEqual(calls.map((c) => [c.offset, c.bytes]), [[null, 4_000_000]]);
});

test("a sandbox from before parts gets the file whole", async () => {
  const { calls, sbx } = await sandbox({ old: true });
  assert.deepEqual(await sbx.files.write("big.bin", new Uint8Array(20 * MIB)), { path: "/home/sandbox/big.bin", bytes: 20 * MIB });
  assert.deepEqual(calls.map((c) => [c.offset, c.bytes]), [[0, 8 * MIB], [8 * MIB, 8 * MIB], [null, 20 * MIB]]);
});
