// SSH access: sandbox.ssh against a fetch that records each call.
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes } from "../dist/index.js";

test("sandbox.ssh makes, lists and revokes access", async () => {
  const S = "/sandboxes/sbx_1/ssh";
  const answers = { "GET /sandboxes/sbx_1": { id: "sbx_1", status: "running" }, [`POST ${S}`]: { id: "ssh_1", token: "qr_ssh_x", command: "ssh qr_ssh_x@h" }, [`GET ${S}`]: { access: [{ id: "ssh_1" }] }, [`DELETE ${S}/ssh_1`]: { id: "ssh_1", status: "revoked" } };
  const calls = [];
  const fetch = async (url, init) => {
    const what = `${init.method ?? "GET"} ${new URL(url).pathname.replace(/^\/api\/v1/, "")}`;
    calls.push([what, init.body && JSON.parse(init.body)]);
    return Response.json(answers[what]);
  };
  const s = await new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }).get("sbx_1");
  assert.equal((await s.ssh.create()).command, "ssh qr_ssh_x@h");
  await s.ssh.create({ publicKey: "ssh-ed25519 AAAA", name: "ci", expiresAt: new Date(0) });
  assert.equal((await s.ssh.list())[0].id, "ssh_1");
  assert.equal((await s.ssh.revoke("ssh_1")).status, "revoked");
  assert.deepEqual(calls.slice(1), [
    [`POST ${S}`, {}],
    [`POST ${S}`, { publicKey: "ssh-ed25519 AAAA", name: "ci", expiresAt: "1970-01-01T00:00:00.000Z" }],
    [`GET ${S}`, undefined],
    [`DELETE ${S}/ssh_1`, undefined],
  ]);
});
