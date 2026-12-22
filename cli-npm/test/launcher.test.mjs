import { test } from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, statSync, existsSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { ensure, sumFor, target } from "../bin/qr.js";

test("picks the release file for each platform", () => {
  assert.equal(target("linux", "x64"), "qr-linux-x64");
  assert.equal(target("linux", "arm64"), "qr-linux-arm64");
  assert.equal(target("darwin", "arm64"), "qr-macos-arm64");
  assert.equal(target("darwin", "x64"), "qr-macos-x64");
  assert.equal(target("win32", "x64"), "qr-windows-x64.exe");
  assert.equal(target("win32", "arm64"), "qr-windows-x64.exe");
  assert.equal(target("freebsd", "x64"), null);
});

test("reads SHA256SUMS.txt in both sha256sum styles", () => {
  const s = "aaa  qr-linux-x64\nBBB *qr-windows-x64.exe\n";
  assert.equal(sumFor(s, "qr-linux-x64"), "aaa");
  assert.equal(sumFor(s, "qr-windows-x64.exe"), "bbb");
  assert.equal(sumFor(s, "qr-macos-x64"), null);
});

async function release(files) {
  const server = http.createServer((req, res) => {
    const body = files[req.url.slice(1)];
    res.writeHead(body === undefined ? 404 : 200);
    res.end(body);
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  return { base: `http://127.0.0.1:${server.address().port}`, close: () => server.close() };
}

test("downloads once, checks the sum, keeps it executable", async () => {
  const bin = Buffer.from("#!/bin/sh\necho hi\n");
  const asset = target();
  const r = await release({ [asset]: bin, "SHA256SUMS.txt": `${createHash("sha256").update(bin).digest("hex")}  ${asset}\n` });
  try {
    const dir = mkdtempSync(join(tmpdir(), "qr-cache-"));
    const logs = [];
    const path = await ensure({ base: r.base, dir, log: (m) => logs.push(m) });
    assert.deepEqual(readFileSync(path), bin);
    if (process.platform !== "win32") assert.ok(statSync(path).mode & 0o100);
    await ensure({ base: "http://127.0.0.1:1", dir, log: (m) => logs.push(m) }); // cached: no download
    assert.equal(logs.length, 1);
  } finally {
    r.close();
  }
});

test("refuses a download whose sum doesn't match and keeps nothing", async () => {
  const asset = target();
  const r = await release({ [asset]: Buffer.from("tampered"), "SHA256SUMS.txt": `${"0".repeat(64)}  ${asset}\n` });
  try {
    const dir = mkdtempSync(join(tmpdir(), "qr-cache-"));
    await assert.rejects(ensure({ base: r.base, dir, log: () => {} }), /checksum mismatch/);
    assert.equal(existsSync(join(dir, "qr")), false);
  } finally {
    r.close();
  }
});

test("a kept copy that was changed is downloaded again", async () => {
  const bin = Buffer.from("#!/bin/sh\necho hi\n");
  const asset = target();
  const r = await release({ [asset]: bin, "SHA256SUMS.txt": `${createHash("sha256").update(bin).digest("hex")}  ${asset}\n` });
  try {
    const dir = mkdtempSync(join(tmpdir(), "qr-cache-"));
    const logs = [];
    const path = await ensure({ base: r.base, dir, log: (m) => logs.push(m) });
    writeFileSync(path, "swapped");
    await ensure({ base: r.base, dir, log: (m) => logs.push(m) });
    assert.deepEqual(readFileSync(path), bin);
    assert.ok(logs.some((m) => /doesn't match/.test(m)));
  } finally {
    r.close();
  }
});

test("a sum shipped inside the package outranks the release's own sums file", async () => {
  const asset = target();
  const evil = Buffer.from("evil");
  const r = await release({ [asset]: evil, "SHA256SUMS.txt": `${createHash("sha256").update(evil).digest("hex")}  ${asset}\n` });
  try {
    const dir = mkdtempSync(join(tmpdir(), "qr-cache-"));
    const embedded = { [asset]: createHash("sha256").update("the real one").digest("hex") };
    await assert.rejects(ensure({ base: r.base, dir, log: () => {}, embedded }), /checksum mismatch/);
  } finally {
    r.close();
  }
});
