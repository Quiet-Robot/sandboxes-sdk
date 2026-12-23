// The E2B layer's git, code contexts and fork. Commands run in a real shell with a home folder of their own.
// Build first: npm run build -w typescript, then node --test typescript/test
import { afterEach, beforeEach, test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import * as e2b from "../dist/e2b.js";
import { Sandbox as CodeInterpreter } from "../dist/e2b-code-interpreter.js";

const { Sandbox } = e2b;
const real = globalThis.fetch;
const env = { ...process.env };
const info = (id) => ({ id, status: "running", template: "base", metadata: {}, cpus: 2, memoryMb: 2048, createdAt: "2026-12-23T10:00:00Z", deadlineAt: "2026-12-23T10:05:00Z" });

let home, ran, bodies, clone, last, refuse;

beforeEach(() => {
  home = mkdtempSync(join(tmpdir(), "qr-e2b-"));
  process.env.QR_API_KEY = "qr_live_test";
  [ran, bodies, clone, refuse] = [[], {}, {}, undefined];
  globalThis.fetch = async (url, init) => {
    const path = new URL(url).pathname.replace("/api/v1", "");
    const body = init.body ? JSON.parse(init.body) : undefined;
    bodies[path] = body;
    if (path.endsWith("/clone")) return Response.json(clone);
    if (path.endsWith("/exec")) {
      ran.push(body);
      const p = refuse && body.env?.QR_GIT_USER ? { status: 128, stdout: "", stderr: refuse } : shell(body.cmd, body);
      body.stdout = p.stdout;
      last = { id: `ex_${ran.length}`, status: p.status ? "failed" : "completed", exitCode: p.status, stdout: p.stdout, stderr: p.stderr };
      return Response.json(body.background ? { ...last, status: "running" } : last);
    }
    if (path.endsWith("/output")) return Response.json({ stdout: last.stdout, stderr: last.stderr, out: 1, err: 1, missed: 0, done: true, exitCode: last.exitCode });
    if (path.startsWith("/executions/")) return Response.json(last);
    return Response.json(info(path.split("/")[2] ?? "sbx_1"));
  };
});

afterEach(() => {
  for (const f of existsSync(join(home, ".qr")) ? readdirSync(join(home, ".qr")) : []) {
    const name = /^ctx-(.*)\.pid$/.exec(f)?.[1];
    if (name || /^kernel\d+\.pid$/.test(f)) shell(`python3 ~/.qr/kernel*.py ${name ? `remove ${name}` : "restart"}`);
  }
  globalThis.fetch = real;
  process.env = { ...env };
});

const shell = (cmd, body = {}) => spawnSync("bash", ["-c", cmd], { cwd: home, env: { PATH: env.PATH, HOME: home, GIT_CONFIG_NOSYSTEM: "1", ...body.env }, input: body.stdin ?? "", encoding: "utf8" });
const git = (dir, ...args) => execFileSync("git", args, { cwd: join(home, dir), env: { PATH: env.PATH, HOME: home }, encoding: "utf8" }).trim();
const write = (name, text) => writeFileSync(join(home, "repo", name), text);

async function repo() {
  const sbx = await Sandbox.create();
  await sbx.git.init("repo", { initialBranch: "main" });
  await sbx.git.configureUser("Ada L", "ada@example.com");
  return sbx.git;
}

test("a repository from nothing to a push and a pull", async () => {
  const g = await repo();
  write("a.txt", "one");
  write('odd "é name".txt', "two");
  const s = await g.status("repo");
  assert.deepEqual([s.currentBranch, s.fileStatus.map((f) => f.name), s.untrackedCount, s.hasStaged, s.isClean], ["main", ["a.txt", 'odd "é name".txt'], 2, false, false]);
  await g.add("repo", { files: ["a.txt"] });
  assert.equal((await g.status("repo")).stagedCount, 1);
  await g.add("repo");
  await g.commit("repo", `It's "one"; $HOME`, { authorName: "Bo", authorEmail: "bo@example.com" });
  assert.equal(git("repo", "log", "-1", "--format=%an <%ae>|%s"), `Bo <bo@example.com>|It's "one"; $HOME`);
  git("repo", "mv", "a.txt", "b c.txt");
  const [f] = (await g.status("repo")).fileStatus;
  assert.deepEqual([f.status, f.name, f.renamedFrom], ["renamed", "b c.txt", "a.txt"]);
  await g.reset("repo", { mode: "hard" });
  write("a.txt", "changed");
  await g.add("repo");
  await g.restore("repo", { paths: ["a.txt"], staged: true });
  assert.equal((await g.status("repo")).unstagedCount, 1);
  await g.restore("repo", { paths: ["a.txt"] });
  assert.equal((await g.status("repo")).isClean, true);

  await g.init("served.git", { bare: true, initialBranch: "main" });
  await g.remoteAdd("repo", "origin", "../served.git", { fetch: true });
  await assert.rejects(g.push("repo"), e2b.GitUpstreamError);
  await assert.rejects(g.pull("repo"), e2b.GitUpstreamError);
  await g.push("repo", { remote: "origin" });
  assert.equal((await g.status("repo")).upstream, "origin/main");
  await g.clone(join(home, "served.git"), { path: "copy", branch: "main" });
  await g.commit("repo", "two", { allowEmpty: true });
  assert.equal((await g.status("repo")).ahead, 1);
  await g.push("repo");
  await g.pull("copy");
  assert.equal(git("copy", "log", "-1", "--format=%s"), "two");
  assert.deepEqual([await g.remoteGet("repo", "origin"), await g.remoteGet("repo", "other")], ["../served.git", undefined]);
});

test("branches and settings", async () => {
  const g = await repo();
  await g.commit("repo", "one", { allowEmpty: true });
  await g.createBranch("repo", "feature");
  assert.deepEqual(await g.branches("repo"), { branches: ["feature", "main"], currentBranch: "feature" });
  await g.checkoutBranch("repo", "main");
  await g.deleteBranch("repo", "feature", { force: true });
  await assert.rejects(g.deleteBranch("repo", "feature"), e2b.CommandExitError);
  await g.setConfig("user.name", "Local", { scope: "local", path: "repo" });
  assert.deepEqual([await g.getConfig("user.name"), await g.getConfig("user.name", { scope: "local", path: "repo" }), await g.getConfig("no.such")], ["Ada L", "Local", undefined]);
  git("repo", "checkout", "-q", "--detach");
  const s = await g.status("repo");
  assert.deepEqual([s.detached, s.currentBranch], [true, undefined]);
  assert.deepEqual(await g.branches("repo"), { branches: ["main"], currentBranch: undefined });
  for (const bad of [g.setConfig("a.b", "c", { scope: "local" }), g.reset("repo", { mode: "x" }), g.restore("repo", { paths: [] })]) await assert.rejects(bad, e2b.InvalidArgumentError);
});

test("a file both sides added is a conflict", async () => {
  const g = await repo();
  await g.commit("repo", "one", { allowEmpty: true });
  for (const branch of ["theirs", "ours"]) {
    await g.checkoutBranch("repo", "main");
    await g.createBranch("repo", branch);
    writeFileSync(join(home, "repo", "config.json"), branch);
    await g.add("repo");
    await g.commit("repo", branch);
  }
  shell("git -C repo merge theirs");
  const s = await g.status("repo");
  assert.deepEqual(s.fileStatus.map((f) => [f.indexStatus + f.workingTreeStatus, f.status, f.staged]), [["AA", "conflict", false]]);
  assert.deepEqual([s.hasConflicts, s.conflictCount, s.hasStaged], [true, 1, false]);
});

test("a remote's address comes without a saved user name and password", async () => {
  const g = await repo();
  await g.remoteAdd("repo", "origin", "https://ada:old@git.example/a/b.git");
  assert.equal(git("repo", "remote", "get-url", "origin"), "https://ada:old@git.example/a/b.git");
  assert.equal(await g.remoteGet("repo", "origin"), "https://git.example/a/b.git");
  await g.remoteAdd("repo", "ssh", "ssh://git@git.example/a@b.git");
  assert.equal(await g.remoteGet("repo", "ssh"), "ssh://git@git.example/a@b.git");
  assert.equal(await g.remoteGet("repo", "none"), undefined);
});

test("a name with another kind of space in it is a change", async () => {
  const g = await repo();
  const names = ["\u3000", "\u00a0", "\u2028"].map((space) => `a${space}b.txt`);
  for (const name of names) write(name, "one");
  const s = await g.status("repo");
  assert.deepEqual([s.fileStatus.map((f) => f.name).sort(), s.isClean], [names.sort(), false]);
});

test("a folder that can't be written is not a login", async () => {
  const g = await repo();
  const who = { username: "ada", password: "x" };
  refuse = "fatal: could not create work tree dir '/opt/app': Permission denied";
  await assert.rejects(g.clone("https://git.example/a/b.git", who), (e) => e instanceof e2b.CommandExitError && /work tree/.test(e.stderr) && !(e instanceof e2b.GitAuthError));
  refuse = "git@git.example: Permission denied (publickey).";
  await assert.rejects(g.clone("https://git.example/a/b.git", who), e2b.GitAuthError);
  refuse = undefined;
});

test("a password is in the environment, for its own host, and never in the command", async () => {
  const g = await repo();
  const who = { username: "octo@example", password: "s3cret/+ token" };
  refuse = "fatal: Authentication failed for 'https://git.example/a/b.git/'";
  await assert.rejects(g.clone("https://git.example/a/b.git", { ...who, depth: 1, branch: "dev" }), (e) => e instanceof e2b.GitAuthError && e instanceof e2b.AuthenticationError && /refused/.test(e.message));
  const { cmd, env: sent } = ran.at(-1);
  assert.match(cmd, /-c credential\.https:\/\/git\.example\.helper= -c 'credential\.https:\/\/git\.example\.helper=!f\(\)/);
  assert.match(cmd, / clone --branch dev --single-branch --depth 1 -- https:\/\/git\.example\/a\/b\.git$/);
  assert.deepEqual(sent, { GIT_TERMINAL_PROMPT: "0", QR_GIT_USER: who.username, QR_GIT_PASSWORD: who.password });
  // What git gets when it asks, and what another host gets.
  const ask = (host) => shell(`printf 'protocol=https\\nhost=${host}\\n\\n' | ${cmd.slice(0, cmd.indexOf(" clone "))} credential fill`, { env: sent });
  assert.match(ask("git.example").stdout, /username=octo@example\npassword=s3cret\/\+ token\n/);
  assert.notEqual(ask("other.example").status, 0);

  await assert.rejects(g.clone("https://octo%40example:s3cret%2F%2B%20token@git.example/a/b.git", { dangerouslyStoreCredentials: true }), e2b.GitAuthError);
  assert.deepEqual([ran.at(-1).env.QR_GIT_PASSWORD, ran.at(-1).env.QR_GIT_URL], [who.password, "https://octo%40example:s3cret%2F%2B%20token@git.example/a/b.git"]);
  assert.match(ran.at(-1).cmd, /&& git -C b remote set-url origin "\$QR_GIT_URL"$/);

  await g.remoteAdd("repo", "origin", "https://octo:old@git.example/a/b.git");
  await assert.rejects(g.push("repo", who), e2b.GitAuthError);
  assert.match(ran.at(-1).cmd, /^QR_GIT_SAVED="\$\(git -C repo remote get-url --push origin\)" && git -C repo .*'url\.https:\/\/git\.example\/a\/b\.git\.insteadOf='"\$QR_GIT_SAVED" push --set-upstream origin HEAD$/);
  // The one saved in the address isn't in what the commands print, which is kept too.
  assert.ok(ran.every((x) => !/:old@/.test(x.stdout)));
  refuse = undefined;
  await g.dangerouslyAuthenticate({ ...who, host: "git.example" });
  assert.match(readFileSync(join(home, ".git-credentials"), "utf8"), /^https:\/\/octo%40example:s3cret%2f%2b%20token@git\.example$/m);
  assert.ok(ran.every((x) => !/s3cret|:old@|octo@/.test(x.cmd)));

  const bad = [g.push("repo", { password: "x" }), g.push("repo", { ...who, remote: "third" }), g.clone("git@git.example:a/b.git", who), g.clone("https://git.example/a", { username: "a\nhost=evil", password: "b" })];
  for (const b of bad) await assert.rejects(b, e2b.InvalidArgumentError);
});

test("contexts keep their own variables", async () => {
  mkdirSync(join(home, "data"));
  const sbx = await CodeInterpreter.create();
  const [a, b] = [await sbx.createCodeContext({ cwd: join(home, "data") }), await sbx.createCodeContext()];
  assert.deepEqual([a.cwd, a.language, a.id !== b.id], [join(home, "data"), "python", true]);
  await sbx.runCode("x = 1", { context: a });
  assert.equal((await sbx.runCode("import os; os.getcwd()", { context: a })).text, `'${join(home, "data")}'`);
  await sbx.runCode("x = 2", { context: b.id });
  assert.deepEqual([(await sbx.runCode("x", { context: a })).text, (await sbx.runCode("x", { context: b })).text], ["1", "2"]);
  assert.deepEqual((await sbx.listCodeContexts()).map((c) => c.id), [a.id, b.id]);
  await sbx.restartCodeContext(a);
  assert.equal((await sbx.runCode("x", { context: a })).error.name, "NameError");
  await sbx.removeCodeContext(a);
  await assert.rejects(sbx.runCode("1", { context: a }), e2b.NotFoundError);
  await assert.rejects(sbx.removeCodeContext(a), (e) => e instanceof e2b.NotFoundError && !(e instanceof e2b.SandboxNotFoundError));
  await assert.rejects(sbx.createCodeContext({ language: "r" }), /Only Python has contexts/);
  await assert.rejects(sbx.runCode("1", { context: b, language: "python" }), e2b.InvalidArgumentError);
});

test("a context's name and folder reach the shell as they are, or not at all", async () => {
  const sbx = await CodeInterpreter.create();
  const folder = join(home, "it's $HOME; here");
  mkdirSync(folder);
  const c = await sbx.createCodeContext({ cwd: folder });
  assert.equal((await sbx.runCode("import os; print(os.getcwd())", { context: c })).logs.stdout.join("").trim(), folder);
  const before = ran.length;
  await assert.rejects(sbx.raw.runCode("1", { context: "a; id" }));
  await assert.rejects(sbx.raw.createCodeContext({ name: "a'b" }));
  assert.equal(ran.length, before, "nothing was run");
});

test("fork answers with a sandbox or an error for each copy", async () => {
  clone = { sandboxes: [info("sbx_2")], errors: [{ code: "busy", message: "No room" }] };
  const sbx = await CodeInterpreter.create();
  const [copy, failed] = await sbx.fork({ count: 2, timeoutMs: 600_000 });
  assert.deepEqual(bodies["/sandboxes/sbx_1/clone"], { count: 2, timeoutSec: 600 });
  assert.ok(copy instanceof CodeInterpreter && copy.sandboxId === "sbx_2");
  assert.ok(failed instanceof e2b.ServiceBusyError);
  await Sandbox.fork("sbx_9");
  assert.deepEqual(bodies["/sandboxes/sbx_9/clone"], { count: 1 });
  await assert.rejects(Sandbox.fork("sbx_9", { count: 20 }), /1 to 10/);
});

test("a name that git would read as an option is refused", async () => {
  const { git } = await Sandbox.create();
  const before = ran.length;
  for (const call of [
    () => git.push("repo", { branch: "--mirror" }),
    () => git.push("repo", { remote: "--all" }),
    () => git.pull("repo", { branch: "--upload-pack=touch x" }),
    () => git.pull("repo", { remote: "--all" }),
    () => git.createBranch("repo", "--detach"),
    () => git.checkoutBranch("repo", "--force"),
    () => git.deleteBranch("repo", "--all"),
    () => git.reset("repo", { target: "--hard" }),
    () => git.remoteAdd("repo", "--mirror=push", "https://example.com/a.git"),
    () => git.remoteAdd("repo", "origin", "--fetch"),
    () => git.remoteGet("repo", "--all"),
    () => git.init("--bare"),
    () => git.setConfig("--unset", "user.name"),
    () => git.getConfig("--list"),
  ])
    await assert.rejects(call, (e) => e instanceof e2b.InvalidArgumentError && /can't start with a dash/.test(e.message));
  assert.equal(ran.length, before);
});

test("push and pull take one branch", async () => {
  const { git } = await Sandbox.create();
  const before = ran.length;
  for (const branch of [":main", "main:other", "+main"])
    for (const call of [git.push("repo", { branch }), git.pull("repo", { branch })]) await assert.rejects(call, (e) => e instanceof e2b.InvalidArgumentError && /one branch's name/.test(e.message));
  assert.equal(ran.length, before);
});

test("a push the default rules hold is held whatever the folder is called and however the remote is saved", async () => {
  const { DEFAULT_RULES } = await import("../../../web/lib/default-rules.ts").catch(() => ({}));
  if (!DEFAULT_RULES) return; // the public repository has no web/
  const rule = new RegExp(DEFAULT_RULES.find((r) => /remote/.test(r.description) && /push/.test(r.pattern)).pattern, "i");
  const g = await repo();
  refuse = "fatal: Authentication failed";
  for (const folder of ["repo", "Ada's app", "it's Ada's"]) {
    await g.init(folder);
    await g.remoteAdd(folder, "origin", "https://octo:old@git.example/a/b.git");
    await assert.rejects(g.push(folder, { username: "ada", password: "x" }), e2b.GitAuthError);
    assert.match(ran.at(-1).cmd, rule, folder);
  }
  refuse = undefined;
});

test("a login goes to the first of several push addresses", async () => {
  const g = await repo();
  await g.remoteAdd("repo", "origin", "https://git.example/a/b.git");
  for (const url of ["https://octo:old@git.example/a/b.git", "https://other.example/c.git"]) git("repo", "config", "--add", "remote.origin.pushurl", url);
  refuse = "fatal: Authentication failed";
  await assert.rejects(g.push("repo", { username: "ada", password: "x" }), e2b.GitAuthError);
  assert.match(ran.at(-1).cmd, /credential\.https:\/\/git\.example\.helper/);
  assert.match(ran.at(-1).cmd, /url\.https:\/\/git\.example\/a\/b\.git\.insteadOf=/);
});
