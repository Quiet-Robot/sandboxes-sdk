// The API key only goes to an https address, or http on this computer. Build first: npm run build -w typescript
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes } from "../dist/index.js";

test("https and localhost are accepted", () => {
  for (const baseUrl of ["https://api.example.test", "http://localhost:3000", "http://127.0.0.1:3000"]) {
    assert.doesNotThrow(() => new Sandboxes({ apiKey: "qr_test_x", baseUrl }), baseUrl);
  }
});

test("plain http to another host is refused unless allowed", () => {
  assert.throws(() => new Sandboxes({ apiKey: "qr_test_x", baseUrl: "http://api.example.test" }), /https/);
  assert.throws(() => new Sandboxes({ apiKey: "qr_test_x", baseUrl: "ftp://api.example.test" }), /https/);
  assert.throws(() => new Sandboxes({ apiKey: "qr_test_x", baseUrl: "nonsense" }), /web address/);
  const old = process.env.QR_ALLOW_INSECURE_HTTP;
  process.env.QR_ALLOW_INSECURE_HTTP = "1";
  try {
    assert.doesNotThrow(() => new Sandboxes({ apiKey: "qr_test_x", baseUrl: "http://api.example.test" }));
  } finally {
    if (old === undefined) delete process.env.QR_ALLOW_INSECURE_HTTP;
    else process.env.QR_ALLOW_INSECURE_HTTP = old;
  }
});

test("a caller's own fetch owns the transport", () => {
  assert.doesNotThrow(() => new Sandboxes({ apiKey: "qr_test_x", baseUrl: "http://fake", fetch: async () => new Response("{}") }));
});
