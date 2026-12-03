// Live check of @quietrobot/e2e and the e2e template against the real API.
// Needs QR_API_KEY. Builds (or rebuilds) the "e2e" template, then:
//   1. the preview proxy: a private port gets a token, /json/version needs it,
//      and Playwright attaches over wss with X-QR-Preview-Token on the handshake
//   2. mode b: `e2e run` here, leasing Chromium through quietrobot()
//   3. mode a: `e2e run` inside an e2e sandbox
// Every sandbox it starts is destroyed at the end. Never prints a key or token.
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { Sandboxes } from "@quietrobot/sandboxes";
import { buildTemplate } from "@quietrobot/e2e";
import { chromium } from "playwright-core";

const qr = new Sandboxes();
const EGRESS = { mode: "allowlist", allow: ["example.com"] };
const TAGS = { e2e_provider: "quietrobot", e2e_run: `live-${Date.now()}`, purpose: "e2e-live-check" };
const results = [];
const started = [];
const step = async (name, fn) => {
  const t0 = Date.now();
  try {
    const detail = await fn();
    results.push({ name, ok: true, ms: Date.now() - t0, detail });
    console.log(`PASS ${name} (${Date.now() - t0} ms)${detail ? `: ${detail}` : ""}`);
  } catch (e) {
    results.push({ name, ok: false, ms: Date.now() - t0, detail: e.message });
    console.log(`FAIL ${name}: ${e.message}`);
  }
};
const assert = (c, m) => { if (!c) throw new Error(m); };

async function e2eSandbox() {
  const sbx = await qr.create({ template: "e2e", egress: EGRESS, metadata: TAGS, timeoutSec: 1200, run: { cmd: "qr-cdp start", background: true } });
  started.push(sbx.id);
  for (let i = 0; i < 120; i++) {
    const e = await sbx.exec("qr-cdp status", { timeoutMs: 10_000 });
    if (e.exitCode === 0) return sbx;
    await new Promise((r) => setTimeout(r, 500));
  }
  const log = await sbx.exec("tail -n 20 /tmp/qr-cdp/*.log");
  throw new Error(`qr-cdp never answered: ${log.stdout}`);
}

if (process.env.E2E_LIVE_DIAG) {
  // Only show the e2e template's recent builds and the end of their logs.
  const t = await qr.template("e2e");
  console.log(JSON.stringify({ ...t, builds: undefined }, null, 1));
  for (const b of (t.builds ?? []).slice(0, 3)) {
    const full = await qr.templateBuild(b.id);
    console.log(`\n--- build ${b.id} ${full.status} ${full.error ?? ""} started ${full.startedAt} ended ${full.endedAt}, log ${full.log?.length ?? "missing"} chars`);
    console.log((full.log ?? "").split("\n").slice(-60).join("\n"));
  }
  process.exit(0);
}

try {
  await step("template builds", async () => {
    // A build from this run's Dockerfile in the last 3 hours is reused: a rebuild takes ~8 minutes.
    const have = await qr.template("e2e").catch(() => null);
    const fresh = have?.status === "ready" && have.latestBuild?.status === "ready" && Date.now() - Date.parse(have.latestBuild.endedAt ?? 0) < 3 * 3600_000;
    const t = fresh ? have : await buildTemplate({ log: (l) => console.log(l), timeoutMs: 25 * 60_000 });
    if (fresh) console.log(`Reusing build ${have.latestBuild.id} from ${have.latestBuild.endedAt}`);
    return `${t.name} ${t.status}, base ${t.base}, ${Math.round((t.sizeBytes ?? 0) / 1e6)} MB`;
  });
  if (!results[0].ok) throw new Error("no template, nothing else to check");

  let sbx, port;
  await step("sandbox starts and qr-cdp answers", async () => {
    const t0 = Date.now();
    sbx = await e2eSandbox();
    const proxyVars = (await sbx.exec("env | grep -i '_proxy=' | sed 's/=.*//' | sort | tr '\\n' ' '")).stdout.trim();
    return `${sbx.id}, ready in ${Date.now() - t0} ms, proxy vars: ${proxyVars || "none"}`;
  });
  if (sbx) {
    await step("a private port returns a token", async () => {
      port = await sbx.ports.expose(9223, "private");
      assert(port.token, "no token");
      return new URL(port.url).host;
    });
    const host = port && new URL(port.url).host;
    await step("/json/version refuses a request without the token", async () => {
      const r = await fetch(`https://${host}/json/version`, { redirect: "manual" });
      assert(r.status !== 200, `got 200 without a token`);
      return `HTTP ${r.status}`;
    });
    let ws;
    await step("/json/version answers with the token, rewritten to wss://<preview host>", async () => {
      const r = await fetch(`https://${host}/json/version`, { headers: { "X-QR-Preview-Token": port.token } });
      assert(r.ok, `HTTP ${r.status}`);
      ws = (await r.json()).webSocketDebuggerUrl;
      assert(ws.startsWith(`wss://${host}/devtools/browser/`), `webSocketDebuggerUrl ${ws}`);
      return "ok";
    });
    await step("the WebSocket handshake is refused without the token", async () => {
      const err = await chromium.connectOverCDP(ws, { timeout: 20_000 }).then((b) => (b.close(), null), (e) => e);
      assert(err, "connected without a token");
      return err.message.split("\n")[0].slice(0, 120);
    });
    await step("Playwright attaches over wss with X-QR-Preview-Token on the handshake and browses", async () => {
      const b = await chromium.connectOverCDP(ws, { headers: { "X-QR-Preview-Token": port.token }, timeout: 30_000 });
      const page = await b.contexts()[0].newPage();
      await page.goto("https://example.com", { timeout: 30_000 });
      const title = await page.title();
      const blocked = await page.goto("https://www.wikipedia.org", { timeout: 20_000 }).then(() => "loaded", (e) => e.message.split("\n")[0]);
      await b.close();
      assert(title === "Example Domain", `title ${title}`);
      return `title "${title}"; a host outside the allowlist: ${blocked.slice(0, 80)}`;
    });
    // The older address, <port>-<sandbox id>.<domain>, is still served: does its WebSocket go through?
    const old = `9223-${sbx.id.replace("_", "-")}.${host.split(".").slice(1).join(".")}`;
    await step("the older address <port>-<sandbox> carries the WebSocket with the token", async () => {
      const r = await fetch(`https://${old}/json/version`, { headers: { "X-QR-Preview-Token": port.token } });
      assert(r.ok, `HTTP ${r.status}`);
      const url = (await r.json()).webSocketDebuggerUrl;
      const b = await chromium.connectOverCDP(url, { headers: { "X-QR-Preview-Token": port.token }, timeout: 30_000 });
      const page = await b.contexts()[0].newPage();
      await page.goto("https://example.com", { timeout: 30_000 });
      const title = await page.title();
      await b.close();
      assert(title === "Example Domain", `title ${title}`);
      return `${url.split("/devtools")[0]}: title "${title}"`;
    });
  }

  await step("mode b: e2e run here, browsers leased through quietrobot()", async () => {
    const cwd = fileURLToPath(new URL("./project/", import.meta.url));
    const r = spawnSync("npx", ["e2e", "run"], { cwd, encoding: "utf8", timeout: 10 * 60_000, env: { ...process.env, E2E_TELEMETRY_DISABLED: "1" } });
    const out = (r.stdout + r.stderr).replace(/\x1b\[[0-9;]*m/g, "");
    console.log(out);
    assert(r.status === 0, `exit ${r.status}`);
    const left = (await qr.list()).filter((s) => s.metadata?.purpose === "e2e-live-check" && s.metadata?.e2e_run !== TAGS.e2e_run && ["starting", "running"].includes(s.status));
    assert(left.length === 0, `left running: ${left.map((s) => s.id).join(", ")}`);
    return (out.match(/Tests\s+.*/) ?? [""])[0];
  });

  let inside;
  await step("mode a: sandbox for the whole suite", async () => {
    inside = await qr.create({ template: "e2e", egress: EGRESS, metadata: TAGS, timeoutSec: 1200 });
    started.push(inside.id);
    const test = (await import("node:fs")).readFileSync(new URL("./project/tests/example.e2e.ts", import.meta.url), "utf8");
    await inside.files.write("/home/sandbox/suite/tests/example.e2e.ts", test);
    return inside.id;
  });
  const variants = {
    plain: "web()",
    connect: "web({ connect: { cdpEndpoint: async () => 'http://127.0.0.1:9222' } })",
  };
  for (const [name, engine] of Object.entries(variants)) {
    if (!inside) break;
    await step(`mode a: e2e run inside the sandbox with ${name === "connect" ? "web({ connect }) to qr-cdp's Chromium" : "a plain web()"}`, async () => {
      if (name === "connect") {
        const st = await inside.exec("qr-cdp start >/dev/null 2>&1; qr-cdp status >/dev/null && echo up");
        assert(st.stdout.includes("up"), "qr-cdp didn't start");
      }
      await inside.files.write(
        "/home/sandbox/suite/e2e.config.ts",
        `import type { E2EConfig } from 'e2e';\nimport { web } from '@e2e-dev/web';\n\nexport default {\n  targets: [{ name: 'inside', engine: ${engine}, app: { url: 'https://example.com' } }],\n  workers: 2,\n} satisfies E2EConfig;\n`,
      );
      const e = await inside.exec("cd ~/suite && e2e run 2>&1", { timeoutMs: 300_000 });
      const out = (e.stdout ?? "").replace(/\x1b\[[0-9;]*m/g, "");
      console.log(out.slice(-3000));
      assert(e.exitCode === 0, `exit ${e.exitCode}`);
      return (out.match(/Tests\s+.*/) ?? [""])[0];
    });
  }
} finally {
  for (const id of started) await qr.get(id).then((s) => s.destroy()).catch(() => {});
  const stray = (await qr.list()).filter((s) => s.metadata?.purpose === "e2e-live-check" && ["starting", "running", "paused"].includes(s.status));
  for (const s of stray) await qr.get(s.id).then((x) => x.destroy()).catch(() => {});
  console.log(`\nDestroyed ${started.length} started here, ${stray.length} stray.`);
  console.log("\nSUMMARY");
  for (const r of results) console.log(`${r.ok ? "PASS" : "FAIL"}  ${r.name}${r.detail ? `  (${r.detail})` : ""}`);
  process.exitCode = results.every((r) => r.ok) ? 0 : 1;
}
