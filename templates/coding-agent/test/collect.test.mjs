// Which local files the coding-agent template copies into the sandbox. Runs on Node 22.18 or newer, which reads .ts.
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { collect } from "../collect.ts";

function folder(git) {
  const d = mkdtempSync(join(tmpdir(), "collect-"));
  mkdirSync(join(d, "src"));
  mkdirSync(join(d, "node_modules", "x"), { recursive: true });
  for (const f of ["src/a.ts", "src/.env.local", ".env", ".npmrc", "key.pem", "id_ed25519", "id_ed25519.pub", "node_modules/x/i.js", "ignored.log"]) writeFileSync(join(d, f), "x");
  writeFileSync(join(d, ".gitignore"), "ignored.log\n");
  symlinkSync("/etc/hostname", join(d, "link"));
  if (git) execFileSync("git", ["-C", d, "init", "-q"]);
  return d;
}

const SECRETS = [".env", ".npmrc", "id_ed25519", "key.pem", "src/.env.local"];

test("secret-looking files are left out and named, the rest is copied; links and installed folders never are", () => {
  for (const git of [false, true]) {
    const { files, leftOut } = collect(folder(git), false);
    assert.deepEqual(leftOut.sort(), SECRETS, `leftOut (git ${git})`);
    assert.ok(files.includes("src/a.ts") && files.includes("id_ed25519.pub"), `files (git ${git})`);
    assert.ok(!files.includes("link") && !files.some((f) => f.startsWith("node_modules")), `links and node_modules (git ${git})`);
    assert.ok(!files.some((f) => SECRETS.includes(f)), `no secret in files (git ${git})`);
  }
});

test("a git checkout follows .gitignore; a plain folder does not", () => {
  assert.ok(!collect(folder(true), false).files.includes("ignored.log"));
  assert.ok(collect(folder(false), false).files.includes("ignored.log"));
});

test("asking for secrets copies them and leaves nothing out", () => {
  const { files, leftOut } = collect(folder(true), true);
  assert.deepEqual(leftOut, []);
  for (const f of SECRETS) assert.ok(files.includes(f), f);
});

test("QR_INCLUDE_SECRETS=1 is the default switch", () => {
  const d = folder(false);
  process.env.QR_INCLUDE_SECRETS = "1";
  try {
    assert.deepEqual(collect(d).leftOut, []);
  } finally {
    delete process.env.QR_INCLUDE_SECRETS;
  }
  assert.deepEqual(collect(d).leftOut.sort(), SECRETS);
});
