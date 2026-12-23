// What the tools tell a model. Build first: npm run build, then node --test ai/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { SandboxSession, TOOLS } from "../dist/index.js";

test("run_code gives the last expression's value as the result, and what display() showed beside it", async () => {
  const runCode = TOOLS.find((t) => t.name === "run_code");
  const answer = async (...results) => {
    const sandbox = { runCode: async () => ({ stdout: "", stderr: "", results, error: null, execution: { status: "completed" } }) };
    return JSON.parse(await runCode.run(new SandboxSession({ sandbox }), { code: "..." }));
  };
  const [head, five, figure] = [{ text: "<head>" }, { text: "5", main: true }, { text: "<Figure>", png: "cG5n" }];
  assert.deepEqual(await answer(head, five, figure), { stdout: "", result: "5", displayed: "<head>", figures: 1 });
  assert.deepEqual(await answer(five), { stdout: "", result: "5" });
  // A kernel from before display() marks nothing: its first result is the value.
  assert.deepEqual(await answer({ text: "5" }, figure), { stdout: "", result: "5", figures: 1 });
});
