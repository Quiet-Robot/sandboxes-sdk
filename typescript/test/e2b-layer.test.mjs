// The E2B-shaped layer's time limits and errors, and what runCode says when it is stopped.
// Build first: npm run build -w typescript, then node --test typescript/test
import { test } from "node:test";
import assert from "node:assert/strict";
import { Sandbox, CommandExitError } from "../dist/e2b.js";
import { Sandbox as Native } from "../dist/index.js";

const done = { id: "ex_1", status: "completed", exitCode: 0, stdout: "ok", stderr: "" };

test("a limit of zero is no limit in the foreground", async () => {
  const ran = [];
  const sbx = new Sandbox({
    spawn: async (cmd, o) => (ran.push(["spawn", o.timeoutMs]), { wait: async () => done }),
    exec: async (cmd, o) => (ran.push(["exec", o.timeoutMs]), done),
  });
  assert.equal((await sbx.commands.run("make", { timeoutMs: 0 })).stdout, "ok");
  assert.equal((await sbx.commands.run("make")).stdout, "ok");
  assert.deepEqual(ran, [["spawn", 0], ["exec", 60_000]]);
});

test("a failed command says what it wrote to stderr", () => {
  const err = new CommandExitError({ exitCode: 2, stdout: "", stderr: "no such file" });
  assert.match(err.message, /exited with code 2\nno such file/);
});

test("code stopped at its time limit says so", async () => {
  const sbx = Object.create(Native.prototype);
  sbx.exec = async () => ({ status: "completed", exitCode: 137, stdout: "", stderr: "", timedOut: true });
  const { error } = await sbx.runCode("while True: pass");
  assert.equal(error.name, "TimeoutError");
  assert.match(error.value, /^The cell ran past its 300 s limit/);
});
