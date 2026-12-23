// The Agent Playground tools against a stand-in for the API (an in-memory
// fetch): what each call sends and what the agent gets back.
// Build first: npm run build (the SDK and this server), then npm test -w mcp
import { test } from "node:test";
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { Sandboxes } from "@quietrobot/sandboxes";
import { createServer } from "../dist/server.js";

const graph = { start: "test", nodes: [{ id: "test", kind: "run", cmd: "pytest -q" }, { id: "fix", kind: "agent", goal: "Make the tests pass", done: "pytest -q" }], edges: [{ from: "test", to: "fix", when: "fail" }, { from: "fix", to: "test" }], secrets: ["ANTHROPIC_API_KEY"] };
const guards = { maxLoops: 5, timeSec: 300, budgetUsd: 0.25 };

function fake() {
  const calls = [];
  let polls = 0;
  const json = (status, body) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  const run = (status) => ({ id: "run_1", name: "Fix", status, flowId: "flw_1", flowVersion: 1, loops: 1, costUsd: 0.002, elapsedSec: 9, stopReason: null, error: null, guards, graph, steps: [{ id: "s1", node: "test", label: "Test", status: "fail", message: null, output: "1 failed" }, { id: "s2", node: "fix", label: "Fix", status: status === "done" ? "ok" : "running", message: null, output: null }] });
  const fetch = async (url, init = {}) => {
    const path = new URL(url).pathname.replace(/^\/api\/v1/, "");
    const method = init.method ?? "GET";
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({ method, path, body });
    if (path === "/recipes") return json(200, { recipes: [{ id: "fix-until-pass", name: "Fix until tests pass", category: "Coding", description: "Test, fix, test again.", guards, graph }] });
    if (path === "/flows" && method === "GET") return json(200, { flows: [{ id: "flw_1", name: "Fix", steps: 2, runnable: true, problem: null }] });
    if (path === "/flows" && method === "POST") return json(201, { id: "flw_2", name: body.name ?? "Fix until tests pass", graph: body.graph ?? graph, guards, layout: {}, runnable: true, problem: null, updatedAt: "now" });
    if (path === "/flows/flw_1" && method === "PUT") return json(200, { id: "flw_1", name: body.name, graph: body.graph, guards, layout: {}, runnable: false, problem: "step b: cmd is required", updatedAt: "later" });
    if (path === "/flows/flw_1/export") return json(200, { $schema: "x", name: "Fix", graph, guards });
    if (path === "/flows/draft") return json(201, { name: "Weekly summary", summary: ["Fetches the issues."], graph, guards, key: "ANTHROPIC_API_KEY", costUsd: 0.04, flowId: "flw_9" });
    if (path === "/flows/validate")
      return json(200, body.graph?.nodes?.length > 2
        ? { valid: false, problems: [{ message: "Needs Pay as you go: runs 4 sandboxes at once, and Free runs 3", code: "plan_limit" }], sandboxes: { atOnce: 4, limit: 3, plan: "free" }, policy: {} }
        : { valid: true, problems: [], sandboxes: { atOnce: 1, limit: 3, plan: "free" }, policy: { fix: "The agent's commands are checked against the approval rules as it runs" } });
    if (path === "/flows/flw_1/runs" && method === "POST") return json(201, run("queued"));
    if (path === "/runs/run_1") return json(200, run(++polls >= 2 ? "done" : "running"));
    if (path === "/runs/run_1/cancel") return json(200, run("cancelled"));
    return json(404, { error: { code: "not_found", message: "no" } });
  };
  return { calls, fetch };
}

async function connect(api) {
  const { server } = createServer({ client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch: api.fetch }), keep: true });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await server.connect(a);
  const c = new Client({ name: "test", version: "1" });
  await c.connect(b);
  return c;
}
const call = async (c, name, args = {}) => {
  const r = await c.callTool({ name, arguments: args });
  return { error: r.isError === true, text: r.content[0].text, data: (() => { try { return JSON.parse(r.content[0].text); } catch { return null; } })() };
};

test("the Playground tools are listed with honest hints", async () => {
  const c = await connect(fake());
  const tools = Object.fromEntries((await c.listTools()).tools.map((t) => [t.name, t]));
  for (const n of ["list_recipes", "list_flows", "get_flow", "validate_flow", "save_flow", "run_flow", "get_run", "cancel_run", "draft_flow"]) assert.ok(tools[n], n);
  assert.equal(tools.draft_flow.annotations.readOnlyHint, false);
  assert.match(tools.save_flow.description + tools.validate_flow.description, /question/);
  const drafted = (await call(c, "draft_flow", { description: "every Monday, summarize the issues", save: true })).data;
  assert.equal(drafted.flowId, "flw_9");
  assert.deepEqual(drafted.summary, ["Fetches the issues."]);
  for (const n of ["list_recipes", "list_flows", "get_flow", "validate_flow", "get_run"]) assert.equal(tools[n].annotations.readOnlyHint, true, n);
  assert.equal(tools.cancel_run.annotations.destructiveHint, true);
  assert.match(tools.validate_flow.description, /the trial runs 1 without a card/);
});

test("list, get, validate and save a flow", async () => {
  const api = fake();
  const c = await connect(api);
  assert.equal((await call(c, "list_recipes")).data[0].id, "fix-until-pass");
  assert.equal((await call(c, "list_flows")).data[0].id, "flw_1");
  const got = (await call(c, "get_flow", { flowId: "flw_1" })).data;
  assert.equal(got.id, "flw_1");
  assert.equal(got.graph.nodes[1].kind, "agent");

  const ok = (await call(c, "validate_flow", { flow: { graph, guards } })).data;
  assert.equal(ok.valid, true);
  assert.deepEqual(api.calls.at(-1), { method: "POST", path: "/flows/validate", body: { graph, guards } });
  const wide = { ...graph, nodes: [...graph.nodes, { id: "split", kind: "fork", lanes: ["A", "B", "C"] }] };
  const no = (await call(c, "validate_flow", { flow: { graph: wide } })).data;
  assert.equal(no.valid, false);
  assert.equal(no.problems[0].code, "plan_limit");
  assert.equal((await call(c, "validate_flow", { flowId: "flw_1" })).data.valid, true);
  assert.deepEqual(api.calls.at(-1).body, { flow: "flw_1" });
  assert.equal((await call(c, "validate_flow", {})).error, true);

  const made = (await call(c, "save_flow", { flow: { name: "Mine", graph, guards } })).data;
  assert.equal(made.id, "flw_2");
  assert.deepEqual(api.calls.at(-1), { method: "POST", path: "/flows", body: { name: "Mine", graph, guards } });
  assert.equal((await call(c, "save_flow", { recipe: "fix-until-pass" })).data.name, "Fix until tests pass");
  const draft = (await call(c, "save_flow", { flowId: "flw_1", flow: { name: "Edited", graph: { ...graph, nodes: [{ id: "b", kind: "run" }] } } })).data;
  assert.equal(draft.runnable, false);
  assert.match(draft.problem, /cmd is required/);
  assert.equal(api.calls.at(-1).method, "PUT");
  assert.equal((await call(c, "save_flow", { recipe: "x", flowId: "flw_1" })).error, true);
});

test("run a flow, follow it and cancel it", async () => {
  const api = fake();
  const c = await connect(api);
  const r = (await call(c, "run_flow", { flowId: "flw_1", guards: { maxLoops: 3 }, waitSec: 0 })).data;
  assert.equal(r.status, "queued");
  assert.deepEqual(api.calls.at(-1).body, { guards: { maxLoops: 3 }, metadata: { startedBy: "mcp", mcpClient: "test 1" } });
  assert.equal(r.steps[0].output, "1 failed");
  const done = (await call(c, "get_run", { runId: "run_1", waitSec: 10 })).data;
  assert.equal(done.status, "done");
  assert.equal(done.steps[1].status, "ok");
  assert.equal((await call(c, "cancel_run", { runId: "run_1" })).data.status, "cancelled");
});

test("validate_flow, save_flow and get_flow take and give YAML, sent to the API as YAML", async () => {
  const sent = [];
  const y = "name: Fix\ngraph:\n  start: test\n";
  const json = (status, body) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  const fetch = async (url, init = {}) => {
    const u = new URL(url);
    const path = u.pathname.replace(/^\/api\/v1/, "");
    sent.push({ method: init.method ?? "GET", path: path + u.search, type: init.headers?.["Content-Type"] ?? null, body: init.body ?? null });
    if (u.searchParams.get("format") === "yaml") return new Response(y, { headers: { "content-type": "application/yaml" } });
    if (path === "/flows/validate") return json(200, { valid: true, problems: [], policy: {} });
    if (path === "/flows") return json(201, { id: "flw_2", name: "Fix", graph, guards, layout: {}, runnable: true, problem: null, updatedAt: "now" });
    if (path === "/flows/flw_2") return json(200, { id: "flw_2", name: "Renamed", graph, guards, layout: {}, runnable: true, problem: null, updatedAt: "later" });
    return json(404, { error: { code: "not_found", message: "no" } });
  };
  const c = await connect({ calls: [], fetch });
  const text = (r) => r.content[0].text;
  assert.equal(JSON.parse(text(await c.callTool({ name: "validate_flow", arguments: { yaml: y } }))).valid, true);
  assert.deepEqual(sent.at(-1), { method: "POST", path: "/flows/validate", type: "application/yaml", body: y });
  const saved = JSON.parse(text(await c.callTool({ name: "save_flow", arguments: { yaml: y, name: "Renamed" } })));
  assert.equal(saved.name, "Renamed");
  assert.equal(sent.at(-2).type, "application/yaml");
  assert.equal(text(await c.callTool({ name: "get_flow", arguments: { flowId: "flw_1", format: "yaml" } })), y);
  assert.ok((await c.callTool({ name: "save_flow", arguments: { yaml: y, flow: { graph } } })).isError);
});

test("the agents tools: list agents and the Library, and save_flow copies a Library agent from its recipe or its graph", async () => {
  const calls = [];
  const agentGraph = { start: "a", nodes: [{ id: "a", kind: "agent", goal: "Edit the text" }], edges: [] };
  const agentGuards = { maxLoops: 1, timeSec: 600, budgetUsd: 0.4 };
  const uses = { agents: 1, skills: ["plain-style"], helpers: [], apps: [], approvals: 0, memory: true };
  const library = {
    "writing-editor": { id: "writing-editor", name: "Writing editor", purpose: "Edits your writing", category: "Office", level: "everyday", recipe: null, needsKey: true, ...uses },
    "agent-fix-test": { id: "agent-fix-test", name: "Test fixer", purpose: "Fixes tests", category: "Coding", level: "advanced", recipe: "agent-fix-test", needsKey: true, ...uses, skills: [], memory: false },
  };
  const json = (status, body) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  const fetch = async (url, init = {}) => {
    const path = new URL(url).pathname.replace(/^\/api\/v1/, "");
    const method = init.method ?? "GET";
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({ method, path, body });
    if (path === "/agents") return json(200, { agents: [{ id: "flw_1", name: "Mine", recipe: null, purpose: "Edit the text", runnable: true, problem: null, ...uses, memoryWaiting: 2, lastRun: null, createdAt: "t", updatedAt: "t" }] });
    if (path === "/agents/library") return json(200, { agents: Object.values(library) });
    const one = /^\/agents\/library\/([\w-]+)$/.exec(path);
    if (one && library[one[1]]) return json(200, { ...library[one[1]], graph: agentGraph, guards: agentGuards });
    if (path === "/flows" && method === "POST") return json(201, { id: "flw_9", name: body.name, recipe: body.recipe ?? null, graph: agentGraph, guards: agentGuards, layout: {}, runnable: true, problem: null, updatedAt: "now" });
    return json(404, { error: { code: "not_found", message: "no" } });
  };
  const c = await connect({ calls, fetch });
  const tools = Object.fromEntries((await c.listTools()).tools.map((t) => [t.name, t]));
  for (const n of ["list_agents", "list_agent_library"]) assert.equal(tools[n].annotations.readOnlyHint, true, n);
  assert.equal((await call(c, "list_agents")).data[0].memoryWaiting, 2);
  assert.equal(calls.at(-1).path, "/agents");
  assert.equal((await call(c, "list_agent_library")).data.length, 2);
  assert.deepEqual((await call(c, "list_agent_library", { id: "writing-editor" })).data.graph, agentGraph);
  // A Library agent of its own is saved from its graph and guards, named like its card.
  assert.equal((await call(c, "save_flow", { agent: "writing-editor" })).data.id, "flw_9");
  assert.deepEqual(calls.at(-1).body, { name: "Writing editor", graph: agentGraph, guards: agentGuards });
  // One that is a recipe is saved from the recipe, so the flow keeps its id; a name given wins.
  assert.equal((await call(c, "save_flow", { agent: "agent-fix-test", name: "My fixer" })).data.recipe, "agent-fix-test");
  assert.deepEqual(calls.at(-1).body, { recipe: "agent-fix-test", name: "My fixer" });
  // Not with a recipe or flow JSON, and refused before any call.
  const before = calls.length;
  assert.equal((await call(c, "save_flow", { agent: "writing-editor", recipe: "agent-fix-test" })).error, true);
  assert.equal(calls.length, before);
});
