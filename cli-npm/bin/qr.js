#!/usr/bin/env node
// `npx @quietrobot/cli` and `npm install -g @quietrobot/cli` give you `qr`.
//
// This package carries no binary. On first run it downloads the standalone qr
// for this computer from the GitHub release with the same version as this
// package, checks it against that release's SHA256SUMS.txt, keeps it in a
// cache folder and runs it. Later runs start it straight from the cache.
//
//   QR_BINARY=/path/to/qr    run this qr instead (no download)
//   QR_CACHE_DIR=/somewhere  where downloads are kept
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { chmodSync, existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const REPO = "Quiet-Robot/sandboxes-sdk";
const here = dirname(fileURLToPath(import.meta.url));
const { version } = JSON.parse(readFileSync(join(here, "..", "package.json"), "utf8"));

export function target(platform = process.platform, arch = process.arch) {
  const os = { linux: "linux", darwin: "macos", win32: "windows" }[platform];
  const cpu = { x64: "x64", arm64: platform === "win32" ? "x64" : "arm64" }[arch];
  if (!os || !cpu) return null;
  return `qr-${os}-${cpu}${os === "windows" ? ".exe" : ""}`;
}

export function cacheDir(env = process.env, platform = process.platform) {
  if (env.QR_CACHE_DIR) return env.QR_CACHE_DIR;
  if (platform === "win32") return join(env.LOCALAPPDATA || join(homedir(), "AppData", "Local"), "quietrobot", "cache");
  if (platform === "darwin") return join(homedir(), "Library", "Caches", "quietrobot");
  return join(env.XDG_CACHE_HOME || join(homedir(), ".cache"), "quietrobot");
}

/** The sum SHA256SUMS.txt lists for one file, or null. */
export function sumFor(sums, file) {
  for (const line of sums.split("\n")) {
    const [hash, name] = line.trim().split(/\s+/);
    if (name && name.replace(/^\*/, "") === file) return hash.toLowerCase();
  }
  return null;
}

async function get(url) {
  const res = await fetch(url, { redirect: "follow" });
  if (!res.ok) throw new Error(`${url} answered ${res.status}`);
  return Buffer.from(await res.arrayBuffer());
}

export async function ensure({ base = `https://github.com/${REPO}/releases/download/v${version}`, dir = join(cacheDir(), version), log = (m) => process.stderr.write(m + "\n") } = {}) {
  const asset = target();
  if (!asset) throw new Error(`no qr build for ${process.platform} ${process.arch}. Use: pipx install quietrobot-sandboxes`);
  const bin = join(dir, process.platform === "win32" ? "qr.exe" : "qr");
  if (existsSync(bin)) return bin;
  log(`qr: downloading ${asset} ${version} (once)…`);
  const [body, sums] = await Promise.all([get(`${base}/${asset}`), get(`${base}/SHA256SUMS.txt`)]);
  const want = sumFor(sums.toString("utf8"), asset);
  if (!want) throw new Error(`${asset} isn't listed in the release's SHA256SUMS.txt`);
  const got = createHash("sha256").update(body).digest("hex");
  if (got !== want) throw new Error(`checksum mismatch for ${asset} (expected ${want}, got ${got}); nothing was kept`);
  mkdirSync(dir, { recursive: true });
  const tmp = `${bin}.${process.pid}.tmp`;
  writeFileSync(tmp, body, { mode: 0o755 });
  chmodSync(tmp, 0o755);
  renameSync(tmp, bin);
  return bin;
}

async function main() {
  let bin = process.env.QR_BINARY;
  try {
    bin ||= await ensure();
  } catch (e) {
    process.stderr.write(`qr: ${e.message}\n`);
    process.exit(1);
  }
  const r = spawnSync(bin, process.argv.slice(2), { stdio: "inherit", windowsHide: false });
  if (r.error) {
    process.stderr.write(`qr: couldn't start ${bin}: ${r.error.message}\n`);
    process.exit(1);
  }
  if (r.signal) process.kill(process.pid, r.signal);
  process.exit(r.status ?? 1);
}

if (process.argv[1] && fileURLToPath(import.meta.url) === (await import("node:fs")).realpathSync(process.argv[1])) await main();
