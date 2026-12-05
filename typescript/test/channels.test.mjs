// Channels against a stand-in API, and from inside a sandbox (QR_CHANNELS_URL, no key).
import { test } from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import { Channels, Sandboxes } from "../dist/index.js";

async function fake() {
  const calls = [];
  const msg = { channel: "jobs", seq: 1, body: { n: 1 }, from: { kind: "api_key", id: "k", label: "k" }, createdAt: "2030-01-01T00:00:00Z" };
  const server = http.createServer((req, res) => {
    let raw = "";
    req.on("data", (c) => (raw += c));
    req.on("end", () => {
      calls.push({ method: req.method, path: req.url, body: raw ? JSON.parse(raw) : undefined, auth: req.headers.authorization ?? null });
      const out = req.url.endsWith("/take")
        ? { channel: "jobs", message: msg }
        : req.url.includes("/messages?")
          ? { channel: "jobs", messages: [msg], next: 1 }
          : req.url.endsWith("/channels") || req.url.endsWith("/sbx_a/")
            ? { channels: [{ name: "jobs", lastSeq: 1, messages: 1, waiting: 1 }] }
            : req.method === "DELETE"
              ? { deleted: true }
              : msg;
      res.writeHead(req.url.includes("nope") ? 403 : 200, { "content-type": "application/json" });
      res.end(JSON.stringify(req.url.includes("nope") ? { error: { code: "forbidden", message: "not this one" } } : out));
    });
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  return { calls, url: `http://127.0.0.1:${server.address().port}`, close: () => server.close() };
}

test("the API client sends, reads, takes, acks and deletes on /channels", async () => {
  const f = await fake();
  try {
    const qr = new Sandboxes({ apiKey: "qr_live_x", baseUrl: f.url });
    assert.equal((await qr.channels.list())[0].name, "jobs");
    await qr.channels.send("jobs", { n: 1 });
    const r = await qr.channels.read("jobs", { after: 0, wait: 5 });
    assert.equal(r.next, 1);
    assert.equal((await qr.channels.take("jobs", { leaseSec: 30 }))?.seq, 1);
    await qr.channels.ack("jobs", 1);
    await qr.channels.delete("jobs");
    assert.deepEqual(
      f.calls.map((c) => `${c.method} ${c.path}`),
      [
        "GET /api/v1/channels",
        "POST /api/v1/channels/jobs/messages",
        "GET /api/v1/channels/jobs/messages?after=0&wait=5",
        "POST /api/v1/channels/jobs/take",
        "POST /api/v1/channels/jobs/messages/1/ack",
        "DELETE /api/v1/channels/jobs",
      ],
    );
    assert.deepEqual(f.calls[1].body, { body: { n: 1 } });
    assert.ok(f.calls.every((c) => c.auth === "Bearer qr_live_x"));
  } finally {
    f.close();
  }
});

test("inside a sandbox: QR_CHANNELS_URL, no key, errors carry the code", async () => {
  const f = await fake();
  try {
    const here = Channels.inSandbox({ url: `${f.url}/channels.qr/sbx_a` });
    await here.send("jobs", "hi");
    await here.list();
    await assert.rejects(here.send("nope", 1), (e) => e.status === 403 && e.code === "forbidden");
    assert.deepEqual(f.calls.slice(0, 2).map((c) => `${c.method} ${c.path}`), ["POST /channels.qr/sbx_a/jobs/messages", "GET /channels.qr/sbx_a/"]);
    assert.ok(f.calls.every((c) => c.auth === null), "no key leaves the sandbox");
    const prev = process.env.QR_CHANNELS_URL;
    delete process.env.QR_CHANNELS_URL;
    assert.throws(() => Channels.inSandbox(), /QR_CHANNELS_URL/);
    if (prev !== undefined) process.env.QR_CHANNELS_URL = prev;
  } finally {
    f.close();
  }
});
