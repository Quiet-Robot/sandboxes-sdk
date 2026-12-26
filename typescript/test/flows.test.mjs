// Flows, their versions, and recipes, against a stand-in for the
// API (an in-memory fetch).
// Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes, SandboxesError } from "../dist/index.js";

const graph = {
  name: "Triage, then fix",
  start: "test",
  nodes: [
    { id: "test", kind: "run", cmd: "python3 test.py" },
    { id: "found", kind: "branch", cmd: "test -s failures.txt" },
    { id: "triage", kind: "model", prompt: "Tests said:\n{{steps.test.output}}", output: "decision", choices: ["code", "flaky"] },
    { id: "ok", kind: "approval", ask: "Apply the fix?" },
    { id: "fix", kind: "code", lang: "python", code: "print('fixed')", network: "none" },
    { id: "pause", kind: "wait", seconds: 5 },
    { id: "done", kind: "end" },
  ],
  edges: [
    { from: "test", to: "found", when: "always" },
    { from: "found", to: "triage" },
    { from: "found", to: "done", when: "fail" },
    { from: "triage", to: "ok", when: "choice:code" },
    { from: "triage", to: "pause", when: "choice:flaky" },
    { from: "ok", to: "fix" },
    { from: "pause", to: "test" },
  ],
  secrets: ["MODEL_KEY"],
  policy: { network: { mode: "allowlist", allow: ["pypi.org"], lock: true }, hold: [{ pattern: "git push", description: "A person pushes" }] },
};
const guards = { maxLoops: 5, timeSec: 300, budgetUsd: 0.25 };
const recipe = { id: "fix-until-pass", name: "Fix until tests pass", shape: "a loop", category: "Coding", icon: "loop", description: "Test, fix, test again.", guards, graph };
const forecast = { trials: 2000, costUsd: { p50: 0.0009, p90: 0.0014, max: 0.002, mean: 0.001 }, worstCaseUsd: 0.0031 };
const notFound = (what) => ({ error: { code: "not_found", message: `No ${what} with that id` } });

/** A fake API: records each call, keeps flows and their versions in memory. */
function fake() {
  const calls = [];
  const flows = new Map();
  const runs = [];
  const json = (status, body) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  const shown = ({ versions, ...f }) => ({ ...f, runnable: f.graph.nodes.length > 0, problem: f.graph.nodes.length ? null : "Add a step" });
  const record = (f, note) => {
    f.versions.unshift({ version: (f.versions[0]?.version ?? 0) + 1, createdAt: "now", createdBy: "key", note, steps: f.graph.nodes.length, name: f.name, graph: f.graph, guards: f.guards, layout: f.layout });
    return f.versions[0].version;
  };
  const start = (f, body) => {
    const run = { id: `run_${runs.length + 1}`, name: f.name, recipe: null, template: null, flowId: f.id, flowVersion: f.versions[0].version, mode: "managed", status: "queued", guards: body.guards ?? f.guards, metadata: body.metadata ?? {}, graph: f.graph };
    runs.push(run);
    return run;
  };
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    const path = u.pathname.replace(/^\/api\/v1/, "");
    const body = init.body ? JSON.parse(init.body) : undefined;
    const method = init.method;
    calls.push({ method, path, query: u.search, body, auth: init.headers?.Authorization });
    if (path === "/recipes") return json(200, { recipes: [recipe] });
    let r;
    if ((r = path.match(/^\/recipes\/([^/]+)$/))) return r[1] === recipe.id ? json(200, recipe) : json(404, notFound("recipe"));
    if (path === "/graphs/simulate") {
      const f = body.flow ? flows.get(body.flow) : null;
      if (body.flow && !f) return json(404, notFound("flow"));
      return json(200, { graph: (f?.graph ?? body.graph ?? graph).name, recipe: body.recipe ?? null, template: body.recipe ?? null, guards: body.guards ?? f?.guards ?? guards, size: body.size ?? {}, forecast });
    }
    if (path === "/runs" && method === "POST") {
      const f = flows.get(body.flow);
      return f ? json(201, start(f, body)) : json(404, notFound("flow"));
    }
    if (path === "/flows" && method === "GET")
      return json(200, { flows: [...flows.values()].reverse().map((f) => { const { graph: g, guards: _g, layout: _l, ...rest } = shown(f); return { ...rest, steps: g.nodes.length }; }) });
    if (path === "/flows" && method === "POST") {
      if (body.recipe && body.graph) return json(400, { error: { code: "invalid_request", message: "Send graph or recipe, not both" } });
      if (body.recipe && body.recipe !== recipe.id) return json(400, { error: { code: "invalid_request", message: `No recipe called ${body.recipe}` } });
      const g = body.recipe ? recipe.graph : body.graph ?? { name: "Untitled flow", start: "start", nodes: [{ id: "start", kind: "run", cmd: "echo hi" }], edges: [] };
      const f = { id: `flw_${flows.size + 1}`, name: body.name ?? g.name, graph: g, guards: body.guards ?? guards, layout: body.layout ?? {}, recipe: body.recipe ?? null, starter: body.recipe ?? null, createdAt: "now", updatedAt: "now", versions: [] };
      record(f, "Created");
      flows.set(f.id, f);
      return json(201, shown(f));
    }
    if (path === "/flows/draft") {
      const g = { name: "Weekly summary", start: "fetch", secrets: ["ANTHROPIC_API_KEY"], nodes: [{ id: "fetch", kind: "run", cmd: "echo hi" }, { id: "ok", kind: "branch", question: "Fetch passed", from: "fetch" }], edges: [{ from: "fetch", to: "ok", when: "always" }] };
      return json(body.save ? 201 : 200, { name: g.name, summary: ["Fetches the issues.", "Checks the fetch worked."], graph: g, guards, key: body.key ?? "ANTHROPIC_API_KEY", costUsd: 0.04, ...(body.save ? { flowId: "flw_draft" } : {}) });
    }
    if (path === "/flows/schema") return json(200, { $id: "http://fake/api/v1/flows/schema", title: "Agent Playground flow" });
    if (path === "/flows/validate") {
      const g = body.flow ? flows.get(body.flow)?.graph : body.graph;
      if (body.flow && !g) return json(404, notFound("flow"));
      const lanes = (g?.nodes ?? []).find((n) => n.kind === "fork")?.lanes?.length ?? 0;
      const problems = [];
      if (!g?.nodes?.length) problems.push({ message: "graph.nodes must be a list of at least one step", code: "invalid_flow", path: "/graph/nodes" });
      if (lanes + 1 > 3) problems.push({ message: `Needs Pay as you go: runs ${lanes + 1} sandboxes at once, and Free runs 3`, code: "plan_limit" });
      return json(200, { valid: problems.length === 0, problems, sandboxes: { atOnce: lanes + 1, limit: 3, plan: "free" }, policy: { fix: "Has no network" } });
    }
    if (!(r = path.match(/^\/flows\/([^/]+)(?:\/(.+))?$/))) return json(404, notFound("route"));
    const f = flows.get(r[1]);
    if (!f) return json(404, notFound("flow"));
    const rest = r[2] ?? "";
    if (!rest && method === "GET") return json(200, shown(f));
    if (!rest && method === "PUT") return json(200, shown(Object.assign(f, body, { updatedAt: "later" })));
    if (!rest && method === "DELETE") return flows.delete(f.id), json(200, { id: f.id, deleted: true });
    if (rest === "versions" && method === "GET") return json(200, { versions: f.versions.map(({ version, createdAt, createdBy, note, steps }) => ({ version, createdAt, createdBy, note, steps })) });
    if (rest === "versions" && method === "POST") return json(201, { version: record(f, body?.note ?? null) });
    if ((r = rest.match(/^versions\/(\d+)$/))) {
      const v = f.versions.find((x) => x.version === Number(r[1]));
      return v ? json(200, v) : json(404, { error: { code: "not_found", message: `This flow has no version ${r[1]}. Only the newest 50 are kept.` } });
    }
    if (rest === "restore") {
      const v = f.versions.find((x) => x.version === body.version);
      if (!v) return json(404, notFound("version"));
      Object.assign(f, { graph: v.graph, guards: v.guards, layout: v.layout });
      record(f, `Restored version ${v.version}`);
      return json(200, shown(f));
    }
    if (rest === "export") return json(200, { $schema: "http://fake/api/v1/flows/schema", name: f.name, graph: f.graph, guards: f.guards, ...(Object.keys(f.layout).length ? { layout: f.layout } : {}) });
    if (rest === "runs" && method === "POST") return json(201, start(f, body ?? {}));
    if (rest === "runs") return json(200, { runs: runs.filter((x) => x.flowId === f.id).reverse() });
    return json(404, notFound("route"));
  };
  return { calls, fetch, client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch }) };
}

test("recipes.list and recipes.get", async () => {
  const { client, calls } = fake();
  const [r] = await client.recipes.list();
  assert.equal(r.id, "fix-until-pass");
  assert.equal(r.category, "Coding");
  assert.equal(r.guards.maxLoops, 5);
  assert.deepEqual(calls.at(-1), { method: "GET", path: "/recipes", query: "", body: undefined, auth: "Bearer qr_test" });
  await client.recipes.list({ level: "everyday" });
  assert.equal(calls.at(-1).path, "/recipes");
  assert.equal(calls.at(-1).query, "?level=everyday");
  assert.equal((await client.recipes.get("fix-until-pass")).name, "Fix until tests pass");
  assert.equal(calls.at(-1).path, "/recipes/fix-until-pass");
  await assert.rejects(client.recipes.get("nope"), (e) => e instanceof SandboxesError && e.status === 404 && e.code === "not_found");
});

test("flows.create from a graph, from a recipe and blank", async () => {
  const { client, calls } = fake();
  const a = await client.flows.create({ graph, guards: { maxLoops: 3 }, layout: { test: { x: 10, y: 20 } }, name: "Mine" });
  assert.equal(a.id, "flw_1");
  assert.equal(a.name, "Mine");
  assert.equal(a.runnable, true);
  assert.equal(a.graph.nodes[2].kind, "model");
  assert.deepEqual(calls.at(-1), {
    method: "POST", path: "/flows", query: "", auth: "Bearer qr_test",
    body: { graph, guards: { maxLoops: 3 }, layout: { test: { x: 10, y: 20 } }, name: "Mine" },
  });
  const b = await client.flows.create({ recipe: "fix-until-pass" });
  assert.equal(b.recipe, "fix-until-pass");
  assert.deepEqual(calls.at(-1).body, { recipe: "fix-until-pass" });
  const c = await client.flows.create();
  assert.equal(c.name, "Untitled flow");
  assert.deepEqual(calls.at(-1).body, {});
  await assert.rejects(client.flows.create({ recipe: "nope" }), (e) => e instanceof SandboxesError && e.status === 400 && e.code === "invalid_request");
});

test("flows.list, get, update and delete", async () => {
  const { client, calls } = fake();
  const a = await client.flows.create({ graph });
  const b = await client.flows.create({ recipe: "fix-until-pass", name: "Second" });
  const list = await client.flows.list();
  assert.deepEqual(list.map((f) => f.id), [b.id, a.id]);
  assert.equal(list[0].steps, 7);
  assert.equal(list[0].graph, undefined);
  assert.equal((await client.flows.get(a.id)).graph.start, "test");
  assert.equal(calls.at(-1).path, "/flows/flw_1");
  const saved = await client.flows.update(a.id, { name: "Renamed", guards: { budgetUsd: 1 } });
  assert.equal(saved.name, "Renamed");
  assert.equal(saved.graph.start, "test");
  assert.deepEqual(calls.at(-1), { method: "PUT", path: "/flows/flw_1", query: "", auth: "Bearer qr_test", body: { name: "Renamed", guards: { budgetUsd: 1 } } });
  assert.deepEqual(await client.flows.delete(a.id), { id: a.id, deleted: true });
  assert.equal(calls.at(-1).method, "DELETE");
  await assert.rejects(client.flows.get(a.id), (e) => e instanceof SandboxesError && e.status === 404);
});

test("flow versions: list, get, save and restore", async () => {
  const { client, calls } = fake();
  const f = await client.flows.create({ graph });
  await client.flows.update(f.id, { graph: { ...graph, nodes: graph.nodes.slice(0, 1), edges: [] } });
  assert.equal(await client.flows.saveVersion(f.id, { note: "One step" }), 2);
  assert.deepEqual(calls.at(-1), { method: "POST", path: "/flows/flw_1/versions", query: "", auth: "Bearer qr_test", body: { note: "One step" } });
  assert.equal(await client.flows.saveVersion(f.id), 3);
  const versions = await client.flows.versions(f.id);
  assert.deepEqual(versions.map((v) => [v.version, v.note, v.steps]), [[3, null, 1], [2, "One step", 1], [1, "Created", 7]]);
  assert.equal(versions[0].graph, undefined);
  const one = await client.flows.version(f.id, 1);
  assert.equal(one.graph.nodes.length, 7);
  assert.equal(calls.at(-1).path, "/flows/flw_1/versions/1");
  const back = await client.flows.restore(f.id, 1);
  assert.equal(back.graph.nodes.length, 7);
  assert.deepEqual(calls.at(-1).body, { version: 1 });
  assert.equal((await client.flows.versions(f.id))[0].note, "Restored version 1");
  await assert.rejects(client.flows.version(f.id, 99), (e) => e instanceof SandboxesError && e.status === 404 && /newest 50/.test(e.message));
});

test("running a flow: flows.run, runs.create({ flow }) and flows.runs", async () => {
  const { client, calls } = fake();
  const f = await client.flows.create({ recipe: "fix-until-pass" });
  const a = await client.flows.run(f.id, { guards: { maxLoops: 2 }, metadata: { who: "test" } });
  assert.equal(a.flowId, f.id);
  assert.equal(a.flowVersion, 1);
  assert.equal(a.status, "queued");
  assert.deepEqual(calls.at(-1), { method: "POST", path: "/flows/flw_1/runs", query: "", auth: "Bearer qr_test", body: { guards: { maxLoops: 2 }, metadata: { who: "test" } } });
  await client.flows.run(f.id);
  assert.deepEqual(calls.at(-1).body, {});
  const before = calls.length;
  assert.deepEqual(client.flows.agUi(f.id), { url: "http://fake/api/v1/flows/flw_1/ag-ui", headers: { Authorization: "Bearer qr_test" } });
  assert.equal(client.runs.agUi("run/1").url, "http://fake/api/v1/runs/run%2F1/ag-ui");
  assert.equal(calls.length, before, "it only says where to connect");
  const c = await client.runs.create({ flow: f.id, size: { cpus: 2 } });
  assert.equal(c.flowId, f.id);
  assert.deepEqual(calls.at(-1), { method: "POST", path: "/runs", query: "", auth: "Bearer qr_test", body: { flow: "flw_1", size: { cpus: 2 } } });
  const runs = await client.flows.runs(f.id, { limit: 5 });
  assert.deepEqual(runs.map((r) => r.id), ["run_3", "run_2", "run_1"]);
  assert.equal(calls.at(-1).query, "?limit=5");
  await assert.rejects(client.flows.run("flw_nope"), (e) => e instanceof SandboxesError && e.status === 404);
});

test("simulating a flow and a recipe", async () => {
  const { client, calls } = fake();
  const f = await client.flows.create({ graph, guards: { maxLoops: 3 } });
  const sim = await client.flows.simulate(f.id, { size: { cpus: 2 } });
  assert.equal(sim.graph, "Triage, then fix");
  assert.equal(sim.guards.maxLoops, 3);
  assert.equal(sim.forecast.trials, 2000);
  assert.deepEqual(calls.at(-1), { method: "POST", path: "/graphs/simulate", query: "", auth: "Bearer qr_test", body: { flow: "flw_1", size: { cpus: 2 } } });
  await client.graphs.simulate({ flow: f.id, guards: { budgetUsd: 1 } });
  assert.deepEqual(calls.at(-1).body, { flow: "flw_1", guards: { budgetUsd: 1 } });
  assert.equal((await client.graphs.simulate({ recipe: "fix-until-pass" })).recipe, "fix-until-pass");
  assert.deepEqual(calls.at(-1).body, { recipe: "fix-until-pass" });
});

test("flows.validate, export and schema: the flow JSON round trip", async () => {
  const { client, calls } = fake();
  const ok = await client.flows.validate({ graph, guards });
  assert.equal(ok.valid, true);
  assert.deepEqual(ok.sandboxes, { atOnce: 1, limit: 3, plan: "free" });
  assert.equal(ok.policy.fix, "Has no network");
  assert.deepEqual(calls.at(-1), { method: "POST", path: "/flows/validate", query: "", body: { graph, guards }, auth: "Bearer qr_test" });

  // A problem is an answer, not an error: valid false with where it points.
  const wide = { ...graph, nodes: [...graph.nodes, { id: "split", kind: "fork", lanes: ["A", "B", "C"] }] };
  const no = await client.flows.validate({ graph: wide });
  assert.equal(no.valid, false);
  assert.equal(no.problems[0].code, "plan_limit");
  const empty = await client.flows.validate({ graph: { start: "x", nodes: [], edges: [] } });
  assert.equal(empty.problems[0].path, "/graph/nodes");

  const f = await client.flows.create({ graph, guards, name: "Mine" });
  assert.equal((await client.flows.validate({ flow: f.id })).valid, true);
  assert.deepEqual(calls.at(-1).body, { flow: f.id });

  const doc = await client.flows.export(f.id);
  assert.equal(calls.at(-1).path, `/flows/${f.id}/export`);
  assert.equal(doc.name, "Mine");
  assert.equal("id" in doc, false);
  assert.equal("layout" in doc, false);
  const copy = await client.flows.create(doc);
  assert.equal(copy.name, "Mine");
  assert.equal(calls.at(-1).body.$schema, "http://fake/api/v1/flows/schema");

  assert.equal((await client.flows.schema()).title, "Agent Playground flow");
  assert.equal(calls.at(-1).path, "/flows/schema");
});

test("flows.draft: plain words to a checked flow", async () => {
  const { client, calls } = fake();
  const d = await client.flows.draft({ description: "every Monday, summarize last week's issues" });
  assert.deepEqual(calls.at(-1).body, { description: "every Monday, summarize last week's issues" });
  assert.equal(calls.at(-1).path, "/flows/draft");
  assert.equal(d.summary.length, 2);
  assert.equal(d.graph.nodes[1].question, "Fetch passed");
  assert.equal(d.flowId, undefined);
  const saved = await client.flows.draft({ description: "every Monday, summarize last week's issues", key: "CLAUDE_WORK", save: true });
  assert.equal(saved.flowId, "flw_draft");
  assert.equal(saved.key, "CLAUDE_WORK");
});

test("flows.yaml: YAML text goes as it is with Content-Type application/yaml, and export asks for YAML", async () => {
  const sent = [];
  const y = "name: Mine\ngraph:\n  start: test\n";
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    sent.push({ method: init.method ?? "GET", path: u.pathname.replace(/^\/api\/v1/, "") + u.search, type: init.headers?.["Content-Type"] ?? null, body: init.body ?? null });
    if (u.searchParams.get("format") === "yaml") return new Response(y, { headers: { "content-type": "application/yaml" } });
    if (u.pathname.endsWith("/flows/validate")) return new Response(JSON.stringify({ valid: true, problems: [] }), { headers: { "content-type": "application/json" } });
    if (init.method === "POST" && u.pathname.endsWith("/flows")) return new Response(JSON.stringify({ error: { code: "invalid_yaml", message: "1.10 reads as the number 1.1 (line 2, column 10)" } }), { status: 400 });
    return new Response(JSON.stringify({ id: "flw_1", name: "Mine" }), { headers: { "content-type": "application/json" } });
  };
  const qr = new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch });
  assert.equal((await qr.flows.yaml.validate(y)).valid, true);
  assert.equal((await qr.flows.yaml.update("flw_1", y)).id, "flw_1");
  assert.equal(await qr.flows.yaml.export("flw_1"), y);
  await assert.rejects(qr.flows.yaml.create("a: 1.10\n"), (e) => e instanceof SandboxesError && e.code === "invalid_yaml");
  assert.deepEqual(sent.map((s) => [s.method, s.path, s.type, s.body]), [
    ["POST", "/flows/validate", "application/yaml", y],
    ["PUT", "/flows/flw_1", "application/yaml", y],
    ["GET", "/flows/flw_1/export?format=yaml", null, null],
    ["POST", "/flows", "application/yaml", "a: 1.10\n"],
  ]);
});

test("agents: list, the Library, one Library agent, and use copies it from its recipe or its graph", async () => {
  const calls = [];
  const agentGraph = { start: "a", nodes: [{ id: "a", kind: "agent", goal: "Edit the text" }], edges: [] };
  const agentGuards = { maxLoops: 1, timeSec: 600, budgetUsd: 0.4 };
  const library = {
    "writing-editor": { id: "writing-editor", name: "Writing editor", recipe: null },
    "fix-until-pass": { id: "fix-until-pass", name: "Test fixer", recipe: "fix-until-pass" },
  };
  const json = (status, body) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  const fetch = async (url, init = {}) => {
    const path = new URL(url).pathname.replace(/^\/api\/v1/, "");
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({ method: init.method, path, body });
    if (path === "/agents") return json(200, { agents: [{ id: "flw_1", name: "Mine", memory: true, memoryWaiting: 2 }] });
    if (path === "/agents/library") return json(200, { agents: Object.values(library) });
    const one = /^\/agents\/library\/([\w-]+)$/.exec(path);
    if (one) return library[one[1]] ? json(200, { ...library[one[1]], graph: agentGraph, guards: agentGuards }) : json(404, notFound("agent in the Library"));
    if (path === "/flows" && init.method === "POST") return json(201, { id: "flw_9", name: body.name, recipe: body.recipe ?? null });
    return json(404, notFound("route"));
  };
  const qr = new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch });
  assert.equal((await qr.agents.list())[0].memoryWaiting, 2);
  assert.deepEqual((await qr.agents.library()).map((a) => a.id), ["writing-editor", "fix-until-pass"]);
  assert.deepEqual((await qr.agents.libraryAgent("writing-editor")).graph, agentGraph);
  await qr.agents.use("writing-editor");
  assert.deepEqual(calls.at(-1).body, { name: "Writing editor", graph: agentGraph, guards: agentGuards });
  assert.equal((await qr.agents.use("fix-until-pass", { name: "Fixer" })).recipe, "fix-until-pass");
  assert.deepEqual(calls.at(-1).body, { recipe: "fix-until-pass", name: "Fixer" });
  await assert.rejects(qr.agents.use("nope"), (e) => e instanceof SandboxesError && e.status === 404);
});
