// Flow triggers, GitHub runner pools, the organization's rules, the outbound
// check and live clones, against an in-memory fetch that records each call.
// Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes } from "../dist/index.js";

function fake() {
  const calls = [];
  const json = (body) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({ method: init.method ?? "GET", path: u.pathname.replace(/^\/api\/v1/, "") + u.search, body });
    const p = u.pathname.replace(/^\/api\/v1/, "");
    if (p.endsWith("/triggers") && init.method === "POST") return json({ trigger: { id: "trg_1", kind: body.kind }, secret: "s3cret" });
    if (p.endsWith("/triggers")) return json({ triggers: [{ id: "trg_1", kind: "schedule" }] });
    if (p === "/github-runners" && (init.method ?? "GET") === "GET") return json({ pools: [{ id: "ghr_1" }] });
    if (p.startsWith("/github-runners")) return json({ id: "ghr_1", webhookSecret: "w" });
    if (p === "/policy") return json({ defaults: { egressMode: "open" }, approvalRules: [] });
    if (p === "/outbound-check") return json({ url: null });
    if (p === "/snapshots/snp_1/start") return json({ sandboxes: [{ id: "sbx_c1", status: "running" }], totalMs: 40 });
    if (p.endsWith("/clone")) return json({ sandboxes: [{ id: "sbx_c1", status: "running" }], freezeMs: 40 });
    if (p.startsWith("/sandboxes/")) return json({ id: "sbx_1", status: "running" });
    return json({ id: "x", deleted: true });
  };
  return { calls, client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }) };
}

test("flow triggers", async () => {
  const { calls, client } = fake();
  assert.equal((await client.flows.triggers("flw_1"))[0].id, "trg_1");
  const r = await client.flows.addTrigger("flw_1", { kind: "schedule", schedule: { every: "day", hour: 9, minute: 0 } });
  assert.equal(r.secret, "s3cret");
  await client.flows.updateTrigger("flw_1", "trg_1", { enabled: false });
  await client.flows.deleteTrigger("flw_1", "trg_1");
  assert.deepEqual(calls.map((c) => `${c.method} ${c.path}`), [
    "GET /flows/flw_1/triggers",
    "POST /flows/flw_1/triggers",
    "PATCH /flows/flw_1/triggers/trg_1",
    "DELETE /flows/flw_1/triggers/trg_1",
  ]);
  assert.deepEqual(calls[1].body, { kind: "schedule", schedule: { every: "day", hour: 9, minute: 0 } });
});

test("GitHub runner pools", async () => {
  const { calls, client } = fake();
  assert.equal((await client.githubRunners.list())[0].id, "ghr_1");
  await client.githubRunners.create({ token: "t", repository: "acme/app", cpus: 2 });
  await client.githubRunners.get("ghr_1", { limit: 5 });
  await client.githubRunners.update("ghr_1", { enabled: false });
  await client.githubRunners.rotateSecret("ghr_1");
  await client.githubRunners.delete("ghr_1");
  await client.githubRunners.jobs({ limit: 5, repo: "acme/app" });
  await client.githubRunners.jobs({ q: "unit tests", failed: true, before: "ghj_9" });
  await client.githubRunners.cache("ghr_1", { repository: "acme/app" });
  await client.githubRunners.purgeCache("ghr_1", "acme/app");
  await client.githubRunners.job("ghj_1");
  await client.githubRunners.jobLog("ghj_1", { sections: true });
  await client.logs.searchAll();
  await client.logs.searchAll({ q: "not found", source: "jobs", failed: true, from: new Date(Date.UTC(2027, 0, 15, 9)), before: "abc", limit: 5 });
  await client.githubRunners.searchLogs("not found", { repo: "acme/app", failed: true, from: new Date(Date.UTC(2027, 0, 15, 9)), before: "ghj_9" });
  await client.githubRunners.rerunJob("ghj_1", { debug: true });
  await client.githubRunners.summary({ days: 7 });
  await client.githubRunners.setup({ size: "eco-2" });
  await client.githubRunners.app();
  await client.githubRunners.repos("ghr_1");
  assert.deepEqual(calls.map((c) => `${c.method} ${c.path}`), [
    "GET /github-runners",
    "POST /github-runners",
    "GET /github-runners/ghr_1?limit=5",
    "PATCH /github-runners/ghr_1",
    "POST /github-runners/ghr_1/rotate-secret",
    "DELETE /github-runners/ghr_1",
    "GET /github-runners/jobs?limit=5&repo=acme%2Fapp",
    "GET /github-runners/jobs?q=unit+tests&failed=true&before=ghj_9",
    "GET /github-runners/ghr_1/cache?repository=acme%2Fapp",
    "DELETE /github-runners/ghr_1/cache?repository=acme%2Fapp",
    "GET /github-runners/jobs/ghj_1",
    "GET /github-runners/jobs/ghj_1/logs?sections=1",
    "GET /logs/all",
    "GET /logs/all?q=not+found&source=jobs&failed=true&from=2027-01-15T09%3A00%3A00.000Z&before=abc&limit=5",
    "GET /github-runners/logs?q=not+found&repo=acme%2Fapp&failed=true&from=2027-01-15T09%3A00%3A00.000Z&before=ghj_9",
    "POST /github-runners/jobs/ghj_1/rerun",
    "GET /github-runners/summary?days=7",
    "GET /github-runners/setup?size=eco-2",
    "GET /github-runners/app",
    "GET /github-runners/ghr_1/repos",
  ]);
});

test("policy, outbound check and clone", async () => {
  const { calls, client } = fake();
  assert.equal((await client.policy()).defaults.egressMode, "open");
  assert.equal((await client.outboundCheck()).url, null);
  const s = await client.get("sbx_1");
  const r = await s.clone({ count: 2, name: "try" });
  assert.equal(r.sandboxes[0].id, "sbx_c1");
  assert.deepEqual(r.errors, []);
  assert.equal(r.freezeMs, 40);
  const clone = calls.find((c) => c.path.endsWith("/clone"));
  assert.deepEqual(clone.body, { count: 2, name: "try" });
});

test("a snapshot with memory, and copies started from it", async () => {
  const { calls, client } = fake();
  const s = await client.get("sbx_1");
  await s.snapshot("ready");
  await s.snapshot("ready", { memory: true });
  const r = await client.startSnapshot("snp_1", { count: 3, name: "try", idempotencyKey: "k1" });
  assert.equal(r.sandboxes[0].id, "sbx_c1");
  assert.deepEqual(r.errors, []);
  assert.deepEqual(calls.slice(1).map((c) => [c.path, c.body]), [
    ["/sandboxes/sbx_1/snapshots", { name: "ready" }],
    ["/sandboxes/sbx_1/snapshots", { name: "ready", memory: true }],
    ["/snapshots/snp_1/start", { count: 3, name: "try" }],
  ]);
});

test("a snapshot of the whole disk, and a sandbox of another size from it", async () => {
  const { calls, client } = fake();
  const s = await client.get("sbx_1");
  await s.snapshot("tools", { disk: true });
  await s.snapshot(undefined, { disk: true });
  await client.create({ snapshotId: "dsk_1", cpus: 4 });
  assert.deepEqual(calls.slice(1).map((c) => [c.path, c.body]), [
    ["/sandboxes/sbx_1/snapshots", { name: "tools", disk: true }],
    ["/sandboxes/sbx_1/snapshots", { disk: true }],
    ["/sandboxes", { snapshotId: "dsk_1", cpus: 4 }],
  ]);
});

test("the audit log by time, and whole", async () => {
  const calls = [];
  const fetch = async (url) => {
    const u = new URL(url);
    calls.push(u.pathname.replace(/^\/api\/v1/, "") + u.search);
    return Response.json(u.pathname.includes("/audit") ? { events: [{ seq: 1 }] } : { id: "sbx_1", status: "running" });
  };
  const client = new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch });
  assert.deepEqual(await client.audit({ action: "exec.run", from: new Date("2027-01-15T09:00:00Z") }), [{ seq: 1 }]);
  await (await client.get("sbx_1")).audit({ limit: 2 });
  await client.exportAudit({ sandboxId: "my box", to: "2027-01-16T00:00:00Z" });
  assert.deepEqual(calls.filter((c) => c.includes("/audit")), [
    "/audit?action=exec.run&from=2027-01-15T09%3A00%3A00.000Z",
    "/sandboxes/sbx_1/audit?limit=2",
    "/audit/export?sandboxId=my+box&to=2027-01-16T00%3A00%3A00Z",
  ]);
});

test("registry logins, and a template of an image as it is", async () => {
  const { calls, client } = fake();
  await client.registries.add({ address: "ghcr.io/acme", username: "me", password: "p" });
  await client.registries.list();
  await client.registries.delete("rgl_1");
  await client.createTemplate({ name: "app", image: "ghcr.io/acme/app:1", wait: false });
  await client.rebuildTemplate("app", { image: "ghcr.io/acme/app:2" });
  assert.deepEqual(calls.map((c) => [c.method, c.path, c.body]), [
    ["POST", "/registries", { address: "ghcr.io/acme", username: "me", password: "p" }],
    ["GET", "/registries", undefined],
    ["DELETE", "/registries/rgl_1", undefined],
    ["POST", "/templates", { name: "app", image: "ghcr.io/acme/app:1" }],
    ["POST", "/templates/app/builds", { image: "ghcr.io/acme/app:2" }],
  ]);
});
