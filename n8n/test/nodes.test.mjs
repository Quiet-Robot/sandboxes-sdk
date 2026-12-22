// Unit tests on the built package (npm run build first): the webhook
// signature check, the code runner commands and the node descriptions.
import { test } from "node:test";
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { verifySignature, seenBefore, EVENTS, QuietRobotTrigger } = require("../dist/nodes/QuietRobotTrigger/QuietRobotTrigger.node.js");
const { codeCommand, heredocTag } = require("../dist/nodes/QuietRobot/shared/transport.js");
const { QuietRobot } = require("../dist/nodes/QuietRobot/QuietRobot.node.js");

const secret = "whsec_" + Buffer.from("0123456789abcdef0123456789abcdef").toString("base64");
const sign = (id, ts, body) =>
  "v1," + createHmac("sha256", Buffer.from(secret.slice(6), "base64")).update(`${id}.${ts}.${body}`).digest("base64");

test("a correct signature passes", () => {
  const ts = String(Math.floor(Date.now() / 1000));
  const body = JSON.stringify({ id: "evt_1", type: "run.finished", data: {} });
  assert.equal(verifySignature(secret, "evt_1", ts, sign("evt_1", ts, body), body), true);
});

test("one good signature among several passes", () => {
  const ts = String(Math.floor(Date.now() / 1000));
  const body = "{}";
  assert.equal(verifySignature(secret, "evt_1", ts, `v1,bad ${sign("evt_1", ts, body)}`, body), true);
});

test("a changed body, a wrong secret, an old timestamp or missing headers fail", () => {
  const ts = String(Math.floor(Date.now() / 1000));
  const body = '{"a":1}';
  const sig = sign("evt_1", ts, body);
  assert.equal(verifySignature(secret, "evt_1", ts, sig, '{"a":2}'), false);
  assert.equal(verifySignature("whsec_" + Buffer.from("other").toString("base64"), "evt_1", ts, sig, body), false);
  const old = String(Math.floor(Date.now() / 1000) - 600);
  assert.equal(verifySignature(secret, "evt_1", old, sign("evt_1", old, body), body), false);
  assert.equal(verifySignature(secret, undefined, ts, sig, body), false);
  assert.equal(verifySignature("", "evt_1", ts, sig, body), false);
});

test("code runs through a heredoc the code can't close", () => {
  assert.match(codeCommand("python", "print(1)"), /^python3 - <<'QR_N8N_EOF'\nprint\(1\)\nQR_N8N_EOF$/);
  assert.match(codeCommand("javascript", "x"), /^node - <</);
  assert.match(codeCommand("bash", "echo hi"), /^bash -s <</);
  assert.equal(heredocTag("QR_N8N_EOF"), "QR_N8N_EOF_");
});

test("the trigger lists every event and defaults to run.finished", () => {
  const values = EVENTS.map((e) => e.value);
  for (const e of ["run.finished", "browser.help_requested", "approval.requested", "sandbox.created"]) assert.ok(values.includes(e));
  const t = new QuietRobotTrigger();
  assert.deepEqual(t.description.properties.find((p) => p.name === "events").default, ["run.finished"]);
});

test("the action node can be used by an AI agent and names its credential", () => {
  const n = new QuietRobot();
  assert.equal(n.description.usableAsTool, true);
  assert.equal(n.description.credentials[0].name, "quietRobotApi");
  const ops = n.description.properties.filter((p) => p.name === "operation").flatMap((p) => p.options.map((o) => `${p.displayOptions.show.resource[0]}:${o.value}`));
  for (const op of ["sandbox:create", "command:run", "code:run", "file:read", "file:write", "sandbox:destroy", "flow:run", "browser:openPage", "browser:askForHelp"]) {
    assert.ok(ops.includes(op), op);
  }
});

test("a delivery id seen in the last ten minutes is recognised, and forgotten after", () => {
  const store = {};
  assert.equal(seenBefore(store, "msg_1", 1000), false);
  assert.equal(seenBefore(store, "msg_1", 1100), true);
  assert.equal(seenBefore(store, "msg_2", 1100), false);
  assert.equal(seenBefore(store, "msg_1", 1700), false); // older than ten minutes: remembered no more
});

// Calls the node's webhook() with a stand-in for n8n's context.
async function deliver({ store, headers, body, events = ["*"] }) {
  const sent = { status: null };
  const res = { status: (c) => ((sent.status = c), { json: () => {} }) };
  const ctx = {
    getRequestObject: () => ({ headers, rawBody: Buffer.from(body), body: JSON.parse(body) }),
    getResponseObject: () => res,
    getWorkflowStaticData: () => store,
    getNodeParameter: () => events,
    helpers: { returnJsonArray: (a) => a },
  };
  const out = await QuietRobotTrigger.prototype.webhook.call(ctx);
  return { out, sent };
}

test("a replayed signed delivery starts the workflow once, and an unsigned one is not remembered", async () => {
  const store = { secret };
  const ts = String(Math.floor(Date.now() / 1000));
  const body = JSON.stringify({ id: "evt_9", type: "run.finished", data: {} });
  const headers = { "webhook-id": "evt_9", "webhook-timestamp": ts, "webhook-signature": sign("evt_9", ts, body) };

  // An unsigned request is refused and does not mark the real delivery id as seen.
  const bad = await deliver({ store, headers: { ...headers, "webhook-signature": "v1,AAAA" }, body });
  assert.equal(bad.sent.status, 401);
  assert.equal(bad.out.noWebhookResponse, true);

  const first = await deliver({ store, headers, body });
  assert.ok(first.out.workflowData, "the first signed delivery starts the workflow");
  const again = await deliver({ store, headers, body });
  assert.deepEqual(again.out.webhookResponse, { received: true, duplicate: true });
  assert.equal(again.out.workflowData, undefined);
});
