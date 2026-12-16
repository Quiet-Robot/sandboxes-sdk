// searchDocs: the request it makes, against a stand-in for the docs site.
// Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { searchDocs } from "../dist/index.js";

test("searchDocs sends the query, product and limit and returns the hits", async () => {
  let url;
  const hit = { title: "Pause and resume", product: "Sandboxes", heading: "Pause when idle", url: "u", markdown: "m.md", snippet: "s" };
  const r = await searchDocs("pause a sandbox", { product: "sandboxes", limit: 3, fetch: async (u) => ((url = new URL(u)), new Response(JSON.stringify({ query: "q", count: 1, results: [hit] }))) });
  assert.equal(url.pathname, "/api/docs/search");
  assert.equal(url.searchParams.get("q"), "pause a sandbox");
  assert.equal(url.searchParams.get("product"), "sandboxes");
  assert.equal(url.searchParams.get("limit"), "3");
  assert.equal(r.results[0].markdown, "m.md");
  await assert.rejects(searchDocs("x y", { fetch: async () => new Response("no", { status: 500 }) }), /500/);
});
