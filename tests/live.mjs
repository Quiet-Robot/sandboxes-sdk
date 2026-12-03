// Live checks of the TypeScript SDK and its E2B mode against the real API.
// Needs QR_API_KEY (and QR_BASE_URL to point elsewhere). Starts two small
// sandboxes and destroys them. Run after building: node tests/live.mjs
import { Sandboxes, CommandDeniedError, SandboxesError } from "../typescript/dist/index.js";
import { Sandbox as E2B, CommandExitError } from "../typescript/dist/e2b.js";

let failed = 0;
const ok = (name, cond, extra = "") => {
  console.log(`${cond ? "ok  " : "FAIL"} ${name}${extra ? ` (${extra})` : ""}`);
  if (!cond) failed++;
};

// Each step gets a time limit, so a hang shows up as a named failure.
const skip = (name, why) => console.log(`skip ${name} (${why})`);
const step = async (name, ms, f) => {
  const t0 = Date.now();
  let timer;
  try {
    await Promise.race([f(), new Promise((_, rej) => (timer = setTimeout(() => rej(new Error(`timed out after ${ms} ms`)), ms)))]);
  } catch (e) {
    ok(name, false, String(e?.stack ?? e).slice(0, 500));
  } finally {
    clearTimeout(timer);
    console.log(`     ${name}: ${Date.now() - t0} ms`);
  }
};

const qr = new Sandboxes();
const sbx = await qr.create({ timeoutSec: 300, metadata: { purpose: "sdk-live-test" } });
try {
  ok("create", sbx.info.status === "running", sbx.id);
  await step("exec", 60_000, async () => {
    const r = await sbx.exec("echo hi; echo err >&2; exit 3");
    ok("exec", r.stdout === "hi\n" && r.stderr === "err\n" && r.exitCode === 3, JSON.stringify(r).slice(0, 300));
    const st = await sbx.exec("cat", { stdin: "from stdin" });
    ok("exec stdin", st.stdout === "from stdin", JSON.stringify(st.stdout));
  });

  await step("exec streams", 60_000, async () => {
    const seen = [];
    const s = await sbx.exec("for i in 1 2 3; do echo $i; sleep 0.4; done", { onStdout: (d) => seen.push(d) });
    ok("exec streams", s.exitCode === 0 && seen.join("") === "1\n2\n3\n", JSON.stringify({ seen, s }).slice(0, 400));
  });

  await step("spawn + stdin", 60_000, async () => {
    // An org with any approval rule holds interactive sessions for approval; don't wait for a person here.
    const p = await sbx.spawn("read x; echo got:$x", { interactive: true, waitForApproval: false });
    if (p.execution.status === "pending_approval") return skip("spawn + stdin", "this org holds interactive sessions for approval");
    await p.sendStdin("abc\n");
    const pe = await p.wait();
    ok("spawn + stdin", pe.stdout?.includes("got:abc"), JSON.stringify(pe).slice(0, 300));
  });

  await step("kill", 60_000, async () => {
    const long = await sbx.spawn("sleep 300");
    await long.kill("KILL");
    const ke = await long.wait();
    ok("kill", ke.status !== "running", ke.status);
  });

  await step("terminal", 60_000, async () => {
    const t = await sbx.terminal({ cols: 80, rows: 24, cmd: "sh", waitForApproval: false });
    if (t.execution.status === "pending_approval") return skip("terminal", "this org holds interactive sessions for approval");
    await t.sendStdin("echo term-$((6*7))\nexit\n");
    let screen = "";
    for await (const { data } of t) screen += data;
    ok("terminal", screen.includes("term-42"), JSON.stringify(screen.slice(-80)));
  });

  await step("files", 60_000, async () => {
    await sbx.files.write("work/a.txt", "file body");
    ok("files", (await sbx.files.readText("work/a.txt")) === "file body");
    const ls = await sbx.files.list("work");
    ok("files list", ls.entries.some((e) => e.name === "a.txt"), JSON.stringify(ls).slice(0, 200));
  });

  await step("runCode", 120_000, async () => {
    const c1 = await sbx.runCode("x = 20\nprint('p')\nx * 2");
    ok("runCode", c1.stdout === "p\n" && c1.results[0]?.text === "40", JSON.stringify(c1).slice(0, 300));
    const c2 = await sbx.runCode("x + 1");
    ok("runCode keeps state", c2.results[0]?.text === "21", JSON.stringify(c2).slice(0, 300));
    const c3 = await sbx.runCode("1/0");
    ok("runCode error", c3.error?.name === "ZeroDivisionError");
  });

  await step("ports", 90_000, async () => {
    await sbx.spawn("python3 -m http.server 8000", { cwd: "work" });
    const port = await sbx.ports.expose(8000, "public");
    ok("ports expose", port.url?.startsWith("https://8000-"), port.url);
    let body = "";
    let last = "";
    for (let i = 0; i < 20 && !body.includes("a.txt"); i++) {
      await new Promise((r) => setTimeout(r, 500));
      body = await fetch(port.url)
        .then(async (r) => ((last = `${r.status} ${r.headers.get("server") ?? ""}`), r.text()))
        .catch((e) => ((last = String(e?.cause ?? e)), ""));
    }
    ok("preview url serves", body.includes("a.txt"), `${last} ${body.slice(0, 120)}`);
    ok("host()", sbx.host(8000) === new URL(port.url).host, sbx.host(8000));
  });

  await step("metrics", 30_000, async () => {
    const m = await sbx.metrics(1);
    ok("metrics", typeof m === "object" && m !== null);
  });

  await step("templates", 30_000, async () => {
    const t = await qr.templates();
    ok("templates", Array.isArray(t.templates) && t.official.some((o) => o.name === "code-interpreter"), JSON.stringify(t.official.map((o) => o.name)));
  });

  await step("report + image", 60_000, async () => {
    const r = await sbx.report();
    const pdf = await sbx.reportPdf();
    const img = await sbx.image();
    ok("report", typeof r === "object" && r !== null);
    ok("report pdf", pdf.length > 100 && String.fromCharCode(...pdf.slice(0, 4)) === "%PDF", String(pdf.length));
    ok("image", typeof img === "object" && img !== null);
  });

  await step("learn mode", 60_000, async () => {
    await sbx.learnEgress();
    const l = await sbx.learnedEgress();
    ok("learn mode", Array.isArray(l.suggestions), JSON.stringify(l).slice(0, 200));
    await sbx.stopLearningEgress();
  });

  await step("spend cap", 30_000, async () => {
    const i = await sbx.setSpendCap(1);
    ok("spend cap", i.id === sbx.id, JSON.stringify(i).slice(0, 200));
  });

  // Only held or sudo commands save the files first, and this key can't approve
  // a held one, so this checks the call and its refusal for a plain command.
  await step("undo", 60_000, async () => {
    const plain = await sbx.exec("true");
    const err = await qr.undo(plain.id).then(() => null, (e) => e);
    ok("undo refuses a command with nothing saved", err instanceof SandboxesError && err.status >= 400 && err.status < 500 && /saved/.test(err.message), String(err));
  });
} catch (e) {
  ok("no exception", false, String(e?.stack ?? e));
} finally {
  await sbx.destroy().catch(() => {});
}

// Resize a paused sandbox: copied at the new size, original destroyed, copy stays paused.
await step("resize paused", 240_000, async () => {
  const src = await qr.create({ timeoutSec: 300, metadata: { purpose: "sdk-live-test" } });
  let copy;
  try {
    await src.files.write("keep.txt", "kept");
    await src.pause();
    copy = await src.resize({ cpus: 2 }).catch((e) => {
      if (e instanceof SandboxesError && e.code === "plan_limit") return null;
      throw e;
    });
    if (!copy) return skip("resize paused", "this plan can't use 2 vCPUs");
    ok("resize gives a new paused copy", copy.id !== src.id && copy.info.status === "paused" && copy.info.cpus === 2, `${copy.id} ${copy.info.status} ${copy.info.cpus}`);
    const gone = await qr.get(src.id).then((s) => s.info.status, () => "gone");
    ok("resize destroys the original", gone === "gone" || gone === "destroyed" || gone === "stopped", gone);
    await copy.resume();
    ok("resize keeps the files", (await copy.files.readText("keep.txt")) === "kept");
  } finally {
    await src.destroy().catch(() => {});
    await copy?.destroy().catch(() => {});
  }
});

// E2B mode
const e = await E2B.create({ timeoutMs: 180_000 });
await step("e2b", 180_000, async () => {
  ok("e2b create", !!e.sandboxId, e.sandboxId);
  const r = await e.commands.run("echo $FOO", { envs: { FOO: "bar" } });
  ok("e2b run", r.stdout === "bar\n" && r.exitCode === 0);
  let threw = false;
  try {
    await e.commands.run("exit 7");
  } catch (err) {
    threw = err instanceof CommandExitError && err.exitCode === 7;
  }
  ok("e2b non-zero throws CommandExitError", threw);
  const h = await e.commands.run("sleep 1; echo bg", { background: true });
  const hr = await h.wait();
  ok("e2b background", hr.stdout === "bg\n", JSON.stringify(hr));
  await e.files.write("hello.txt", "hi");
  ok("e2b files", (await e.files.read("hello.txt")) === "hi" && (await e.files.exists("hello.txt")));
  const ex = await e.runCode("import math\nmath.sqrt(16)");
  ok("e2b runCode", ex.text === "4.0", ex.text);
  ok("e2b getHost", e.getHost(3000).startsWith("3000-"));
  ok("e2b isRunning", await e.isRunning());
});
await e.kill().catch(() => {});

console.log(failed ? `${failed} failed` : "all passed");
process.exit(failed ? 1 : 0);
