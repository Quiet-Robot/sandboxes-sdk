// search_docs and intent: the catalog only names tools that exist, goals find the right entry,
// and the tools answer against a stand-in for the docs site.
// Build first: npm run build (the SDK and this server), then npm test -w mcp
import { test } from "node:test";
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { Sandboxes } from "@quietrobot/sandboxes";
import { createServer } from "../dist/server.js";
import { INTENTS, matchIntents, searchDocs } from "../dist/docs.js";

async function connect() {
  const { server } = createServer({ client: new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch: async () => new Response("{}") }), keep: true });
  const [a, b] = InMemoryTransport.createLinkedPair();
  await server.connect(a);
  const c = new Client({ name: "test", version: "1" });
  await c.connect(b);
  return c;
}

const hit = { title: "Pause and resume", product: "Sandboxes", heading: "Pause when idle", url: "https://www.quietrobot.ai/docs/sandboxes/pause-and-resume#pause-when-idle", markdown: "https://www.quietrobot.ai/docs/sandboxes/pause-and-resume.md", snippet: "autoPauseSec pauses it" };

test("every tool and doc the catalog names exists", async () => {
  const c = await connect();
  const names = new Set((await c.listTools()).tools.map((t) => t.name));
  assert.ok(names.has("search_docs") && names.has("intent"));
  // Only the hosted server (api.quietrobot.ai/mcp) has these; the web copy's test checks them there.
  const hostedOnly = new Set(["github_runners_setup"]);
  for (const i of INTENTS) {
    for (const t of i.tools) assert.ok(names.has(t) || hostedOnly.has(t), `${i.id}: no tool ${t}`);
    if (i.example) assert.ok(i.tools.includes(i.example.tool), `${i.id}: example tool ${i.example.tool} not in its tools`);
    assert.ok(i.docs.length && i.docs.every((d) => d.endsWith(".md")));
  }
});

test("goals find their entry", () => {
  const top = (g) => matchIntents(g)[0]?.id;
  assert.equal(top("run my tests on every push in GitHub Actions"), "github-runners");
  assert.equal(top("I want to pause the sandbox so I stop paying while it's idle"), "pause-save");
  assert.equal(top("let the agent call the Anthropic API without seeing the key"), "secrets-keys");
  assert.equal(top("block the internet except github"), "network");
  assert.equal(top("share a link to the dev server I started"), "web-preview");
  assert.equal(top("build a workflow that drafts my weekly summary"), "playground-build");
  assert.equal(top("clone my repo, run its tests and show me the web app"), "repo-tests");
  assert.equal(top("run untrusted javascript safely"), "run-code");
  assert.equal(top("run a long job in the background and stream its output"), "run-code");
  assert.equal(top("run docker compose with postgres"), "docker");
  assert.equal(top("build a custom image from a Dockerfile"), "custom-template");
  assert.equal(top("switch from E2B"), "switch");
  assert.deepEqual(matchIntents("zzzz qqqq"), []);
});

test("searchDocs sends the query and product", async () => {
  let url;
  const r = await searchDocs("pause a sandbox", { product: "sandboxes", limit: 3, fetch: async (u) => ((url = new URL(u)), new Response(JSON.stringify({ query: "x", count: 1, results: [hit] }))) });
  assert.equal(url.pathname, "/api/docs/search");
  assert.equal(url.searchParams.get("q"), "pause a sandbox");
  assert.equal(url.searchParams.get("product"), "sandboxes");
  assert.equal(url.searchParams.get("limit"), "3");
  assert.equal(r.results[0].heading, "Pause when idle");
  await assert.rejects(searchDocs("x y", { fetch: async () => new Response("no", { status: 503 }) }), /503/);
});

test("the tools answer, and intent still answers when the site is down", async () => {
  const c = await connect();
  const real = globalThis.fetch;
  try {
    globalThis.fetch = async () => new Response(JSON.stringify({ query: "x", count: 1, results: [hit] }));
    const s = await c.callTool({ name: "search_docs", arguments: { query: "pause a sandbox" } });
    assert.match(s.content[0].text, /Pause when idle/);
    const i = await c.callTool({ name: "intent", arguments: { goal: "pause the sandbox while idle" } });
    const body = JSON.parse(i.content[0].text);
    assert.deepEqual(body.ways[0].tools.slice(0, 2), ["pause_sandbox", "resume_sandbox"]);
    assert.equal(body.docs[0].markdown, hit.markdown);
    globalThis.fetch = async () => new Response("down", { status: 503 });
    const d = await c.callTool({ name: "intent", arguments: { goal: "pause the sandbox while idle" } });
    assert.ok(JSON.parse(d.content[0].text).ways.length);
    const e = await c.callTool({ name: "search_docs", arguments: { query: "pause a sandbox" } });
    assert.equal(e.isError, true);
  } finally {
    globalThis.fetch = real;
  }
});
