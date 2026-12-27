// The E2B-shaped layer: options, commands, files and errors, against an API that answers from a script.
// Build first: npm run build -w typescript, then node --test typescript/test
import { afterEach, beforeEach, test } from "node:test";
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { once } from "node:events";
import { mkdtempSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createRequire } from "node:module";
import * as e2b from "../dist/e2b.js";
import { Sandbox as Desktop } from "../dist/e2b-desktop.js";
import { Sandbox as Native, SandboxesError } from "../dist/index.js";

// How the layer runs something as root, the template's PATH kept.
const ROOT = 'sudo -E PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"';

const { Sandbox, CommandExitError } = e2b;
const INFO = { id: "sbx_1", name: null, status: "running", template: "base", metadata: {}, cpus: 2, memoryMb: 2048, createdAt: "2026-12-01T10:00:00Z", startedAt: null, deadlineAt: "2026-12-01T10:05:00Z" };
const real = globalThis.fetch;
const env = { ...process.env };

/** What was asked, as "METHOD /path" with its body, and what each is answered. */
let calls, answers;

beforeEach(() => {
  process.env.QR_API_KEY = "qr_live_test";
  delete process.env.QR_BASE_URL;
  delete process.env.E2B_API_KEY;
  calls = [];
  answers = {};
  globalThis.fetch = async (url, init) => {
    const { pathname, search, origin } = new URL(url);
    const path = pathname.replace("/api/v1", "");
    const body = typeof init.body === "string" && init.headers["Content-Type"] === "application/json" ? JSON.parse(init.body) : init.body;
    calls.push({ at: `${init.method} ${path}`, search, body, origin, key: init.headers.Authorization, init });
    let a = answers[`${init.method} ${path}`];
    if (typeof a === "function") a = await a(body, search, init);
    if (Array.isArray(a)) return Response.json({ error: { code: a[1], message: a[2] } }, { status: a[0] });
    return a instanceof Uint8Array ? new Response(a) : Response.json(a ?? INFO);
  };
});

afterEach(() => {
  globalThis.fetch = real;
  process.env = { ...env };
});

const exec = (o = {}) => ({ id: "ex_1", status: "completed", exitCode: 0, stdout: "", stderr: "", cmd: "x", timedOut: false, ...o });
const bodyOf = (at) => calls.filter((c) => c.at === at).at(-1)?.body;
const started = async (opts) => (await Sandbox.create(opts), bodyOf("POST /sandboxes"));

/** The API's answers for a command that streams these pieces of output, then ends. */
function streams(pieces, end = {}) {
  const left = pieces.map((p) => ({ stdout: "", stderr: "", out: 0, err: 0, missed: 0, done: false, exitCode: null, ...p }));
  answers["POST /sandboxes/sbx_1/exec"] = exec({ status: "running", exitCode: null });
  answers["GET /executions/ex_1/output"] = () => left.shift() ?? { stdout: "", stderr: "", out: 0, err: 0, missed: 0, done: true, exitCode: end.exitCode ?? 0 };
  answers["GET /executions/ex_1"] = exec(end);
}

test("create's options become ours", async () => {
  assert.deepEqual(await started({ envs: { A: "1" }, metadata: { m: "x" }, timeoutMs: 60_000, cpuCount: 4, memoryMB: 4096 }), { timeoutSec: 60, env: { A: "1" }, metadata: { m: "x" }, cpus: 4, memoryMb: 4096 });
  await Sandbox.create("code-interpreter-v1");
  assert.equal(bodyOf("POST /sandboxes").template, "code-interpreter");
  assert.equal((await started({ template: "my-own" })).template, "my-own");
  const snap = await started({ template: "snp_1" });
  assert.deepEqual([snap.snapshotId, snap.template], ["snp_1", undefined]);
  const disk = await started({ template: "dsk_1" });
  assert.deepEqual([disk.snapshotId, disk.template], ["dsk_1", undefined]);
  assert.equal((await started({ lifecycle: { onTimeout: "kill" } })).ephemeral, true);
  assert.equal((await started({ lifecycle: { onTimeout: { action: "pause" } } })).ephemeral, undefined);
  assert.deepEqual((await started({ volumeMounts: { "/home/sandbox/data": "v", "/home/sandbox/b": { name: "w" } } })).volumes, [{ name: "v", path: "/home/sandbox/data" }, { name: "w", path: "/home/sandbox/b" }]);
  assert.equal((await started({ quietrobot: { region: "eu-frankfurt" } })).region, "eu-frankfurt");
  await assert.rejects(Sandbox.create({ mcp: { x: {} } }), e2b.InvalidArgumentError);
});

test("network options become an egress mode", async () => {
  const mode = async (o) => (await started(o)).egress;
  assert.equal(await mode({}), undefined);
  assert.deepEqual(await mode({ allowInternetAccess: true }), { mode: "open" });
  assert.deepEqual(await mode({ allowInternetAccess: false }), { mode: "deny" });
  assert.deepEqual(await mode({ network: { denyOut: [e2b.ALL_TRAFFIC], allowOut: ["pypi.org"] } }), { mode: "allowlist", allow: ["pypi.org"] });
  assert.deepEqual(await mode({ network: { denyOut: ["evil.com"] } }), { mode: "open", deny: ["evil.com"] });
  assert.deepEqual(await mode({ network: { allowOut: "pypi.org", allowPublicTraffic: true } }), { mode: "open" });
  await assert.rejects(Sandbox.create({ network: { allowPublicTraffic: false } }), /exposePort\(port, "private"\)/);
  await assert.rejects(Sandbox.create({ network: { maskRequestHost: "x" } }), /network\.maskRequestHost isn't supported here/);
  await assert.rejects(Sandbox.create({ network: { allowOut: () => [] } }), e2b.InvalidArgumentError);
});

test("an E2B key or address gives way to ours", async () => {
  await Sandbox.create({ apiKey: "e2b_abc", domain: "e2b.app" });
  assert.deepEqual([calls[0].key, calls[0].origin], ["Bearer qr_live_test", "https://api.quietrobot.ai"]);
  await Sandbox.create({ domain: "qr.example.com" });
  assert.equal(calls[1].origin, "https://qr.example.com");
  // Ours never goes to a self-hosted E2B.
  await Sandbox.create({ apiKey: "e2b_abc", domain: "e2b.example.com" });
  assert.deepEqual([calls[2].key, calls[2].origin], ["Bearer qr_live_test", "https://api.quietrobot.ai"]);
  delete process.env.QR_API_KEY;
  await assert.rejects(Sandbox.create({ apiKey: "e2b_abc" }), (e) => e instanceof e2b.AuthenticationError && /That is an E2B key/.test(e.message));
  await assert.rejects(Sandbox.create(), e2b.AuthenticationError);
  process.env.E2B_API_KEY = "qr_live_other";
  await Sandbox.create();
  assert.equal(calls.at(-1).key, "Bearer qr_live_other");
});

test("API errors have E2B's names", async () => {
  const cases = [
    [[401, "unauthorized", "no"], e2b.AuthenticationError],
    [[404, "not_found", "no"], e2b.SandboxNotFoundError],
    [[404, "file_error", "no"], e2b.FileNotFoundError],
    [[409, "not_running", "no"], e2b.SandboxNotRunningError],
    [[429, "rate_limited", "no"], e2b.RateLimitError],
    [[503, "capacity", "no"], e2b.ServiceBusyError],
    [[408, "x", "no"], e2b.TimeoutError],
    [[500, "x", "No space left on device"], e2b.NotEnoughSpaceError],
    [[400, "invalid_request", "Unknown template \"nope\""], e2b.TemplateNotFoundError],
    [[400, "invalid_request", "no"], e2b.InvalidArgumentError],
    [[500, "x", "no"], e2b.SandboxError],
  ];
  for (const [answer, kind] of cases) {
    answers["POST /sandboxes"] = answer;
    const e = await Sandbox.create().catch((e) => e);
    assert.equal(e.constructor, kind);
    assert.ok(e instanceof SandboxesError);
    assert.deepEqual([e.status, e.code, e.name], [answer[0], answer[1], kind.name]);
    const outside = kind === e2b.AuthenticationError || kind === e2b.ServiceBusyError;
    assert.equal(e instanceof e2b.SandboxError, !outside);
  }
  assert.ok(new e2b.FileNotFoundError("x") instanceof e2b.NotFoundError);
  assert.ok(!(new e2b.SandboxError("x") instanceof e2b.TimeoutError));
});

test("a denied command is caught by both names", async () => {
  const sbx = await Sandbox.create();
  answers["POST /sandboxes/sbx_1/exec"] = exec({ status: "denied", approval: { decidedBy: "Sam", note: null } });
  const e = await sbx.commands.run("rm x").catch((e) => e);
  assert.ok(e instanceof e2b.CommandDeniedError && e instanceof e2b.SandboxError && !(e instanceof e2b.TimeoutError));
});

test("requestTimeoutMs ends a file call, and only that", async () => {
  const sbx = await Sandbox.create();
  answers["GET /sandboxes/sbx_1/files"] = (_b, _s, init) => new Promise((_, no) => init.signal.addEventListener("abort", () => no(init.signal.reason)));
  const keep = setTimeout(() => {}, 1000);
  await assert.rejects(sbx.files.read("x", { requestTimeoutMs: 20 }), e2b.TimeoutError);
  clearTimeout(keep);
  await sbx.getInfo();
  assert.equal(calls.at(-1).init.signal, undefined);
});

test("connect wakes a paused sandbox and refuses one that ended", async () => {
  answers["GET /sandboxes/sbx_1"] = { ...INFO, status: "archived" };
  const sbx = await Sandbox.connect("sbx_1", { timeoutMs: 90_000 });
  assert.deepEqual(calls.slice(-2).map((c) => c.at), ["POST /sandboxes/sbx_1/resume", "POST /sandboxes/sbx_1/timeout"]);
  assert.deepEqual(bodyOf("POST /sandboxes/sbx_1/timeout"), { timeoutSec: 90 });
  assert.equal((await sbx.getInfo()).state, "paused");
  assert.equal(await sbx.pause(), false);
  assert.equal((await Sandbox.resume("sbx_1")).sandboxId, "sbx_1");
  answers["GET /sandboxes/sbx_1"] = { ...INFO, status: "stopped" };
  await assert.rejects(Sandbox.connect("sbx_1"), e2b.SandboxNotFoundError);
  answers["GET /sandboxes/sbx_1"] = [404, "not_found", "no"];
  assert.equal(await Sandbox.kill("sbx_1"), false);
});

test("list pages like E2B's and can be awaited", async () => {
  answers["GET /sandboxes"] = { sandboxes: [1, 2, 3].map((n) => ({ ...INFO, id: `sbx_${n}` })) };
  const ids = (rows) => rows.map((s) => s.sandboxId);
  const pages = Sandbox.list({ limit: 2, query: { metadata: { a: "b" } } });
  assert.equal(calls.length, 0);
  assert.deepEqual([ids(await pages.nextItems()), pages.hasNext], [["sbx_1", "sbx_2"], true]);
  assert.deepEqual([ids(await pages.nextItems()), pages.hasNext], [["sbx_3"], false]);
  await assert.rejects(pages.nextItems(), e2b.SandboxError);
  assert.equal(calls.length, 1);
  assert.match(decodeURIComponent(calls[0].search), /status=running,pausing,paused,archived.*metadata=a=b/);
  const all = await Sandbox.list();
  assert.deepEqual([ids(all), all.hasNext, ids(await all.nextItems())], [["sbx_1", "sbx_2", "sbx_3"], true, ["sbx_1", "sbx_2", "sbx_3"]]);
});

test("snapshots", async () => {
  const sbx = await Sandbox.create();
  answers["POST /sandboxes/sbx_1/snapshot"] = { id: "snp_1", name: "a", sourceSandboxId: "sbx_1" };
  answers["GET /snapshots"] = { snapshots: [{ id: "snp_1", name: "a", sourceSandboxId: "sbx_1" }, { id: "snp_2", name: null, sourceSandboxId: "sbx_2" }] };
  assert.equal((await Sandbox.listSnapshots()).length, 2);
  assert.deepEqual([...(await sbx.listSnapshots())], [{ snapshotId: "snp_1", names: ["a"] }]);
  answers["DELETE /snapshots/snp_9"] = [404, "not_found", "no"];
  assert.equal(await Sandbox.deleteSnapshot("snp_9"), false);
});

test("a limit of zero is no limit in the foreground", async () => {
  const sbx = await Sandbox.create();
  streams([{ stdout: "ok" }]);
  assert.equal((await sbx.commands.run("make", { timeoutMs: 0 })).stdout, "ok");
  assert.deepEqual([bodyOf("POST /sandboxes/sbx_1/exec").background, bodyOf("POST /sandboxes/sbx_1/exec").timeoutMs], [true, 0]);
  answers["POST /sandboxes/sbx_1/exec"] = exec({ stdout: "ok" });
  assert.equal((await sbx.commands.run("make")).stdout, "ok");
  assert.equal(bodyOf("POST /sandboxes/sbx_1/exec").timeoutMs, 60_000);
});

test("a failed command says what it wrote to stderr", async () => {
  const err = new CommandExitError({ exitCode: 2, stdout: "", stderr: "no such file" });
  assert.match(err.message, /exited with code 2\nno such file/);
  assert.ok(err instanceof e2b.SandboxError);
  const sbx = await Sandbox.create();
  answers["POST /sandboxes/sbx_1/exec"] = exec({ exitCode: 3, stderr: "bad" });
  await assert.rejects(sbx.commands.run("x"), (e) => e instanceof CommandExitError && e.exitCode === 3 && e.stderr === "bad");
  answers["POST /sandboxes/sbx_1/exec"] = exec({ exitCode: 137, timedOut: true, stdout: "part" });
  await assert.rejects(sbx.commands.run("x", { timeoutMs: 1000 }), (e) => e instanceof e2b.TimeoutError && /limit of 1 s/.test(e.message) && e.stdout === "part");
});

test("another user's command goes through sudo, and shell picks the program", async () => {
  const sbx = await Sandbox.create();
  answers["POST /sandboxes/sbx_1/exec"] = exec();
  const sent = async (cmd, o) => (await sbx.commands.run(cmd, o), bodyOf("POST /sandboxes/sbx_1/exec").cmd);
  assert.equal(await sent("id", { user: "user" }), "id");
  assert.equal(await sent("echo 'a'", { user: "root" }), `${ROOT} bash -c 'cd -- '\\''/root'\\'' || exit; echo '\\''a'\\'''`);
  assert.equal(await sent("ls", { user: "root", cwd: "app" }), `${ROOT} bash -c 'cd -- '\\''/root/app'\\'' || exit; ls'`);
  assert.equal(bodyOf("POST /sandboxes/sbx_1/exec").cwd, undefined);
  assert.equal(await sent("id", { user: "bob" }), `sudo -E -u 'bob' PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH" bash -c 'id'`);
  assert.equal(await sent("id", { shell: ["/bin/sh", "-c"] }), "'/bin/sh' '-c' 'id'");
  await assert.rejects(sbx.commands.run("id", { shell: [] }), e2b.InvalidArgumentError);
});

test("a script that calls sudo by itself may: commands and terminals ask for it", async () => {
  const sbx = await Sandbox.create();
  answers["POST /sandboxes/sbx_1/exec"] = exec();
  await sbx.commands.run("sh install.sh");
  assert.equal(bodyOf("POST /sandboxes/sbx_1/exec").sudo, "auto");
  streams([], { exitCode: 0 });
  await (await sbx.commands.run("sh install.sh", { background: true })).wait();
  assert.equal(bodyOf("POST /sandboxes/sbx_1/exec").sudo, "auto");
  answers["POST /sandboxes/sbx_1/exec"] = exec();
  await sbx.runCode("sudo id", { language: "bash" });
  assert.equal(bodyOf("POST /sandboxes/sbx_1/exec").sudo, "auto");
  await sbx.raw.exec("sh install.sh");
  assert.equal(bodyOf("POST /sandboxes/sbx_1/exec").sudo, undefined);
});

test("a background command: callbacks, wait, kill and disconnect", async () => {
  const sbx = await Sandbox.create();
  streams([{ stdout: "a" }, { stderr: "e" }, { stdout: "b" }], { exitCode: 1 });
  const seen = [];
  const h = await sbx.commands.run("x", { background: true, onStdout: (d) => seen.push(d), onStderr: async (d) => seen.push(`!${d}`) });
  await assert.rejects(h.wait(), (e) => e.stdout === "ab" && e.stderr === "e" && e.exitCode === 1);
  assert.deepEqual([seen, h.exitCode, h.pid], [["a", "!e", "b"], 1, "ex_1"]);
  answers["POST /executions/ex_1/kill"] = [409, "not_running", "over"];
  assert.equal(await h.kill(), false);
  answers["GET /executions/ex_2"] = [404, "not_found", "no"];
  assert.equal(await sbx.commands.kill("ex_2"), false);
  streams([{ stdout: "a" }, { stdout: "b" }]);
  const left = await sbx.commands.run("x", { background: true });
  await left.disconnect();
  await assert.rejects(left.wait(), /Stopped reading/);
});

test("an aborted foreground command is stopped", async () => {
  const sbx = await Sandbox.create();
  streams([]);
  answers["GET /executions/ex_1/output"] = () => new Promise((ok) => setTimeout(() => ok({ stdout: "", stderr: "", out: 0, err: 0, missed: 0, done: true, exitCode: 0 }), 50));
  const stop = new AbortController();
  const run = sbx.commands.run("sleep 60", { signal: stop.signal });
  setTimeout(() => stop.abort(), 10);
  await assert.rejects(run, { name: "AbortError" });
  assert.ok(calls.some((c) => c.at === "POST /executions/ex_1/kill"));
});

test("terminals", async () => {
  const sbx = await Sandbox.create();
  streams([{ stdout: "$ " }]);
  answers["POST /sandboxes/sbx_1/terminal"] = exec({ status: "running" });
  const seen = [];
  const h = await sbx.pty.create({ cols: 80, rows: 24, onData: (d) => seen.push(new TextDecoder().decode(d)) });
  await h.wait();
  assert.equal(bodyOf("POST /sandboxes/sbx_1/terminal").sudo, "auto");
  assert.deepEqual(seen, ["$ "]);
  await sbx.pty.sendInput(h.pid, new TextEncoder().encode("ls\n"));
  assert.equal(bodyOf("POST /executions/ex_1/stdin").data, "ls\n");
  await sbx.pty.resize(h.pid, { cols: 100, rows: 30 });
  assert.deepEqual(bodyOf("POST /executions/ex_1/resize"), { cols: 100, rows: 30 });
});

test("files: formats, folders and details", async () => {
  const sbx = await Sandbox.create();
  answers["GET /sandboxes/sbx_1/files"] = new TextEncoder().encode("héy");
  assert.equal(await sbx.files.read("a"), "héy");
  assert.equal((await sbx.files.read("a", { format: "bytes" })).length, 4);
  assert.equal(await (await sbx.files.read("a", { format: "blob" })).text(), "héy");
  assert.equal(await new Response(await sbx.files.read("a", { format: "stream" })).text(), "héy");
  const row = (path, type) => ({ name: path.split("/").pop(), path, type, size: 1, modified: "2026-12-01T10:00:00Z" });
  answers["GET /sandboxes/sbx_1/files/list"] = (_b, s) => ({ path: "", entries: s.includes("sub") ? [row("/w/sub/b", "file")] : [row("/w/sub", "directory"), row("/w/a", "file")] });
  assert.deepEqual((await sbx.files.list("/w")).map((e) => [e.path, e.type]), [["/w/sub", "dir"], ["/w/a", "file"]]);
  assert.deepEqual((await sbx.files.list("/w", { depth: 2 })).map((e) => e.path), ["/w/sub", "/w/sub/b", "/w/a"]);
  answers["POST /sandboxes/sbx_1/exec"] = exec({ stdout: "/w/a\n644\n-rw-r--r--\nsandbox\nsandbox\n1700000000\n12\nregular file\n" });
  const info = await sbx.files.getInfo("/w/a");
  assert.deepEqual([info.mode, info.owner, info.size, info.type, info.modifiedTime.getTime()], [0o644, "sandbox", 12, "file", 1.7e12]);
  answers["POST /sandboxes/sbx_1/exec"] = exec({ exitCode: 44 });
  await assert.rejects(sbx.files.getInfo("/w/no"), e2b.FileNotFoundError);
  answers["POST /sandboxes/sbx_1/exec"] = exec({ exitCode: 45 });
  assert.equal(await sbx.files.makeDir("/w"), false);
  answers["POST /sandboxes/sbx_1/exec"] = exec({ exitCode: 1, stderr: "mv: cannot stat 'x': No such file or directory" });
  await assert.rejects(sbx.files.rename("x", "y"), e2b.FileNotFoundError);
});

test("files for root are moved with sudo, and nothing is left behind", async () => {
  const sbx = await Sandbox.create();
  const EXEC = "POST /sandboxes/sbx_1/exec";
  answers[EXEC] = exec();
  answers["GET /sandboxes/sbx_1/files"] = new TextEncoder().encode("secret");
  answers["PUT /sandboxes/sbx_1/files"] = { path: "x", bytes: 6 };
  const root = { user: "root" };
  /** What a call asked for, with the name of the file in between as TMP. */
  const asked = async (call) => {
    calls = [];
    const result = await call().catch((e) => e);
    const tmp = /\/home\/sandbox\/\.qr\/[0-9a-f-]{36}/g;
    return [result, calls.map((c) => `${c.at.split(" ")[0]} ${c.at === EXEC ? c.body.cmd : decodeURIComponent(c.search)}`.replace(tmp, "TMP"))];
  };
  const sudo = (cmd) => `POST ${ROOT} bash -c 'cd -- '\\''/root'\\'' || exit; ${cmd.replaceAll("'", "'\\''")}'`;

  assert.deepEqual(await asked(() => sbx.files.read("/etc/shadow", root)), ["secret", ["PUT ?path=TMP", sudo("cat -- '/etc/shadow' > TMP"), "GET ?path=TMP", "DELETE ?path=TMP"]]);
  const [written, steps] = await asked(() => sbx.files.write("app/x y", "secret", root));
  assert.deepEqual([written.path, written.name, written.size], ["/root/app/x y", "x y", 6]);
  assert.deepEqual(steps, ["PUT ?path=TMP", sudo("mkdir -p -- '/root/app' && cat TMP > '/root/app/x y'"), "DELETE ?path=TMP"]);
  assert.deepEqual((await asked(() => sbx.files.remove("/etc/app", root)))[1], [sudo("rm -rf -- '/etc/app'")]);

  answers[EXEC] = exec({ exitCode: 1, stderr: "cat: /etc/no: No such file or directory" });
  const [error, after] = await asked(() => sbx.files.read("/etc/no", root));
  assert.ok(error instanceof e2b.FileNotFoundError);
  assert.equal(after.at(-1), "DELETE ?path=TMP");
});

test("a folder's changes arrive as events, also when a line is cut in two", async () => {
  const sbx = await Sandbox.create();
  streams([{ stdout: 'ready\n["create", "a' }, { stdout: '.txt"]\n["write", "a.txt"]\n' }]);
  const seen = [];
  await new Promise((onExit) => sbx.files.watchDir("/w", (e) => seen.push(`${e.type} ${e.name}`), { onExit, timeoutMs: 0 }));
  assert.deepEqual(seen, ["create a.txt", "write a.txt"]);
  streams([], { exitCode: 1 });
  answers["GET /executions/ex_1/output"] = { stdout: "", stderr: "/no: No such file or directory", out: 0, err: 0, missed: 0, done: true, exitCode: 1 };
  await assert.rejects(sbx.files.watchDir("/no", () => {}), e2b.FileNotFoundError);
});

test("runCode: the main result, scripts and time limits", async () => {
  const sbx = await Sandbox.create();
  const cell = (o) => exec({ stdout: JSON.stringify({ stdout: "a\nb\n", stderr: "", results: [], error: null, ...o }) });
  answers["POST /sandboxes/sbx_1/exec"] = cell({ results: [{ text: "<b>", html: "<b>x</b>" }, { text: "3", main: true }] });
  const seen = [];
  const x = await sbx.runCode("1+2", { onStdout: (m) => seen.push(m.line), onResult: (r) => seen.push(r.isMainResult) });
  assert.deepEqual([x.text, x.logs.stdout, seen], ["3", ["a\n", "b\n"], ["a\n", "b\n", false, true]]);
  assert.deepEqual(x.results[0].formats(), ["text", "html"]);
  assert.equal(JSON.stringify(x), '{"results":[{"text":"<b>","html":"<b>x</b>"},{"text":"3"}],"logs":{"stdout":["a\\n","b\\n"],"stderr":[]}}');

  answers["POST /sandboxes/sbx_1/exec"] = exec({ stdout: "1\n" });
  assert.deepEqual((await sbx.runCode("console.log(1)", { language: "js" })).logs.stdout, ["1\n"]);
  assert.deepEqual([bodyOf("POST /sandboxes/sbx_1/exec").cmd, bodyOf("POST /sandboxes/sbx_1/exec").stdin], ["node -", "console.log(1)"]);
  answers["POST /sandboxes/sbx_1/exec"] = exec({ exitCode: 1, stderr: "at x\nError: boom\n" });
  assert.equal((await sbx.runCode("x", { language: "ts" })).error.value, "Error: boom");
  // "failed" with no exit code: the sandbox stopped answering.
  answers["POST /sandboxes/sbx_1/exec"] = exec({ status: "failed", exitCode: null, stderr: "The sandbox didn't respond" });
  assert.equal((await sbx.runCode("npm test", { language: "bash" })).error.value, "The sandbox didn't respond");
  await assert.rejects(sbx.files.rename("a", "b"), /didn't respond/);
  await assert.rejects(sbx.files.exists("a"), /didn't respond/);
  await assert.rejects(sbx.runCode("x", { language: "r" }), e2b.InvalidArgumentError);

  answers["POST /sandboxes/sbx_1/exec"] = exec({ exitCode: 137, timedOut: true });
  await assert.rejects(sbx.runCode("while True: pass", { timeoutMs: 5000 }), (e) => e instanceof e2b.TimeoutError && /limit of 5 s/.test(e.message));
});

test("code stopped at its time limit says so", async () => {
  const sbx = Object.create(Native.prototype);
  sbx.exec = async () => ({ status: "completed", exitCode: 137, stdout: "", stderr: "", timedOut: true });
  const { error } = await sbx.runCode("while True: pass");
  assert.equal(error.name, "TimeoutError");
  assert.match(error.value, /^The cell ran past its 300 s limit/);
});

test("a running sandbox's network is changed as asked", async () => {
  const sbx = await Sandbox.create();
  const rules = async (network) => (await sbx.updateNetwork(network), calls.at(-1).body);
  assert.deepEqual(await rules({ denyOut: [e2b.ALL_TRAFFIC] }), { mode: "deny", allow: [], deny: [] });
  assert.match(calls.at(-1).at, /\/egress$/);
  assert.deepEqual(await rules({ denyOut: [e2b.ALL_TRAFFIC], allowOut: ["pypi.org"] }), { mode: "allowlist", allow: ["pypi.org"], deny: [] });
  assert.deepEqual(await rules({ denyOut: ["evil.example"] }), { mode: "open", allow: [], deny: ["evil.example"] });
  assert.deepEqual(await rules({}), { mode: "open", allow: [], deny: [] });
});

test("a desktop that does not start is ended", async () => {
  answers["POST /sandboxes/sbx_1/exec"] = exec({ exitCode: 1, stderr: "no screen" });
  await assert.rejects(Desktop.create(), /no screen/);
  assert.ok(calls.some((c) => c.at === "DELETE /sandboxes/sbx_1"));
});

test("the desktop starts its screen, presses keys and streams", async () => {
  answers["POST /sandboxes/sbx_1/exec"] = exec();
  answers["GET /sandboxes/sbx_1/ports"] = { ports: [] };
  answers["PUT /sandboxes/sbx_1/ports"] = { ports: [{ port: 6080, url: "https://x" }] };
  const sent = () => bodyOf("POST /sandboxes/sbx_1/exec").cmd;
  const d = await Desktop.create({ resolution: [1280, 720], timeoutMs: 60_000 });
  assert.equal(bodyOf("POST /sandboxes").template, "desktop");
  assert.match(sent(), /^size=1280x720\n/);
  for (const [key, want] of [["enter", "Return"], [["ctrl", "c"], "Control_L+c"], ["Ctrl-Shift-T", "Control_L+Shift_L+t"], ["ctrl++", "Control_L+plus"], ["-", "minus"], ["F5", "F5"]]) {
    await d.press(key);
    assert.equal(sent(), `xdotool key -- '${want}'`);
  }
  await d.leftClick(10.6, 20);
  assert.equal(sent(), "xdotool mousemove 10 20 click --delay 0 1");
  await assert.rejects(d.leftClick(1), e2b.InvalidArgumentError);
  await assert.rejects(d.moveMouse("1; rm -rf /", 2), e2b.InvalidArgumentError);
  await d.stream.start({ requireAuth: true });
  const key = d.stream.getAuthKey();
  assert.ok(!sent().includes(key));
  assert.equal(bodyOf("POST /sandboxes/sbx_1/exec").env.QR_VNC_PASSWORD, key);
  assert.match(sent(), /-rfbauth "\$s\/passwd"/);
  assert.doesNotMatch(sent(), /-nopw/);
  assert.equal(d.stream.getUrl({ authKey: key, viewOnly: true }), `https://6080-sbx-1.quietrobot.dev/vnc.html?autoconnect=true&view_only=true&resize=scale&password=${key}`);
  await assert.rejects(d.stream.start(), /already running/);
});

test("a password never starts beside another program's stream", async () => {
  answers["POST /sandboxes/sbx_1/exec"] = exec();
  answers["GET /sandboxes/sbx_1/ports"] = { ports: [] };
  answers["PUT /sandboxes/sbx_1/ports"] = { ports: [{ port: 6080, url: "https://x" }] };
  const d = await Desktop.create();
  await d.stream.start({ requireAuth: true });
  const other = createServer((socket) => socket.destroy()).listen(0, "127.0.0.1");
  await once(other, "listening");
  const port = other.address().port;
  const home = mkdtempSync(join(tmpdir(), "qr-vnc-"));
  const script = calls.findLast((c) => c.at === "POST /sandboxes/sbx_1/exec").body.cmd.replaceAll("5900", port).replace("seq 50", "seq 3");
  try {
    const { code, stderr } = await new Promise((done) =>
      execFile("bash", ["-c", script], { env: { ...process.env, HOME: home, QR_VNC_PASSWORD: "x" } }, (e, _, stderr) => done({ code: e?.code ?? 0, stderr })),
    );
    assert.equal(code, 1);
    assert.match(stderr, new RegExp(`another program uses port ${port}`));
  } finally {
    other.close();
  }
});

test("getHost leaves a port that is shared as it is", async () => {
  answers["GET /sandboxes/sbx_1/ports"] = { ports: [{ port: 3000, access: "private" }] };
  answers["PUT /sandboxes/sbx_1/ports"] = { ports: [{ port: 4000, access: "public" }] };
  const sbx = await Sandbox.connect("sbx_1");
  const before = calls.length;
  const puts = () => calls.slice(before).filter((c) => c.at === "PUT /sandboxes/sbx_1/ports");
  assert.match(sbx.getHost(3000), /^3000-sbx-1\./);
  await sbx.share(3000);
  assert.equal(puts().length, 0);
  sbx.getHost(4000);
  await sbx.share(4000);
  assert.equal(puts().length, 1);
});

test("getHost shares a port again when its share has ended", async () => {
  answers["GET /sandboxes/sbx_1/ports"] = { ports: [{ port: 3000, access: "private", expired: true }] };
  answers["PUT /sandboxes/sbx_1/ports"] = { ports: [{ port: 3000, access: "public" }] };
  const sbx = await Sandbox.connect("sbx_1");
  sbx.getHost(3000);
  await sbx.share(3000);
  assert.equal(bodyOf("PUT /sandboxes/sbx_1/ports")?.ports.find((p) => p.port === 3000).access, "public");
});

test("a desktop's stream on a private port leaves it private", async () => {
  answers["POST /sandboxes/sbx_1/exec"] = exec();
  answers["GET /sandboxes/sbx_1/ports"] = { ports: [{ port: 6080, access: "private" }] };
  const d = await Desktop.create();
  await d.stream.start();
  assert.equal(bodyOf("PUT /sandboxes/sbx_1/ports"), undefined);
});

test("a port made private while getHost() is still sharing it ends private", async () => {
  let access;
  answers["GET /sandboxes/sbx_1/ports"] = async () => (await new Promise((r) => setTimeout(r, 20)), { ports: [] });
  answers["PUT /sandboxes/sbx_1/ports"] = async (body) => {
    await new Promise((r) => setTimeout(r, 20));
    ({ access } = body.ports.at(-1));
    return { ports: body.ports };
  };
  const sbx = await Sandbox.connect("sbx_1");
  sbx.getHost(3000);
  await sbx.exposePort(3000, "private");
  assert.equal(access, "private");
  await new Promise((r) => setTimeout(r, 100));
  assert.equal(access, "private");
  // A share that fails is tried again the next time.
  answers["PUT /sandboxes/sbx_1/ports"] = [500, "error", "no"];
  await assert.rejects(sbx.exposePort(4000, "private"));
  answers["PUT /sandboxes/sbx_1/ports"] = { ports: [{ port: 4000, access: "public" }] };
  await sbx.share(4000);
});

test("require() finds every entry", () => {
  const require = createRequire(import.meta.url);
  for (const name of ["", "/e2b", "/e2b-desktop"]) {
    const m = require(`@quietrobot/sandboxes${name}`);
    assert.equal(typeof m.Sandbox, "function");
  }
});

test("@e2b/code-interpreter's stand-in starts our code-interpreter template", async () => {
  const ci = await import("../dist/e2b-code-interpreter.js");
  await ci.Sandbox.create();
  assert.equal(bodyOf("POST /sandboxes").template, "code-interpreter");
  await ci.default.create("mine");
  assert.equal(bodyOf("POST /sandboxes").template, "mine");
});
