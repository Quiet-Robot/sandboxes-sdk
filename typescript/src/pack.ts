/**
 * Packs a folder as the gzipped tar a template build takes its files from (POST /template-files), leaving out what a
 * .dockerignore names. Node, Bun and Deno only: node's modules are looked up when a folder is packed, so the client
 * still loads where there are none.
 */

/** Left out of a whole folder that has no .dockerignore: big, and made again by the build. */
const DEFAULT_IGNORE = ["**/.git", "**/node_modules"];

type Stat = { size: number; mode: number; mtimeMs: number; isFile(): boolean; isDirectory(): boolean; isSymbolicLink(): boolean };
type Fs = {
  existsSync(path: string): boolean;
  readFileSync(path: string): Uint8Array;
  readdirSync(path: string): string[];
  readlinkSync(path: string): string;
  lstatSync(path: string): Stat;
  statSync(path: string): Stat;
  realpathSync(path: string): string;
};
type Path = { resolve(...parts: string[]): string; join(...parts: string[]): string; dirname(path: string): string; isAbsolute(path: string): boolean; posix: { normalize(path: string): string; join(...parts: string[]): string } };

/** Node's modules, without an import a bundler for the browser would trip over. */
export function nodeModules(): { fs: Fs; path: Path; url: { fileURLToPath(url: string): string } } {
  const get = typeof process === "undefined" ? undefined : (process as unknown as { getBuiltinModule?: (name: string) => never }).getBuiltinModule;
  if (!get) throw new Error("Reading a template's files needs Node.js 20.16 or later (22.3 or later on 22), Bun or Deno");
  return { fs: get("node:fs"), path: get("node:path"), url: get("node:url") };
}

const literal = (s: string) => s.replace(/[\\^$.*+?()[\]{}|/-]/g, "\\$&");

function regex(pattern: string): RegExp {
  let out = "";
  for (let i = 0; i < pattern.length; ) {
    const c = pattern[i]!;
    const end = c === "[" ? pattern.indexOf("]", i + 2) : -1;
    if (pattern.startsWith("**/", i)) (out += "(?:.*/)?"), (i += 3);
    else if (pattern.startsWith("**", i)) (out += ".*"), (i += 2);
    else if (c === "*") (out += "[^/]*"), i++;
    else if (c === "?") (out += "[^/]"), i++;
    else if (end > 0) (out += `[${pattern.slice(i + 1, end).replace(/[\\[]/g, "\\$&")}]`), (i = end + 1);
    else if (c === "\\" && i + 1 < pattern.length) (out += literal(pattern[i + 1]!)), (i += 2);
    else (out += literal(c)), i++;
  }
  return new RegExp(`^(?:${out})$`, "s");
}

const slashes = (path: string) => path.replace(/^\/+|\/+$/g, "");

/** A .dockerignore's lines: the last one that matches a path, or a folder it is in, decides. */
export class Ignore {
  private readonly rules: { keep: boolean; path: RegExp }[] = [];

  constructor(lines: readonly string[]) {
    const { normalize } = nodeModules().path.posix;
    for (const raw of lines) {
      const line = raw.trim();
      if (!line || line.startsWith("#")) continue;
      const keep = line.startsWith("!");
      const path = slashes(normalize(keep ? line.slice(1).trim() : line));
      if (path && path !== ".") this.rules.push({ keep, path: regex(path) });
    }
  }

  /** Whether anything can be kept inside an ignored folder. */
  get exceptions(): boolean {
    return this.rules.some((r) => r.keep);
  }

  has(path: string): boolean {
    const parts = path.split("/");
    const prefixes = parts.map((_, n) => parts.slice(0, n + 1).join("/"));
    let ignored = false;
    for (const { keep, path: rule } of this.rules) if (ignored === keep && prefixes.some((p) => rule.test(p))) ignored = !keep;
    return ignored;
  }
}

// -- the tar -------------------------------------------------------------------

const BLOCK = 512;
const utf8 = (s: string) => new TextEncoder().encode(s);
const padding = (size: number) => new Uint8Array((BLOCK - (size % BLOCK)) % BLOCK);

type Entry = { type: string; mode?: number; mtimeMs?: number; body?: Uint8Array; link?: string };

function header(name: Uint8Array, link: Uint8Array, size: number, e: Entry): Uint8Array {
  const h = new Uint8Array(BLOCK);
  const octal = (at: number, n: number, length: number) => h.set(utf8(n.toString(8).padStart(length - 1, "0")), at);
  h.set(name.subarray(0, 100), 0);
  octal(100, (e.mode ?? 0o644) & 0o7777, 8);
  octal(108, 0, 8);
  octal(116, 0, 8);
  octal(124, size, 12);
  octal(136, Math.max(0, Math.floor((e.mtimeMs ?? 0) / 1000)), 12);
  h.set(utf8("        "), 148);
  h.set(utf8(e.type), 156);
  h.set(link.subarray(0, 100), 157);
  h.set(utf8("ustar  "), 257); // GNU's magic, which goes with its long names
  octal(148, h.reduce((a, b) => a + b, 0), 7);
  return h;
}

/** One file, folder or link. A name or link over 100 bytes goes in an entry of its own before it, as GNU's tar does. */
function tarred(path: string, e: Entry): Uint8Array[] {
  const name = utf8(path);
  const link = utf8(e.link ?? "");
  const body = e.body ?? new Uint8Array();
  const long = (type: string, text: Uint8Array) => (text.length > 100 ? tarred("././@LongLink", { type, body: new Uint8Array([...text, 0]) }) : []);
  return [...long("K", link), ...long("L", name), header(name, link, body.length, e), body, padding(body.length)];
}

// -- the folder ----------------------------------------------------------------

/** The paths under root that a pattern with * and ? names. */
function glob(fs: Fs, path: Path, root: string, pattern: string): string[] {
  let found = [""];
  for (const part of pattern.split("/")) {
    const rule = regex(part);
    const magic = /[*?[]/.test(part);
    found = found.flatMap((dir) => {
      const at = path.join(root, dir);
      const under = (name: string) => (dir ? `${dir}/${name}` : name);
      if (!magic) return lexists(fs, path.join(at, part)) ? [under(part)] : [];
      if (!fs.existsSync(at) || !fs.statSync(at).isDirectory()) return [];
      return fs.readdirSync(at).filter((name) => rule.test(name) && (part.startsWith(".") || !name.startsWith("."))).map(under);
    });
  }
  return found.sort();
}

function lexists(fs: Fs, path: string): boolean {
  try {
    return !!fs.lstatSync(path);
  } catch {
    return false;
  }
}

export type PackOptions = {
  /** Just these paths in the folder, which may hold * and ?. "." is the whole folder. */
  only?: readonly string[];
  /** More lines for its .dockerignore. */
  ignore?: readonly string[];
  /** Paths, which may hold * and ? too, where links are sent as what they point to. "." is the whole folder. */
  follow?: readonly string[];
};

/** The folder as a gzipped tar. */
export async function pack(folder: string, { only, ignore = [], follow = [] }: PackOptions = {}): Promise<Uint8Array> {
  const { fs, path } = nodeModules();
  const root = path.resolve(folder);
  if (!fs.existsSync(root) || !fs.statSync(root).isDirectory()) throw new Error(`${folder} is not a folder`);
  const rules = path.join(root, ".dockerignore");
  const lines = fs.existsSync(rules) ? new TextDecoder().decode(fs.readFileSync(rules)).split(/\r?\n/) : undefined;
  const named = new Ignore([...(lines ?? []), ...ignore]);
  const whole = lines ? named : new Ignore([...DEFAULT_IGNORE, ...ignore]);

  const find = (source: string) => (lexists(fs, path.join(root, source)) ? [source] : glob(fs, path, root, source));
  const links = new Set(follow.flatMap(find));
  const followed = (at: string) => links.has(".") || at.split("/").some((_, n, parts) => links.has(parts.slice(0, n + 1).join("/")));

  const chosen = new Set<string>();
  /** Takes what is at a path and under it. above: the real folders it is in. */
  const walk = (at: string, matcher: Ignore, above: string[] = []): number => {
    const full = path.join(root, at);
    const out = !!at && matcher.has(at);
    let count = 0;
    if (at && !out) {
      chosen.add(at);
      count++;
    }
    const stat = !at || followed(at) ? fs.statSync(full) : fs.lstatSync(full);
    if (stat.isDirectory() && (!out || matcher.exceptions)) {
      const real = fs.realpathSync(full);
      if (above.includes(real)) throw new Error(`${at} is a link to a folder it is in, so following it never ends`);
      for (const name of fs.readdirSync(full).sort()) count += walk(at ? `${at}/${name}` : name, matcher, [...above, real]);
    }
    return count;
  };
  for (const source of only ?? ["."]) {
    if (source === ".") {
      walk("", whole);
      continue;
    }
    const found = find(source);
    if (!found.length) throw new Error(`No file matches ${source} in ${root}`);
    const count = found.reduce((n, at) => n + walk(at, named), 0);
    if (!count) throw new Error(`${source} is left out by .dockerignore`);
  }

  const parts: Uint8Array[] = [];
  for (const at of chosen) {
    const full = path.join(root, at);
    const stat = followed(at) ? fs.statSync(full) : fs.lstatSync(full);
    const { mode, mtimeMs } = stat;
    if (stat.isSymbolicLink()) parts.push(...tarred(at, { type: "2", mode: 0o777, mtimeMs, link: fs.readlinkSync(full) }));
    else if (stat.isDirectory()) parts.push(...tarred(`${at}/`, { type: "5", mode, mtimeMs }));
    else if (stat.isFile()) parts.push(...tarred(at, { type: "0", mode, mtimeMs, body: fs.readFileSync(full) }));
  }
  const tar = new Blob([...parts, new Uint8Array(BLOCK * 2)] as BlobPart[]);
  return new Uint8Array(await new Response(tar.stream().pipeThrough(new CompressionStream("gzip"))).arrayBuffer());
}
