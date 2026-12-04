// Loops and graphs against a stand-in for the API (an in-memory fetch).
// Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes, SandboxesError } from "../dist/index.js";

const graph = {
  name: "Fix until tests pass",
  start: "test",
  nodes: [
    { id: "test", kind: "run", cmd: "python3 test.py", passRate: 0.4 },
    { id: "fix", kind: "run", cmd: "./fix.sh" },
  ],
  edges: [
    { from: "test", to: "fix", when: "fail" },
    { from: "fix", to: "test", when: "always" },
  ],
};
const forecast = { trials: 2000, costUsd: { p50: 0.0009, p90: 0.0014, max: 0.002, mean: 0.001 }, worstCaseUsd: 0.0031 };

/** A fake API: records each call, answers runs from memory. */
function fake({ finishAfterGets = 2 } = {}) {
  const calls = [];
  const runs = new Map();
  let gets = 0;
  const json = (status, body) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    const path = u.pathname.replace(/^\/api\/v1/, "");
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({ method: init.method, path, query: u.search, body, auth: init.headers?.Authorization });
    const m = (re) => path.match(re);
    if (path === "/graph-templates") return json(200, { templates: [{ id: "fix-until-pass", graph, guards: { maxLoops: 5, timeSec: 180, budgetUsd: 0.05 } }] });
    if (path === "/graphs/simulate") return json(200, { graph: (body.graph ?? graph).name, recipe: body.template ?? null, template: body.template ?? null, guards: body.guards ?? {}, size: {}, forecast });
    if (path === "/runs" && init.method === "POST") {
      if (body.template === "nope") return json(404, { error: { code: "not_found", message: "No such template" } });
      const run = { id: `run_${runs.size + 1}`, status: "queued", mode: body.mode ?? "managed", graph: body.graph ?? graph, metadata: body.metadata, steps: [] };
      runs.set(run.id, run);
      return json(201, run);
    }
    if (path === "/runs") return json(200, { runs: [...runs.values()].reverse() });
    let r;
    if ((r = m(/^\/runs\/([^/]+)$/))) {
      const run = runs.get(r[1]);
      gets++;
      if (gets === 1) Object.assign(run, { status: "running", steps: [{ id: "stp_1", seq: 1, node: "test", status: "running" }] });
      if (gets === 2) run.steps = [{ id: "stp_1", seq: 1, node: "test", status: "fail" }, { id: "stp_2", seq: 2, node: "fix", status: "ok" }];
      if (gets >= finishAfterGets) run.status = "done";
      return json(200, run);
    }
    if ((r = m(/^\/runs\/([^/]+)\/cancel$/))) return json(200, Object.assign(runs.get(r[1]), { status: "cancelled" }));
    if ((r = m(/^\/runs\/([^/]+)\/finish$/))) return json(200, Object.assign(runs.get(r[1]), { status: body.status, error: body.error ?? null }));
    if ((r = m(/^\/runs\/([^/]+)\/steps$/))) {
      const run = runs.get(r[1]);
      const step = { id: `stp_${run.steps.length + 1}`, seq: run.steps.length + 1, ...body };
      run.steps.push(step);
      const stop = run.steps.length >= 3;
      return json(200, { step, stop, reason: stop ? "the loop guard (2 loops)" : null });
    }
    return json(404, { error: { code: "not_found", message: path } });
  };
  return { calls, fetch, client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }) };
}

test("graphs.templates and graphs.simulate", async () => {
  const { client, calls } = fake();
  const t = await client.graphs.templates();
  assert.equal(t[0].id, "fix-until-pass");
  assert.equal(t[0].guards.maxLoops, 5);
  const sim = await client.graphs.simulate({ template: "fix-until-pass", guards: { maxLoops: 3 }, size: { cpus: 2 } });
  assert.equal(sim.forecast.trials, 2000);
  assert.equal(sim.template, "fix-until-pass");
  assert.deepEqual(calls.at(-1), {
    method: "POST", path: "/graphs/simulate", query: "", auth: "Bearer qr_test",
    body: { template: "fix-until-pass", guards: { maxLoops: 3 }, size: { cpus: 2 } },
  });
  assert.equal((await client.graphs.simulate({ graph })).graph, "Fix until tests pass");
  assert.deepEqual(calls.at(-1).body, { graph });
});

test("runs.create, list, get, cancel", async () => {
  const { client, calls } = fake();
  const run = await client.runs.create({ graph, guards: { budgetUsd: 0.1 }, metadata: { who: "test" } });
  assert.equal(run.id, "run_1");
  assert.deepEqual(calls.at(-1).body, { graph, guards: { budgetUsd: 0.1 }, metadata: { who: "test" } });
  const list = await client.runs.list({ limit: 5 });
  assert.equal(list.length, 1);
  assert.equal(calls.at(-1).query, "?limit=5");
  await client.runs.list();
  assert.equal(calls.at(-1).query, "");
  assert.equal((await client.runs.get("run_1")).status, "running");
  assert.equal((await client.runs.cancel("run_1")).status, "cancelled");
  assert.equal(calls.at(-1).path, "/runs/run_1/cancel");
});

test("errors come back as SandboxesError", async () => {
  const { client } = fake();
  await assert.rejects(client.runs.create({ template: "nope" }), (e) => e instanceof SandboxesError && e.status === 404 && e.code === "not_found");
});

test("runs.wait polls until the run is over and reports each step change", async () => {
  const { client, calls } = fake({ finishAfterGets: 3 });
  const run = await client.runs.create({ template: "fix-until-pass" });
  const seen = [];
  const done = await client.runs.wait(run.id, { onStep: (s) => seen.push(`${s.node}:${s.status}`) });
  assert.equal(done.status, "done");
  assert.deepEqual(seen, ["test:running", "test:fail", "fix:ok"]);
  assert.equal(calls.filter((c) => c.path === "/runs/run_1").length, 3);
});

test("runs.wait gives up after timeoutMs", async () => {
  const { client } = fake({ finishAfterGets: 99 });
  const run = await client.runs.create({ graph });
  await assert.rejects(client.runs.wait(run.id, { timeoutMs: 10 }), (e) => e instanceof SandboxesError && e.code === "run_timeout");
});

test("external runs: reportStep, the stop answer and finish", async () => {
  const { client, calls } = fake();
  const run = await client.runs.create({ graph, mode: "external" });
  const started = new Date("2026-12-04T10:00:00Z");
  const a = await client.runs.reportStep(run.id, { node: "test", status: "running", sandboxId: "sbx_1", snapshotId: "snp_1", startedAt: started });
  assert.equal(a.stop, false);
  assert.deepEqual(calls.at(-1).body, { node: "test", status: "running", sandboxId: "sbx_1", snapshotId: "snp_1", startedAt: "2026-12-04T10:00:00.000Z" });
  await client.runs.reportStep(run.id, { node: "test", status: "fail", message: "1 failed" });
  const c = await client.runs.reportStep(run.id, { node: "fix", status: "ok" });
  assert.equal(c.stop, true);
  assert.match(c.reason, /loop guard/);
  const fin = await client.runs.finish(run.id, { status: "failed", error: "stopped by a guard" });
  assert.equal(fin.status, "failed");
  assert.deepEqual(calls.at(-1), { method: "POST", path: `/runs/${run.id}/finish`, query: "", auth: "Bearer qr_test", body: { status: "failed", error: "stopped by a guard" } });
});
