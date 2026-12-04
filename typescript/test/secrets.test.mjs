// Rolling and testing secrets, and listing held commands, against a stand-in API.
import { test } from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import { Sandboxes } from "../dist/index.js";

async function fake(handler) {
  const calls = [];
  const server = http.createServer((req, res) => {
    let raw = "";
    req.on("data", (c) => (raw += c));
    req.on("end", () => {
      const body = raw ? JSON.parse(raw) : undefined;
      calls.push({ method: req.method, path: req.url, body });
      const [status, out] = handler(req.method, req.url.replace("/api/v1", ""), body);
      res.writeHead(status, { "content-type": "application/json" });
      res.end(JSON.stringify(out));
    });
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  return { calls, url: `http://127.0.0.1:${server.address().port}`, close: () => server.close() };
}

test("roll sends only the value, test sends a candidate or nothing, approvals lists", async () => {
  const f = await fake((method, path, body) => {
    if (path === "/secrets/OPENAI_API_KEY" && method === "PATCH")
      return body.value === "bad" ? [400, { error: { code: "key_rejected", message: "OpenAI refused the new key" } }] : [200, { name: "OPENAI_API_KEY", hosts: ["api.openai.com"], rolledAt: "2026-12-04T18:00:00Z", failing: null }];
    if (path === "/secrets/OPENAI_API_KEY/test") return [200, { tested: true, ok: body.value !== "bad", status: 200, service: "OpenAI" }];
    if (path === "/approvals") return [200, { approvals: [{ id: "exe_1", status: "pending_approval", cmd: "git push" }] }];
    return [404, { error: { code: "not_found", message: path } }];
  });
  try {
    const qr = new Sandboxes({ apiKey: "qr_test", baseUrl: f.url });
    const s = await qr.secrets.roll("OPENAI_API_KEY", "sk-new");
    assert.equal(s.rolledAt, "2026-12-04T18:00:00Z");
    assert.deepEqual(f.calls.at(-1).body, { value: "sk-new" });
    await assert.rejects(qr.secrets.roll("OPENAI_API_KEY", "bad"), (e) => e.code === "key_rejected");
    assert.equal((await qr.secrets.test("OPENAI_API_KEY")).ok, true);
    assert.deepEqual(f.calls.at(-1).body, {});
    assert.equal((await qr.secrets.test("OPENAI_API_KEY", "bad")).ok, false);
    assert.deepEqual(f.calls.at(-1).body, { value: "bad" });
    const held = await qr.approvals.list();
    assert.equal(held[0].id, "exe_1");
  } finally {
    f.close();
  }
});
