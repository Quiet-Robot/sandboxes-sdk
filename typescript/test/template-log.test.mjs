// waitForTemplate hands over a build's output as it comes, each line once,
// also when the API has dropped the start of a long log.
// Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandboxes } from "../dist/index.js";

test("waitForTemplate gives each new part of a rebuild's log once", async (t) => {
  t.mock.method(globalThis, "setTimeout", (fn) => (queueMicrotask(fn), 0));
  const long = "x".repeat(600);
  const logs = [null, "step 1\n", `step 1\n${long}step 2\n`, `${long}step 2\nstep 3\n`];
  let i = -1;
  const fetch = async (url) => {
    const build = new URL(url).pathname.includes("/template-builds/");
    if (!build) i++;
    const body = build ? { id: "b1", log: logs[i] } : { id: "t1", name: "mine", status: "ready", builds: [{ id: "b1", status: i === logs.length - 1 ? "ready" : "building" }, { id: "b0", status: "ready" }] };
    return new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
  };
  const client = new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch });
  const got = [];
  await client.waitForTemplate("mine", 60_000, (s) => got.push(s));
  assert.deepEqual(got, ["step 1\n", `${long}step 2\n`, "step 3\n"]);
});

for (const status of ["failed", "cancelled"])
  test(`waitForTemplate throws when a rebuild is ${status}, though the older image works`, async () => {
    const body = { id: "t1", name: "mine", status: "ready", builds: [{ id: "b1", status, error: "step 2 exited 1" }] };
    const fetch = async () => new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
    const client = new Sandboxes({ apiKey: "qr_test", baseUrl: "http://fake", fetch });
    await assert.rejects(client.waitForTemplate("mine"), { code: "build_failed", message: /step 2 exited 1/ });
  });
