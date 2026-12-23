// Signed file links: files.link, and E2B's downloadUrl and uploadUrl.
// Build first: npm run build -w typescript, then node --test typescript/test
import { afterEach, beforeEach, test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes } from "../dist/index.js";
import { InvalidArgumentError, Sandbox } from "../dist/e2b.js";

const real = globalThis.fetch;
const URL_ = "https://files.example.dev/t";
let sent;

beforeEach(() => {
  process.env.QR_API_KEY = "qr_live_test";
  sent = [];
  globalThis.fetch = async (url, init) => {
    if (!new URL(url).pathname.endsWith("/files/links")) return Response.json({ id: "sbx_1", status: "running", template: "base", metadata: {} });
    assert.equal(init.method, "POST");
    const body = JSON.parse(init.body);
    sent.push(body);
    if (body.expiresIn === 999_999) return Response.json({ error: { code: "invalid_request", message: "A file link can last at most 7 days" } }, { status: 400 });
    return Response.json({ url: URL_, path: body.path, access: body.access ?? "read", expiresAt: "2026-12-24T00:00:00.000Z" }, { status: 201 });
  };
});
afterEach(() => {
  globalThis.fetch = real;
  delete process.env.QR_API_KEY;
});

test("files.link", async () => {
  const { files } = await new Sandboxes().get("sbx_1");
  assert.equal((await files.link("a b.txt")).url, URL_);
  await files.link("up/", { access: "write", expiresIn: "30m" });
  await files.link("a", { expiresAt: new Date(0) });
  assert.deepEqual(sent, [{ path: "a b.txt" }, { path: "up/", access: "write", expiresIn: "30m" }, { path: "a", expiresAt: "1970-01-01T00:00:00.000Z" }]);
});

test("E2B's downloadUrl and uploadUrl", async () => {
  const sbx = await Sandbox.connect("sbx_1");
  assert.equal(await sbx.downloadUrl("a.txt"), URL_);
  await sbx.uploadUrl("a.txt", { user: "user", useSignatureExpiration: 600 });
  await sbx.uploadUrl();
  await sbx.downloadUrl("a.txt", { useSignatureExpiration: 10 });
  assert.deepEqual(sent.slice(0, 3), [
    { path: "a.txt", access: "read", expiresIn: 86_400 },
    { path: "a.txt", access: "write", expiresIn: 600 },
    { path: "./", access: "write", expiresIn: 86_400 },
  ]);
  const left = Date.parse(sent[3].expiresAt) - Date.now();
  assert.ok(left > 0 && left <= 10_000, "a link of seconds isn't stretched to a minute");
  await assert.rejects(sbx.downloadUrl("a", { user: "root" }), InvalidArgumentError);
  await assert.rejects(sbx.downloadUrl("a", { useSignatureExpiration: 999_999 }), InvalidArgumentError);
});
