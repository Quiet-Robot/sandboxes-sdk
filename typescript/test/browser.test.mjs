// Sandbox tokens and the client a web page uses with one (src/browser.ts), against an in-memory fetch.
// Build first: npm run build -w typescript, then node --test typescript/test
import { after, test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { Sandboxes } from "../dist/index.js";
import { BrowserSandbox } from "../dist/browser.js";

const real = globalThis.fetch;
after(() => void (globalThis.fetch = real));

/** Answers each "METHOD /path" with the next of its answers, the last one again after that. */
function fake(answers) {
  const calls = [];
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    const what = `${init.method ?? "GET"} ${u.pathname.replace(/^\/api\/v1/, "")}`;
    calls.push({ what, query: u.search, body: init.body, headers: init.headers, credentials: init.credentials });
    const next = answers[what];
    if (!next) return Response.json({ error: { code: "not_found", message: what } }, { status: 404 });
    const a = next.length > 1 ? next.shift() : next[0];
    if (a === "offline") throw new TypeError("Failed to fetch");
    return a instanceof Response ? a.clone() : Response.json(a);
  };
  return { calls, fetch };
}
const chunk = (stdout, out, o = {}) => ({ stdout, stderr: "", out, err: 0, done: false, exitCode: null, ...o });
const refused = (status, code) => Response.json({ error: { code, message: code } }, { status });
const page = (answers) => {
  const f = fake(answers);
  globalThis.fetch = f.fetch;
  return { ...f, box: new BrowserSandbox({ sandboxId: "sbx_1", token: "qr_sbt_x" }) };
};
const ended = () => {
  let done;
  return { end: new Promise((r) => (done = r)), onEnd: (e) => done(e) };
};

test("a server makes, lists, extends and revokes tokens", async () => {
  const T = "/sandboxes/sbx_1/tokens";
  const { calls, fetch } = fake({ "GET /sandboxes/sbx_1": [{ id: "sbx_1", status: "running" }], [`POST ${T}`]: [{ id: "sbt_1", token: "qr_sbt_x" }], [`GET ${T}`]: [{ tokens: [{ id: "sbt_1" }] }], [`PATCH ${T}/sbt_1`]: [{ id: "sbt_1" }], [`DELETE ${T}/sbt_1`]: [{ id: "sbt_1", status: "revoked" }] });
  const s = await new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }).get("sbx_1");
  assert.equal((await s.tokens.create({ allow: ["terminal"], origins: ["https://a.example"], expiresAt: new Date(0) })).token, "qr_sbt_x");
  assert.equal((await s.tokens.list())[0].id, "sbt_1");
  await s.tokens.extend("sbt_1", { expiresIn: "1h" });
  assert.equal((await s.tokens.revoke("sbt_1")).status, "revoked");
  assert.deepEqual(calls.slice(1).map((c) => [c.what, c.body && JSON.parse(c.body)]), [
    [`POST ${T}`, { allow: ["terminal"], origins: ["https://a.example"], expiresAt: "1970-01-01T00:00:00.000Z" }],
    [`GET ${T}`, undefined],
    [`PATCH ${T}/sbt_1`, { expiresIn: "1h" }],
    [`DELETE ${T}/sbt_1`, undefined],
  ]);
});

test("an API key is refused before anything is sent", () => {
  assert.throws(() => new BrowserSandbox({ sandboxId: "sbx_1", token: "qr_live_x" }), /Never put an API key/);
});

test("a terminal shows output from where it left off, and keys arrive in order", async () => {
  const { calls, box } = page({
    "POST /sandboxes/sbx_1/terminal": [{ id: "exe_1", status: "running" }],
    "GET /executions/exe_1/output": [chunk("$ ", 2), "offline", chunk("ls\r\n", 6), chunk("", 6, { done: true, exitCode: 0 })],
    "POST /executions/exe_1/stdin": [{ written: 1 }],
  });
  const e = ended();
  let seen = "";
  const term = await box.openTerminal({ cols: 80, rows: 24, onData: (t) => (seen += t), onEnd: e.onEnd });
  for (const k of "ls\r") term.write(k);
  assert.deepEqual(await e.end, { reason: "done", exitCode: 0 });
  assert.equal(seen, "$ ls\r\n");
  assert.deepEqual(calls.filter((c) => c.what.endsWith("/output")).map((c) => c.query.split("&")[0]), ["?out=0", "?out=2", "?out=2", "?out=6"]);
  assert.equal(calls.filter((c) => c.what.endsWith("/stdin")).map((c) => JSON.parse(c.body).data).join(""), "ls\r");
  for (const c of calls) {
    assert.equal(c.credentials, "omit");
    // Any other header would need the API's leave (web/lib/sandbox-token-cors.ts).
    assert.deepEqual(Object.keys(c.headers).filter((h) => !["Authorization", "Content-Type"].includes(h)), []);
  }
});

test("a token that ends stops the terminal and says so", async () => {
  const { calls, box } = page({ "POST /sandboxes/sbx_1/terminal": [{ id: "exe_1", status: "running" }], "GET /executions/exe_1/output": [refused(401, "token_ended")] });
  const e = ended();
  await box.openTerminal({ onData() {}, onEnd: e.onEnd });
  const end = await e.end;
  assert.deepEqual([end.reason, end.error.code], ["error", "token_ended"]);
  assert.equal(calls.length, 2, "not tried again");
});

test("a held terminal waits for a person; a denied one throws", async () => {
  const held = { id: "exe_1", status: "pending_approval", approval: { reason: "why" } };
  const { box } = page({ "POST /sandboxes/sbx_1/terminal": [held], "GET /executions/exe_1": [{ id: "exe_1", status: "denied", approval: { reason: "why" } }] });
  let reason;
  await assert.rejects(box.openTerminal({ onData() {}, onWaiting: (r) => (reason = r) }), /A person denied the terminal/);
  assert.equal(reason, "why");
});

test("a held terminal survives a failed look, and gets the size asked for once approved", async () => {
  const { calls, box } = page({
    "POST /sandboxes/sbx_1/terminal": [{ id: "exe_1", status: "pending_approval", approval: { reason: "why" } }],
    "GET /executions/exe_1": [refused(502, "bad_gateway"), { id: "exe_1", status: "running" }],
    "POST /executions/exe_1/resize": [{}],
    "GET /executions/exe_1/output": [chunk("$ ", 2, { done: true })],
  });
  await box.openTerminal({ cols: 180, rows: 50, onData() {} });
  assert.deepEqual(calls.filter((c) => c.what.includes("resize")).map((c) => JSON.parse(c.body)), [{ cols: 180, rows: 50 }]);
});

test("closing ends the shell once and tells the page once", async () => {
  const ends = [];
  const { calls, box } = page({ "POST /sandboxes/sbx_1/terminal": [{ id: "exe_1", status: "running" }], "GET /executions/exe_1/output": [chunk("", 0)], "POST /executions/exe_1/kill": [{}] });
  const term = await box.openTerminal({ onData() {}, onEnd: (e) => ends.push(e.reason) });
  await term.close();
  await new Promise((r) => setTimeout(r, 1200));
  assert.deepEqual(ends, ["closed"]);
  assert.deepEqual(calls.filter((c) => c.what.includes("kill")).map((c) => JSON.parse(c.body)), [{ signal: "HUP" }]);
});

test("files", async () => {
  const F = "/sandboxes/sbx_1/files";
  const { calls, box } = page({ [`GET ${F}`]: [new Response("hi")], [`PUT ${F}`]: [{}], [`DELETE ${F}`]: [refused(403, "insufficient_scope")], [`GET ${F}/list`]: [{ path: "/", entries: [] }] });
  assert.equal(await box.files.readText("a b.txt"), "hi");
  await box.files.write("out.txt", "data");
  assert.deepEqual((await box.files.list()).entries, []);
  await assert.rejects(box.files.delete("x"), (e) => e.code === "insufficient_scope");
  assert.deepEqual(calls.map((c) => c.query), ["?path=a%20b.txt", "?path=out.txt", "", "?path=x"]);
});

test("the page's client brings nothing else with it", () => {
  assert.doesNotMatch(readFileSync(new URL("../dist/browser.js", import.meta.url), "utf8"), /^import |\bprocess\b|require\(/m);
});
