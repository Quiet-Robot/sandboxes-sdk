// Which files of a folder go into the sandbox: what git tracks (so .gitignore is honoured), no links, nothing big,
// and files that commonly hold secrets left out unless QR_INCLUDE_SECRETS=1. The names left out are returned.
import { execFileSync } from "node:child_process";
import { lstatSync, readdirSync } from "node:fs";
import { join, relative } from "node:path";

const SKIP = new Set([".git", "node_modules", ".venv", "__pycache__", "dist", "build", ".next"]);
const MAX_FILE = 2_000_000;
const SECRET = /^(\.env(\..*)?|\.npmrc|\.pypirc|\.netrc|\.git-credentials|id_(rsa|dsa|ecdsa|ed25519)(?!.*\.pub$).*|.*\.(pem|key|p12|pfx))$/i;

/** What git would track or show as new. Null when `root` isn't a git checkout. */
function gitFiles(root: string): string[] | null {
  try {
    const out = execFileSync("git", ["-C", root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"], { stdio: ["ignore", "pipe", "ignore"], maxBuffer: 1 << 28 });
    return out.toString("utf8").split("\0").filter(Boolean);
  } catch {
    return null;
  }
}

function* walk(root: string, at = root): Generator<string> {
  for (const name of readdirSync(at)) {
    if (SKIP.has(name)) continue;
    const p = join(at, name);
    const st = lstatSync(p); // lstat: a link is never followed, so nothing outside the folder is copied
    if (st.isDirectory()) yield* walk(root, p);
    else if (st.isFile() && st.size < MAX_FILE) yield relative(root, p);
  }
}

function* tracked(root: string, list: string[]): Generator<string> {
  for (const f of list) {
    if (f.split("/").some((part) => SKIP.has(part))) continue;
    const st = lstatSync(join(root, f), { throwIfNoEntry: false });
    if (st?.isFile() && st.size < MAX_FILE) yield f; // a link or a submodule folder is not a file
  }
}

export function collect(root: string, includeSecrets = process.env.QR_INCLUDE_SECRETS === "1"): { files: string[]; leftOut: string[] } {
  const list = gitFiles(root);
  const all = list ? tracked(root, list) : walk(root);
  const files: string[] = [];
  const leftOut: string[] = [];
  for (const f of all) {
    const isSecret = SECRET.test(f.slice(f.lastIndexOf("/") + 1));
    (isSecret && !includeSecrets ? leftOut : files).push(f);
  }
  return { files, leftOut };
}
