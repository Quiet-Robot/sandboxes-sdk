// E2B's template builder: the Dockerfile a chain of calls becomes, the files that go along, and the build it asks for.
// Build first: npm run build -w typescript, then node --test typescript/test
import { afterEach, beforeEach, test } from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { gunzipSync } from "node:zlib";
import * as e2b from "../dist/e2b.js";
import { Sandboxes } from "../dist/index.js";
import { Ignore, pack } from "../dist/pack.js";

// How the layer runs something as root, the template's PATH kept.
const ROOT = 'sudo -E PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"';

const { Sandbox, Template } = e2b;
const real = globalThis.fetch;
const env = { ...process.env };
let folder, calls, taken, failure;

beforeEach(() => {
  folder = mkdtempSync(join(tmpdir(), "qr-template-"));
  for (const path of ["app/main.py", "app/sub/x.txt", "node_modules/left/index.js", ".git/HEAD", "a.txt", "b.txt", "keep/secret.env"]) {
    mkdirSync(dirname(join(folder, path)), { recursive: true });
    writeFileSync(join(folder, path), path);
  }
  process.env.QR_API_KEY = "qr_test";
  calls = [];
  taken = false;
  failure = null;
  globalThis.fetch = async (url, init) => {
    const path = new URL(url).pathname.replace("/api/v1", "");
    const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
    calls.push({ at: `${init.method} ${path}`, body, type: init.headers["Content-Type"] });
    const refuse = (status, code) => Response.json({ error: { code, message: code } }, { status });
    const build = { id: "tbl_1", templateId: "tpl_1", status: failure ? "failed" : "ready", error: failure, log: "one\ntwo\n" };
    if (path === "/template-files") return Response.json({ id: "tfl_1" }, { status: 201 });
    if (path === "/templates") return taken ? refuse(409, "conflict") : Response.json({ id: "tpl_1", latestBuild: build });
    if (path.endsWith("/builds")) return Response.json({ build, warnings: [] });
    if (path.startsWith("/template-builds/")) return Response.json(build);
    if (path === "/templates/gone") return refuse(404, "not_found");
    if (path === "/sandboxes") return Response.json({ id: "sbx_1", status: "running", template: body.template });
    return Response.json({ id: "tpl_1", name: "x", status: build.status, error: failure, builds: [build] });
  };
});

afterEach(() => {
  globalThis.fetch = real;
  process.env = { ...env };
  rmSync(folder, { recursive: true });
});

const bodyOf = (at) => calls.findLast((c) => c.at === at)?.body;

/** A tar's entries: name, type, body and link, long names put back. */
function entries(packed) {
  const tar = gunzipSync(packed);
  const out = [];
  const long = {};
  for (let at = 0; tar[at]; ) {
    const field = (from, length) => tar.toString("utf8", at + from, at + from + length).replace(/\0.*$/s, "");
    const [size, type] = [parseInt(field(124, 12), 8), field(156, 1)];
    const body = tar.toString("utf8", at + 512, at + 512 + size);
    if (type === "L" || type === "K") long[type] = body.slice(0, -1);
    else {
      out.push({ name: long.L ?? field(0, 100), link: long.K ?? field(157, 100), type, body });
      delete long.L;
      delete long.K;
    }
    at += 512 + Math.ceil(size / 512) * 512;
  }
  return out;
}
const names = (packed) => entries(packed).map((e) => e.name);

// -- the files -----------------------------------------------------------------

test("a folder goes without .git and node_modules", async () => {
  assert.deepEqual(names(await pack(folder)), ["a.txt", "app/", "app/main.py", "app/sub/", "app/sub/x.txt", "b.txt", "keep/", "keep/secret.env"]);
});

test(".dockerignore decides what is left out", async () => {
  writeFileSync(join(folder, ".dockerignore"), "# secrets\n**/*.env\nnode_modules\n.git\napp\n!app/main.py\n");
  assert.deepEqual(names(await pack(folder)), [".dockerignore", "a.txt", "app/main.py", "b.txt", "keep/"]);
  const ignore = new Ignore(["*.log", "**/tmp", "build/*", "!build/keep", "/docs/"]);
  assert.deepEqual(["x.log", "a/x.log", "a/b/tmp/f", "build/x/y", "build/keep/z", "docs/a", "a/docs"].filter((p) => ignore.has(p)), ["x.log", "a/b/tmp/f", "build/x/y", "docs/a"]);
});

test("ignore lines count however they are written", async () => {
  writeFileSync(join(folder, ".dockerignore"), "\ufeffa.txt\r\nkeep//secret.env\r\napp/./sub\r\nnope/../b.txt\r\n");
  assert.deepEqual(names(await pack(folder)).filter((n) => /^(a|b)\.txt|secret|sub/.test(n)), []);
});

test("a folder copied by name goes even when it is left out of the whole", async () => {
  const t = () => Template({ fileContextPath: folder }).copy(".", "/app").copy("node_modules", "/app/node_modules");
  const packed = names(await t().files());
  assert.ok(packed.includes("node_modules/left/index.js") && !packed.includes(".git/HEAD"));
  writeFileSync(join(folder, ".dockerignore"), "node_modules\n");
  await assert.rejects(t().files(), /left out/);
});

test("a link round in a circle is named", async () => {
  symlinkSync(".", join(folder, "one"));
  symlinkSync(".", join(folder, "two"));
  assert.ok(names(await pack(folder)).includes("one"));
  await assert.rejects(Template({ fileContextPath: folder }).copy(".", "/app", { resolveSymlinks: true }).files(), /one is a link to a folder it is in/);
});

test("only what is copied is packed", async () => {
  assert.deepEqual(names(await pack(folder, { only: ["*.txt", "app/sub"] })), ["a.txt", "b.txt", "app/sub/", "app/sub/x.txt"]);
  await assert.rejects(pack(folder, { only: ["gone"] }), /No file matches/);
  await assert.rejects(pack(folder, { only: ["a.txt"], ignore: ["*.txt"] }), /left out/);
});

test("links and long names survive the tar", async () => {
  const long = `${"d".repeat(90)}/${"f".repeat(90)}é`;
  mkdirSync(join(folder, dirname(long)));
  writeFileSync(join(folder, long), "deep");
  symlinkSync(long, join(folder, "link"));
  assert.deepEqual(entries(await pack(folder, { only: ["link", long] })), [
    { name: "link", link: long, type: "2", body: "" },
    { name: long, link: "", type: "0", body: "deep" },
  ]);
  assert.deepEqual(entries(await pack(folder, { only: ["link"], follow: ["link"] })), [{ name: "link", link: "", type: "0", body: "deep" }]);
});

test("links are followed in the whole folder too", async () => {
  mkdirSync(join(folder, "app", "real"));
  writeFileSync(join(folder, "app", "real", "s.txt"), "s");
  symlinkSync("app/real", join(folder, "shared"));
  symlinkSync("a.txt", join(folder, "link"));
  assert.ok(names(await Template({ fileContextPath: folder }).copy(".", "/app", { resolveSymlinks: true }).files()).includes("shared/s.txt"));
  const sent = entries(await Template({ fileContextPath: folder }).copy(".", "/app").copy("shared", "/s", { resolveSymlinks: true }).files());
  assert.deepEqual(["shared/", "link"].map((name) => sent.find((e) => e.name === name)?.type), ["5", "2"]);
});

// -- the Dockerfile --------------------------------------------------------------

const lines = (t) => Template.toDockerfile(t).split("\n");

test("where a template starts", () => {
  assert.equal(lines(Template())[0], "FROM quietrobot/base");
  assert.equal(lines(Template().fromNodeImage("24"))[0], "FROM node:24");
  assert.equal(lines(Template().fromImage("e2bdev/base:latest"))[0], "FROM quietrobot/base");
  assert.equal(lines(Template().fromTemplate("code-interpreter-v1"))[0], "FROM quietrobot/code-interpreter");
  for (const wrong of [(t) => t.fromImage("x", { username: "me", password: "p" }), (t) => t.fromAWSRegistry("x", {}), (t) => t.fromTemplate("mcp-gateway"), (t) => t.addMcpServer("exa")]) {
    assert.throws(() => wrong(Template()), e2b.InvalidArgumentError);
  }
});

test("steps run as the E2B user in its home", () => {
  const text = Template.toDockerfile(Template().fromNodeImage().runCmd(["echo 'a'", "echo b"]).aptInstall("git curl").npmInstall(["pnpm", "typescript@>=5"], { g: true }));
  assert.ok(text.includes("USER 1000:1000\nRUN <<'QR_RUN'\nexport HOME=/home/user\n"));
  assert.ok(text.includes(`-c 'echo '"'"'a'"'"' && echo b'`));
  assert.ok(text.includes("USER 0:0\nRUN <<'QR_RUN'\nexport HOME=/root\n") && text.includes("apt-get install -y git curl'"));
  assert.ok(text.includes(`npm install -g pnpm '"'"'typescript@>=5'"'"''`));
});

test("sudo works while building and leaves no rule behind", () => {
  const text = Template.toDockerfile(Template().fromUbuntuImage().runCmd("sudo apt-get update"));
  assert.ok(text.includes("/etc/sudoers.d/qr-build") && text.endsWith("rm -f /etc/sudoers.d/qr-build\nQR_RUN\n"));
  assert.ok(!Template.toDockerfile(Template().fromUbuntuImage().runCmd("echo pseudosudoku")).includes("sudoers"));
  assert.ok(Template.toDockerfile(Template().fromArchImage().runCmd("sudo true")).includes("pacman -Sy --noconfirm sudo"));
  assert.ok(Template.toDockerfile(Template().runCmd("sudo true")).includes('/usr/bin/sudo "$@"'));
  assert.ok(!Template.toDockerfile(Template()).includes("/usr/local"));
});

test("copies land where E2B puts them", () => {
  const t = Template().setWorkdir("/home/user/app").copy("a.txt", ".").copy("a.txt", "b.txt", { mode: 0o755 }).copy(["a", "b"], "/srv", { user: "root" }).copyItems([{ src: "x/", dest: "/y/", forceUpload: true }]);
  assert.deepEqual(lines(t).filter((l) => l.startsWith("COPY")), [
    'COPY --chown=1000:1000 ["a.txt", "/home/sandbox/app/"]',
    'COPY --chown=1000:1000 --chmod=755 ["a.txt", "/home/sandbox/app/b.txt"]',
    'COPY --chown=0:0 ["a", "/srv/"]',
    'COPY --chown=0:0 ["b", "/srv/"]',
    'COPY --chown=1000:1000 ["x", "/y/"]',
  ]);
  for (const outside of ["/etc/passwd", "../x", "a/../../x"]) assert.throws(() => Template().copy(outside, "/x"), /outside/);
  assert.throws(() => Template().copy("src/**", "/x"), /isn't supported/);
});

test("values of variables are kept as they are", () => {
  const t = Template().setEnvs({ A: 'say "hi" \\ $5 $HOME_X' }).setEnvs({ B: "$PATH:/x ${A}" });
  assert.ok(lines(t).includes('ENV A="say \\"hi\\" \\\\ \\$5 \\$HOME_X"'));
  assert.ok(lines(t).includes('ENV B="$PATH:/x ${A}"'));
  assert.throws(() => Template().setEnvs({ A: "1\nRUN x" }), e2b.InvalidArgumentError);
});

test("the start command and what says it is ready", () => {
  const start = (t) => t.startCommand();
  assert.deepEqual(start(Template().setWorkdir("/home/user/app").setStartCmd("npm run dev", e2b.waitForPort(3000))), { cmd: "npm run dev", port: 3000, timeoutSec: 75, cwd: "/home/user/app" });
  const root = start(Template().setUser("root").setStartCmd("nginx", e2b.waitForURL("http://localhost:80/x")));
  assert.ok(root.cmd === `${ROOT} sh -c nginx` && root.readyCmd.includes("localhost:80/x"));
  assert.equal(start(Template().setReadyCmd(e2b.waitForTimeout(2500))).readyCmd, "sleep 2");
  assert.equal(start(Template()), undefined);
});

test("a Dockerfile brings its files and its start command", async () => {
  writeFileSync(join(folder, "Dockerfile"), '# syntax\nFROM node:24 AS build\nWORKDIR /src\nCMD ["x"]\nFROM e2bdev/base:latest\nWORKDIR /app\nWORKDIR web\nCOPY app \\\n  /app\nRUN <<EOF\nCMD no\nEOF\nENTRYPOINT ["node", "my server.js"]\nCMD ["--port", "80"]\n');
  const t = Template({ fileContextPath: folder }).fromDockerfile("Dockerfile");
  assert.deepEqual(t.startCommand(), { cmd: "node 'my server.js' --port 80", cwd: "/app/web" });
  assert.ok(Template.toDockerfile(t).includes("\nFROM quietrobot/base\n") && !Template.toDockerfile(t).includes("chmod a+w"));
  assert.ok(names(await t.files()).includes("app/main.py"));
  assert.equal(Template().fromDockerfile('FROM ubuntu:24.04\nCMD ["bash"]').startCommand(), undefined);
  assert.equal(await Template({ fileContextPath: folder }).fromDockerfile("FROM node:24\nCOPY --from=x /a /b\n").files(), undefined);
  assert.throws(() => Template({ fileContextPath: folder }).fromDockerfile("nope"), /no Dockerfile/);
});

test("steps after a Dockerfile run in its folder", () => {
  const made = Template.toDockerfile(Template().fromDockerfile("FROM node:24\nWORKDIR /app\n").runCmd("npm install").setWorkdir("web").runCmd("npm test"));
  const after = made.slice(made.indexOf("QR_RUN\nWORKDIR "));
  assert.deepEqual(after.split("\n").filter((l) => l.startsWith("WORKDIR")), ["WORKDIR /app", "WORKDIR /app/web", "WORKDIR /"]);
  assert.ok(after.indexOf("WORKDIR /app\n") < after.indexOf("npm install") && after.indexOf("npm install") < after.indexOf("WORKDIR /app/web"));
  assert.ok(Template.toDockerfile(Template().fromDockerfile("FROM node:24\nRUN true\n")).includes("\nWORKDIR /home/sandbox\n"));
});

test("what a Dockerfile starts, and where", () => {
  for (const [dockerfile, cmd, cwd] of [
    ['ENV APP=/app\nWORKDIR $APP\nCMD ["node", "s.js"]', "node s.js", "/app"],
    ['ARG V=2\nENV A="/srv x" B=/v$V\nWORKDIR ${B}/${NO:-sub}\nCMD run', "run", "/v2/sub"],
    ["ARG A=app\nARG B=/home/$A B=/srv/$A\nWORKDIR $B/${NO:-${A}}\nCMD run", "run", "/srv/app/app"],
    ["ENV A=/x\nARG A=/y\nWORKDIR $A\nCMD run", "run", "/x"],
    ["WORKDIR $GOPATH/src\nUSER $UID\nWORKDIR /app\nUSER node\nCMD run", "run", "/app"],
    ['WORKDIR $GOPATH/src\nCMD x\nFROM alpine\nWORKDIR /srv\nCMD ["./app"]', "./app", "/srv"],
    ['WORKDIR\t/app\nCMD\t["node","s.js"]', "node s.js", "/app"],
    ['ENTRYPOINT ./run.sh\nCMD ["x"]', "./run.sh", "/home/user"],
    ['CMD ["x"]\nENTRYPOINT ["tini", "--"]', "tini -- x", "/home/user"],
    ['ENTRYPOINT ["tini", "--"]\nCMD a && b', "tini -- /bin/sh -c 'a && b'", "/home/user"],
    ["WORKDIR /app\nUSER root\nCMD serve", `${ROOT} sh -c serve`, "/app"],
  ]) assert.deepEqual(Template().fromDockerfile(`FROM node:24\n${dockerfile}`).startCommand(), { cmd, cwd });
});

test("a stage begins with what the one before it set", () => {
  const t = Template().fromDockerfile("ARG D=/app\nFROM node:24 AS Base\nARG D\nWORKDIR $D\nUSER node:node\nCMD one\nFROM base\nWORKDIR web\n");
  assert.deepEqual(t.startCommand(), { cmd: "one", cwd: "/app/web" });
  const made = Template.toDockerfile(t.runCmd("npm ci").copy("a.txt", "."));
  assert.ok(made.includes("\nUSER node:node\nRUN") && made.includes("getent passwd node |") && made.includes('COPY --chown=node:node ["a.txt", "/app/web/"]'));
  assert.equal(Template().fromDockerfile('FROM node:24 AS a\nCMD one\nFROM a\nENTRYPOINT ["two"]').startCommand().cmd, "two");
  assert.ok(Template.toDockerfile(Template().fromDockerfile("FROM node:24\nUSER 0:0\n").runCmd("apt-get update")).includes("USER 0:0\nRUN <<'QR_RUN'\nexport HOME=/root\n"));
  for (const unknown of ["WORKDIR $WHERE", "WORKDIR $WHERE\nWORKDIR web", "ENV A=/x\nENV A=$WHERE/y\nWORKDIR $A", "USER $WHERE"])
    assert.throws(() => Template().fromDockerfile(`FROM node:24\n${unknown}\n`), /\$WHERE has no value/);
  assert.throws(() => Template().fromDockerfile("FROM node:24\nARG D=1\nWORKDIR /a${D:+/on}\n"), /isn't supported/);
  assert.ok(Template.toDockerfile(Template().fromDockerfile("\ufeffFROM e2bdev/base\nRUN true")).startsWith("FROM quietrobot/base\n"));
});

test("paths start at the file that made the template", async () => {
  assert.deepEqual(names(await Template().copy("e2b-template.test.mjs", "/x").files()), ["e2b-template.test.mjs"]);
});

// -- building ----------------------------------------------------------------------

test("build sends the files and tells the log", async () => {
  const told = [];
  const template = Template({ fileContextPath: folder }).copy("a.txt", "/x").setStartCmd("serve");
  const info = await Template.build(template, "My_App:v2", { cpuCount: 2, memoryMB: 2048, onBuildLogs: (e) => told.push(e), apiKey: "e2b_old" });
  assert.deepEqual(info, { templateId: "tpl_1", buildId: "tbl_1", name: "my-app-v2", alias: "my-app-v2", tags: [] });
  const { dockerfile, ...body } = bodyOf("POST /templates");
  assert.deepEqual(body, { name: "my-app-v2", files: "tfl_1", start: { cmd: "serve", cwd: "/home/user" }, cpus: 2, memoryMb: 4096 });
  assert.ok(dockerfile.startsWith("FROM quietrobot/base\n"));
  assert.deepEqual(names(bodyOf("POST /template-files")), ["a.txt"]);
  assert.ok(told[0] instanceof e2b.LogEntryStart && told.at(-1) instanceof e2b.LogEntryEnd);
  assert.deepEqual(told.slice(-3, -1).map((e) => e.message), ["one", "two"]);
});

test("a name that is taken is built again", async () => {
  taken = true;
  await Template.build(Template(), { alias: "x", cpuCount: 1 });
  const { dockerfile, ...body } = bodyOf("POST /templates/x/builds");
  assert.deepEqual([typeof dockerfile, body], ["string", { files: null, start: null }]);
  assert.deepEqual(bodyOf("PATCH /templates/tpl_1"), { cpus: 1, memoryMb: 2048 });
  calls = [];
  await Template.build(Template(), "x");
  assert.deepEqual(bodyOf("PATCH /templates/tpl_1"), { cpus: null, memoryMb: null }, "the size it had is cleared");
});

test("a name that is allowed here is sent as it is", async () => {
  for (const name of ["my--app", "app-", "tpl_1"]) {
    calls = [];
    await Sandbox.create(name);
    await Template.exists(name);
    await Template.delete(name);
    assert.equal(bodyOf("POST /sandboxes").template, name);
    assert.deepEqual(calls.slice(1).map((c) => c.at), [`GET /templates/${name}`, `DELETE /templates/${name}`]);
  }
});

test("what a failed build throws", async () => {
  await assert.rejects(Template.build(Template({ fileContextPath: folder }).copy("gone", "/x"), "x"), (e) => e instanceof e2b.FileUploadError && /No file matches/.test(e.message));
  await assert.rejects(Template.build(Template(), "x", { cpuCount: 64 }), e2b.InvalidArgumentError);
  await assert.rejects(Template.build(Template(), "x", { tags: ["v1"] }), e2b.InvalidArgumentError);
  failure = "npm install: exit code 1";
  await assert.rejects(Template.build(Template(), "x"), (e) => e instanceof e2b.BuildError && /exit code 1/.test(e.message));
});

test("status, exists and delete", async () => {
  const info = await Template.buildInBackground(Template(), "x");
  const s = await Template.getBuildStatus(info, { logsOffset: 1 });
  assert.deepEqual([s.status, s.logEntries.map((e) => e.message)], ["ready", ["two"]]);
  assert.deepEqual([await Template.exists("x"), await Template.aliasExists("gone")], [true, false]);
  await Template.delete("My_App");
  assert.equal(calls.at(-1).at, "DELETE /templates/my-app");
});

test("a sandbox starts by the name that was built", async () => {
  for (const [name, sent] of [["My_App", "my-app"], ["code-interpreter-v1", "code-interpreter"], ["ubuntu:24.04", "ubuntu:24.04"], ["ubuntu-24.04", "ubuntu-24.04"], ["team/app:latest", "app"], ["tpl_Ab", "tpl_Ab"]]) {
    await Sandbox.create(name);
    assert.equal(bodyOf("POST /sandboxes").template, sent);
  }
});

test("our own client sends a folder, a start command and a size", async () => {
  const qr = new Sandboxes();
  await qr.createTemplate({ name: "x", dockerfile: "FROM node:24", files: folder, start: { cmd: "npm start", port: 3000 }, cpus: 2, memoryMb: 4096 });
  assert.deepEqual(bodyOf("POST /templates"), { name: "x", dockerfile: "FROM node:24", start: { cmd: "npm start", port: 3000 }, cpus: 2, memoryMb: 4096, files: "tfl_1" });
  assert.equal(calls.find((c) => c.at === "POST /template-files").type, "application/gzip");
  await qr.rebuildTemplate("x", "FROM node:25");
  assert.deepEqual(bodyOf("POST /templates/x/builds"), { dockerfile: "FROM node:25" });
  await qr.rebuildTemplate("x", { files: null, start: null });
  assert.deepEqual(bodyOf("POST /templates/x/builds"), { files: null, start: null });
});

test("the steps that are one command", () => {
  const t = Template().fromPythonImage();
  t.pipInstall().pipInstall(["flask", "click"], { g: false }).bunInstall("tsx", { g: true }).bunInstall("vite", { dev: true });
  t.gitClone("https://x.dev/a.git", "/srv/a", { branch: "main", depth: 1 }).gitClone("https://x.dev/b.git", undefined, { user: "root" });
  t.makeDir(["/a", "/b"], { mode: 0o755 }).makeSymlink("/a", "/c", { force: true }).remove("/a", { recursive: true, force: true }).rename("/b", "/d", { force: true, user: "root" });
  const steps = [...Template.toDockerfile(t).matchAll(/USER (\S+)\nRUN <<'QR_RUN'\nexport HOME=\S+\n.*\nexec \$S -c '(.*)'\nQR_RUN/g)].map((m) => [m[1], m[2]]);
  assert.deepEqual(steps, [
    ["0:0", "pip install ."],
    ["1000:1000", "pip install --user flask click"],
    ["0:0", "bun install -g tsx"],
    ["1000:1000", "bun install --dev vite"],
    ["1000:1000", "git clone https://x.dev/a.git --branch main --single-branch --depth 1 /srv/a"],
    ["0:0", "git clone https://x.dev/b.git"],
    ["1000:1000", "mkdir -p -m 0755 /a /b"],
    ["1000:1000", "ln -s -f /a /c"],
    ["1000:1000", "rm -r -f /a"],
    ["0:0", "mv -f /b /d"],
  ]);
});

test("an error that isn't the build's keeps its own", async () => {
  for (const [status, code] of [[401, "unauthorized"], [403, "plan_limit"]]) {
    globalThis.fetch = async () => Response.json({ error: { code, message: code } }, { status });
    for (const call of [() => Template.exists("x"), () => Template.build(Template(), "x")])
      await assert.rejects(call, (e) => e.code === code && !(e instanceof e2b.BuildError));
  }
});
