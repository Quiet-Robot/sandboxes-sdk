/**
 * E2B's template builder on our templates: the chain of calls becomes a Dockerfile, the files it copies and a start
 * command, and Template.build() has them built here. Import it from "@quietrobot/sandboxes/e2b".
 */

import { type ConnectionOpts, InvalidArgumentError, connectClient, ownTemplate, sudo } from "./e2b-types.js";
import { SandboxesError, type TemplateStart } from "./index.js";
import { nodeModules, pack } from "./pack.js";

/** E2B's own images and templates, and the one of ours that has the same tools. */
const OURS: Record<string, string> = {
  base: "base",
  "e2bdev/base": "base",
  "code-interpreter-v1": "code-interpreter",
  "code-interpreter-beta": "code-interpreter",
  "code-interpreter": "code-interpreter",
  "e2bdev/code-interpreter": "code-interpreter",
  desktop: "desktop",
  claude: "coding-agent",
  codex: "coding-agent",
  opencode: "coding-agent",
};

/** The sizes a sandbox comes in: vCPUs, MB. */
const SIZES = [[1, 2048], [2, 4096], [4, 8192], [8, 16384]] as const;

/** The longest a create waits for a start command. */
const MAX_WAIT_SEC = 75;

/** Said to code that hands over a registry's password with the image: here it is saved once, apart from the code. */
const LOGIN_FIRST =
  "Save the registry's login once with qr registries add ADDRESS --username NAME, or on the dashboard (Templates, Registry logins). Then call fromImage(image) with the image alone";

/** The folders npm -g and pip write to. E2B lets its user write there while building. */
const local = (mode: string) => `find /usr/local -xdev -type d ! -path '/usr/local/lib/qr*' -exec chmod ${mode} {} + 2>/dev/null || true`;

// -- errors, logs and answers ---------------------------------------------------

/** A template couldn't be built. Like E2B's, not a SandboxError. */
export class BuildError extends SandboxesError {
  constructor(message: string, status = 422, code = "build_failed") {
    super(status, code, message);
    this.name = "BuildError";
  }
}

/** The files a template copies couldn't be read or sent. */
export class FileUploadError extends BuildError {
  constructor(message: string) {
    super(message);
    this.name = "FileUploadError";
  }
}

export type LogEntryLevel = "debug" | "info" | "warn" | "error";

/** A line of a build's log. */
export class LogEntry {
  readonly message: string;

  constructor(
    readonly timestamp: Date,
    readonly level: LogEntryLevel,
    message: string,
  ) {
    // eslint-disable-next-line no-control-regex
    this.message = message.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, "");
  }

  toString(): string {
    return `[${this.timestamp.toISOString()}] [${this.level}] ${this.message}`;
  }
}

export class LogEntryStart extends LogEntry {
  constructor(timestamp: Date, message: string) {
    super(timestamp, "debug", message);
  }
}

export class LogEntryEnd extends LogEntry {
  constructor(timestamp: Date, message: string) {
    super(timestamp, "debug", message);
  }
}

const LEVELS: LogEntryLevel[] = ["debug", "info", "warn", "error"];

/** Prints a build's log, one line each: Template.build(template, name, { onBuildLogs: defaultBuildLogger() }). */
export function defaultBuildLogger({ minLevel = "info" }: { minLevel?: LogEntryLevel } = {}): (entry: LogEntry) => void {
  return (e) => {
    if (LEVELS.indexOf(e.level) >= LEVELS.indexOf(minLevel)) console.log(`${e.timestamp.toTimeString().slice(0, 8)} ${e.level.toUpperCase().padEnd(5)} ${e.message}`);
  };
}

const line = (message: string) => new LogEntry(new Date(), "info", message);

/** What Template.build() returns. Start a sandbox with Sandbox.create(name). */
export type BuildInfo = { alias: string; name: string; tags: string[]; templateId: string; buildId: string };
export type TemplateBuildStatus = "building" | "waiting" | "ready" | "error";
export type BuildStatusReason = { message: string; step?: string; logEntries: LogEntry[] };
export type TemplateBuildStatusResponse = { buildID: string; templateID: string; status: TemplateBuildStatus; logEntries: LogEntry[]; logs: string[]; reason?: BuildStatusReason };

const STATUS: Record<string, TemplateBuildStatus> = { queued: "waiting", building: "building", sealing: "building", ready: "ready" };

// -- ready checks ---------------------------------------------------------------

/** A command that exits 0 once a start command is ready. */
export class ReadyCmd {
  constructor(
    private readonly cmd: string,
    /** @internal */
    readonly port?: number,
  ) {}

  getCmd(): string {
    return this.cmd;
  }
}

/** Quoted for a shell, only when it has to be. */
const sh = (s: string) => (/^[\w@%+=:,./-]+$/.test(s) ? s : `'${s.replaceAll("'", `'"'"'`)}'`);

/** Ready once something listens on the port. Needs no tools in the image. */
export const waitForPort = (port: number) => new ReadyCmd(`[ -n "$(ss -Htuln sport = :${port})" ]`, port);
/** Ready once the URL answers with this status. Needs curl in the image. */
export const waitForURL = (url: string, statusCode = 200) => new ReadyCmd(`[ "$(curl -s -o /dev/null -w "%{http_code}" ${sh(url)})" = "${statusCode}" ]`);
/** Ready once a program with this name runs. Needs pgrep in the image. */
export const waitForProcess = (processName: string) => new ReadyCmd(`pgrep ${sh(processName)} > /dev/null`);
/** Ready once the file is there. */
export const waitForFile = (filename: string) => new ReadyCmd(`[ -f ${sh(filename)} ]`);
/** Ready after this many milliseconds. */
export const waitForTimeout = (timeout: number) => new ReadyCmd(`sleep ${Math.max(1, Math.floor(timeout / 1000))}`);

// -- the builder ----------------------------------------------------------------

type PathLike = string | URL;
export type TemplateOptions = { /** Where copied files are. Defaults to the folder of the file that made the Template. */ fileContextPath?: PathLike; fileIgnorePatterns?: string[] };
export type CopyOptions = { forceUpload?: true; user?: string; mode?: number; resolveSymlinks?: boolean; gzip?: boolean };
export type CopyItem = CopyOptions & { src: PathLike | PathLike[]; dest: PathLike };

const text = (p: PathLike) => (typeof p === "string" ? p : nodeModules().url.fileURLToPath(p.href));
const list = (p: PathLike | PathLike[]) => (Array.isArray(p) ? p : [p]).map(text);
const words = (...parts: (string | false | undefined)[]) => parts.filter(Boolean).join(" ");
// As E2B: a string may name several. Only what a shell would trip over is quoted (pandas>=2).
const packages = (names: string | string[] = []) => (Array.isArray(names) ? names : [names]).map((p) => (/[<>|&;()*!$`]/.test(p) ? sh(p) : p));

/** E2B's `user` is uid 1000 here. By number, since an image may have a name of its own for it. */
const account = (user: string) => ({ user: "1000:1000", sandbox: "1000:1000", root: "0:0" })[user] ?? user;
const homeOf = (user: string) => ({ root: "/root", user: "/home/user", sandbox: "/home/user" })[user] ?? `$(getent passwd ${sh(user.split(":")[0]!)} | cut -d: -f6)`;
/** /home/user is a link to /home/sandbox. */
const real = (path: string) => path.replace(/^\/home\/user(?=\/|$)/, "/home/sandbox");

/** a joined with b, without ., .. and doubled slashes. An absolute b stands alone. */
function joined(a: string, b: string): string {
  const path = a && !b.startsWith("/") ? `${a}/${b}` : b;
  const parts: string[] = [];
  for (const p of path.split("/")) {
    if (p === ".." && parts.length && parts.at(-1) !== "..") parts.pop();
    else if (p === ".." ? !path.startsWith("/") : p && p !== ".") parts.push(p);
  }
  return (path.startsWith("/") ? "/" : "") + parts.join("/") || ".";
}

/** The folder of the file that called us, which E2B's relative paths start from. */
function callerFolder(): string {
  const { fs, path, url } = nodeModules();
  const files = (new Error().stack ?? "").split("\n").flatMap((frame) => /(?:\(|at (?:async )?|@)((?:file:\/\/)?(?:\/|[A-Za-z]:[\\/])[^()]*?):\d+(?::\d+)?\)?$/.exec(frame.trim())?.[1] ?? []);
  const folders = files.map((f) => path.dirname(f.startsWith("file:") ? url.fileURLToPath(f) : f));
  const caller = folders.find((f) => f !== folders[0]);
  return caller && fs.existsSync(caller) ? caller : process.cwd();
}

const SHELLS = new Set(["sh", "bash", "zsh", "ash", "/bin/sh", "/bin/bash", "/bin/zsh", "/bin/ash", "/usr/bin/bash"]);

/** A Dockerfile's instructions, continued lines joined and heredocs' bodies left out. */
function instructions(dockerfile: string): [name: string, args: string][] {
  const out: [string, string][] = [];
  const lines = dockerfile.split(/\r?\n/);
  while (lines.length) {
    let at = lines.shift()!;
    if (!at.trim() || at.trimStart().startsWith("#")) continue;
    while (at.trimEnd().endsWith("\\") && lines.length) {
      at = `${at.trimEnd().slice(0, -1)} `;
      while (lines[0]?.trimStart().startsWith("#")) lines.shift();
      at += lines.shift() ?? "";
    }
    const [, name = "", args = ""] = /^\s*(\S+)\s*(.*)$/s.exec(at) ?? [];
    if (/^(RUN|COPY|ADD)$/i.test(name)) {
      for (const [, strip, , word] of args.matchAll(/<<(-?)(["']?)([A-Za-z_]\w*)\2/g)) {
        while (lines.length && (strip ? lines[0]!.replace(/^\t+/, "") : lines[0]) !== word) lines.shift();
        lines.shift();
      }
    }
    out.push([name.toUpperCase(), args.trim()]);
  }
  return out;
}

/** Whether the last stage builds on one of our images. */
function onOurs(start: string): boolean {
  const stages = instructions(start).flatMap(([name, args]) => (name === "FROM" ? [args.split(/\s+/).filter((w) => !w.startsWith("--"))] : []));
  let image = stages.pop()?.[0]?.toLowerCase() ?? "";
  for (const [from, , as] of stages.reverse()) if (as?.toLowerCase() === image) image = from!.toLowerCase();
  return image.startsWith("quietrobot/");
}

/** A CMD's or ENTRYPOINT's command, and whether it is the shell form. */
type Command = { text: string; shell: boolean };
function commandOf(args: string): Command {
  if (args.startsWith("[")) {
    try {
      return { text: (JSON.parse(args) as unknown[]).map((w) => sh(String(w))).join(" "), shell: false };
    } catch {
      // Not a list after all: a shell command that starts with a test.
    }
  }
  return { text: args, shell: true };
}

const NONE: Command = { text: "", shell: false };

/** A Dockerfile's word without its quotes. */
const bare = (s: string) => s.replace(/"((?:\\.|[^"\\])*)"|'([^']*)'|\\(.)/g, (_, double?: string, single?: string, one?: string) => double?.replace(/\\(["\\$])/g, "$1") ?? single ?? one ?? "");

/** A text whose variables are known, or why it isn't one: raised only when it turns out to matter. */
type Filled = string | InvalidArgumentError;

function filled(text: string, names: Map<string, Filled>, where: string): Filled {
  let out = "";
  let at = 0;
  for (let start = text.indexOf("$"); start >= 0; start = text.indexOf("$", at)) {
    const m = /^\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)(?:(:?)-((?:[^{}]|\{[^{}]*\})*))?\})/.exec(text.slice(start));
    if (!m) return new InvalidArgumentError(`${where}: this way to use a variable isn't supported here. Write the value out`);
    const name = (m[1] ?? m[2])!;
    let known = names.get(name);
    if (m[4] !== undefined && (known === undefined || (m[3] && !known))) known = filled(m[4], names, where);
    if (known === undefined) return new InvalidArgumentError(`${where}: $${name} has no value in the Dockerfile. Write it out, or give it one with ENV or ARG`);
    if (typeof known !== "string") return known;
    out += text.slice(at, start) + known;
    at = start + m[0].length;
  }
  return out + text.slice(at);
}

function known(value: Filled): string {
  if (typeof value !== "string") throw value;
  return value;
}

/** What a stage of a Dockerfile leaves for the steps after it. A stage that starts from another begins with its. */
class Stage {
  entry = NONE;
  cmd = NONE;
  /** A new ENTRYPOINT drops the CMD of the stage before, not one of its own stage. */
  ownCmd = false;
  workdir: Filled = "";
  user: Filled = "";
  names = new Map<string, Filled>();
  /** The names ENV gave, which an ARG doesn't change. */
  fixed = new Set<string>();

  constructor(before?: Stage) {
    if (before) Object.assign(this, before, { ownCmd: false, names: new Map(before.names), fixed: new Set(before.fixed) });
  }

  fill(name: string, text: string): Filled {
    return filled(bare(text), this.names, `${name} ${text}`);
  }

  start(): string {
    const { entry, cmd } = this;
    if (!entry.text || !cmd.text) return entry.text || cmd.text;
    // As Docker: a shell-form ENTRYPOINT takes no arguments, and a shell-form CMD reaches it as sh -c.
    return entry.shell ? entry.text : `${entry.text} ${cmd.shell ? `/bin/sh -c ${sh(cmd.text)}` : cmd.text}`;
  }
}

const PAIRS = /([A-Za-z_]\w*)(?:=((?:"(?:\\.|[^"\\])*"|'[^']*'|\\.|[^\s"'\\])*))?/g;

function lastStage(dockerfile: string): Stage {
  /** The ARGs before the first FROM, which a stage has once it names them. */
  const given = new Stage();
  let stage = given;
  const stages = new Map<string, Stage>();
  const steps: Record<string, (args: string) => void> = {
    FROM(args) {
      const [image = "", , as] = args.split(/\s+/).filter((w) => !w.startsWith("--")).map((w) => String(filled(w, given.names, "FROM")));
      stage = new Stage(stages.get(image.toLowerCase()));
      if (as) stages.set(as.toLowerCase(), stage);
    },
    ARG(args) {
      for (const [, key, value] of args.matchAll(PAIRS)) {
        const set = value === undefined ? given.names.get(key!) : stage.fill("ARG", value);
        if (set !== undefined && !stage.fixed.has(key!)) stage.names.set(key!, set);
      }
    },
    ENV(args) {
      const pairs = /^[^\s=]+=/.test(args) ? [...args.matchAll(PAIRS)] : [/^(\S+)\s*(.*)$/s.exec(args) ?? ["", "", ""]];
      // Each sees the values from before the line.
      for (const [key, value] of pairs.map(([, k, v]) => [k!, stage.fill("ENV", v ?? "")] as const)) {
        stage.names.set(key, value);
        stage.fixed.add(key);
      }
    },
    ENTRYPOINT(args) {
      stage.entry = commandOf(args);
      if (!stage.ownCmd) stage.cmd = NONE;
    },
    CMD(args) {
      stage.cmd = commandOf(args);
      stage.ownCmd = true;
    },
    WORKDIR(args) {
      const to = stage.fill("WORKDIR", args);
      // From a folder that isn't known, a relative one isn't either.
      if (typeof to !== "string") stage.workdir = to;
      else if (to.startsWith("/")) stage.workdir = joined("", to);
      else if (typeof stage.workdir === "string") stage.workdir = joined(stage.workdir || "/", to);
    },
    USER(args) {
      stage.user = stage.fill("USER", args);
    },
  };
  for (const [name, args] of instructions(dockerfile)) if (Object.hasOwn(steps, name)) steps[name]!(args);
  return stage;
}

/** A template being described: start with a from...() call, chain the steps, end with setStartCmd(). */
export class TemplateBuilder {
  private readonly folder?: string;
  private readonly ignore: string[];
  private from = "FROM quietrobot/base";
  private readonly lines: string[] = [];
  private readonly sources: string[] = [];
  private readonly followed: string[] = [];
  /** A Dockerfile that copies takes from the whole folder. */
  private wholeFolder = false;
  private sudo = false;
  private user = "user";
  private workdir = "/home/user";
  /** Where the first step runs: a Dockerfile's own WORKDIR, or the home folder. */
  private firstWorkdir = "/home/user";
  private readonly names = new Set(["PATH", "HOME"]);
  private start?: TemplateStart;

  constructor(o: TemplateOptions = {}) {
    const { fileContextPath: at } = o;
    this.ignore = o.fileIgnorePatterns ?? [];
    if (at) this.folder = nodeModules().path.resolve(text(at));
    else {
      try {
        this.folder = callerFolder();
      } catch {
        // No file system. It matters only once a file is copied.
      }
    }
  }

  // where it starts

  private image(image: string): this {
    this.from = `FROM ${image}`;
    return this;
  }

  /** Starts from any Linux image that has a shell: a public one, or a private one whose registry login you saved. */
  fromImage(image: string, credentials?: { username: string; password: string }): this {
    if (credentials) throw new InvalidArgumentError(LOGIN_FIRST);
    if (!image || /\s/.test(image)) throw new InvalidArgumentError("fromImage() takes an image's name, such as node:24");
    if (!image.startsWith("e2bdev/")) return this.image(image);
    const ours = OURS[image.replace(/:latest$/, "")];
    if (!ours) throw new InvalidArgumentError(`${image} is E2B's own image. Start from the public image or the template of ours with the tools you need`);
    return this.image(`quietrobot/${ours}`);
  }

  fromDebianImage = (variant = "stable"): this => this.fromImage(`debian:${variant}`);
  fromUbuntuImage = (variant = "latest"): this => this.fromImage(`ubuntu:${variant}`);
  fromFedoraImage = (variant = "latest"): this => this.fromImage(`fedora:${variant}`);
  fromAlpineImage = (variant = "latest"): this => this.fromImage(`alpine:${variant}`);
  fromArchImage = (variant = "latest"): this => this.fromImage(`archlinux:${variant}`);
  fromPythonImage = (version = "3"): this => this.fromImage(`python:${version}`);
  fromNodeImage = (variant = "lts"): this => this.fromImage(`node:${variant}`);
  fromBunImage = (variant = "latest"): this => this.fromImage(`oven/bun:${variant}`);
  /** Starts from quietrobot/base: Python, Node.js, git and build tools. */
  fromBaseImage = (): this => this.image("quietrobot/base");

  /** Starts from one of our templates, by our name for it or E2B's. */
  fromTemplate(template: string): this {
    if (template === "mcp-gateway" || template === "devcontainer") throw new InvalidArgumentError(`E2B's ${template} template isn't here`);
    // One of ours by name; the build says so when there is none.
    return this.image(`quietrobot/${OURS[template] ?? template.replace("quietrobot/", "")}`);
  }

  fromAWSRegistry(_image: string, _credentials: unknown): this {
    throw new InvalidArgumentError(LOGIN_FIRST);
  }

  fromGCPRegistry(image: string, credentials: unknown): this {
    return this.fromAWSRegistry(image, credentials);
  }

  /**
   * Starts with a Dockerfile, given as text or as a path. Its CMD or ENTRYPOINT becomes the start command, and the next
   * steps run in its WORKDIR, as its USER. What it copies comes from the template's folder: with no .dockerignore
   * there, .git and node_modules are left out.
   */
  fromDockerfile(dockerfileContentOrPath: string): this {
    let content = dockerfileContentOrPath.replace(/^\ufeff/, "");
    if (!content.includes("\n") && !/^\s*FROM /i.test(content)) {
      const { fs, path } = nodeModules();
      const file = path.resolve(this.folder ?? ".", content);
      if (!fs.existsSync(file)) throw new InvalidArgumentError(`There is no Dockerfile at ${file}`);
      content = new TextDecoder().decode(fs.readFileSync(file));
    }
    // E2B's base image, by the name it has here.
    this.from = content.trimEnd().replace(/^(\s*FROM\s+(?:--\S+\s+)*)(e2bdev\/[\w-]+)(?::latest)?(?=\s|$)/gim, (_, from: string, image: string) => {
      const ours = OURS[image.toLowerCase()];
      return from + (ours ? `quietrobot/${ours}` : image);
    });
    for (const [name, args] of instructions(content)) {
      if (/^(COPY|ADD)$/.test(name) && !/--from=|<<|^(?:--\S+\s+)*(https?|git|ssh)[:@]/.test(args)) this.wholeFolder = true;
    }
    const stage = lastStage(content);
    const [workdir, user] = [known(stage.workdir), known(stage.user)];
    if (workdir) this.workdir = this.firstWorkdir = workdir;
    if (user) this.user = /^(root|0)(:|$)/.test(user) ? "root" : user;
    const start = stage.start();
    if (start && !SHELLS.has(start)) this.start = { cmd: start };
    return this;
  }

  // the steps

  private run(cmd: string, user = this.user): this {
    this.sudo ||= /\bsudo\b/.test(cmd);
    // Our images' own sudo asks the sandbox's agent, which isn't there while building.
    if (this.sudo && onOurs(this.from)) cmd = `sudo() { /usr/bin/sudo "$@"; }\n${cmd}`;
    this.lines.push(
      `USER ${account(user)}`,
      // As a script of its own, so newlines and # in the command mean what they do in a shell. bash when there is one, as E2B.
      `RUN <<'QR_RUN'\nexport HOME=${homeOf(user)}\nS=sh; command -v bash >/dev/null 2>&1 && S=bash\nexec $S -c ${sh(cmd)}\nQR_RUN`,
    );
    return this;
  }

  /** Runs a command, or several joined with &&, while building. */
  runCmd(command: string | string[], o: { user?: string } = {}): this {
    return this.run(Array.isArray(command) ? command.join(" && ") : command, o.user);
  }

  /** Copies files or folders, by their path from the folder of the file that made the Template. */
  copy(src: PathLike | PathLike[], dest: PathLike, o: CopyOptions = {}): this {
    const sources = list(src).map((s) => s.replaceAll("\\", "/"));
    const into = text(dest).replaceAll("\\", "/");
    // Into a folder, which Docker tells from a file's new name by the / at its end.
    const folder = /(^|\/)\.?$/.test(into) || sources.length > 1 || sources.some((s) => /[*?[]/.test(s));
    const target = real(joined(this.workdir, into)).replace(/\/+$/, "") + (folder ? "/" : "");
    const flags = `--chown=${account(o.user ?? this.user)}${o.mode === undefined ? "" : ` --chmod=${o.mode.toString(8)}`}`;
    for (const source of sources) {
      const path = joined("", source);
      if (path.startsWith("/") || /^[A-Za-z]:/.test(path) || path.split("/")[0] === "..") {
        throw new InvalidArgumentError(`${source} is outside the template's folder. Give a path inside ${this.folder ?? "it"}, or another folder as fileContextPath`);
      }
      if (path.includes("**")) throw new InvalidArgumentError(`${source}: ** isn't supported here. Copy the folder, and leave files out with fileIgnorePatterns`);
      this.sources.push(path);
      if (o.resolveSymlinks) this.followed.push(path);
      this.lines.push(`COPY ${flags} [${JSON.stringify(path)}, ${JSON.stringify(target)}]`);
    }
    return this;
  }

  copyItems(items: CopyItem[]): this {
    for (const { src, dest, ...o } of items) this.copy(src, dest, o);
    return this;
  }

  remove(path: PathLike | PathLike[], o: { force?: boolean; recursive?: boolean; user?: string } = {}): this {
    return this.run(words("rm", o.recursive && "-r", o.force && "-f", ...list(path).map(sh)), o.user);
  }

  rename(src: PathLike, dest: PathLike, o: { force?: boolean; user?: string } = {}): this {
    return this.run(words("mv", o.force && "-f", sh(text(src)), sh(text(dest))), o.user);
  }

  makeDir(path: PathLike | PathLike[], o: { mode?: number; user?: string } = {}): this {
    return this.run(words("mkdir", "-p", o.mode !== undefined && `-m ${o.mode.toString(8).padStart(4, "0")}`, ...list(path).map(sh)), o.user);
  }

  makeSymlink(src: PathLike, dest: PathLike, o: { user?: string; force?: boolean } = {}): this {
    return this.run(words("ln", "-s", o.force && "-f", sh(text(src)), sh(text(dest))), o.user);
  }

  /** The folder the next steps and the start command run in. */
  setWorkdir(workdir: PathLike): this {
    this.workdir = joined(this.workdir, text(workdir));
    // WORKDIR alone would make it root's. What is missing of the path becomes the user's, as E2B does.
    this.lines.push(
      "USER 0:0",
      `RUN d=${sh(real(this.workdir))}; t=$d; while [ ! -d "$(dirname "$t")" ]; do t=$(dirname "$t"); done; [ -d "$d" ] || { mkdir -p "$d" && chown -R ${account(this.user)} "$t"; }`,
      `WORKDIR ${real(this.workdir)}`,
    );
    return this;
  }

  /**
   * Who the next steps run as. The start command runs as root after setUser("root"), and as `sandbox` after any other
   * user, as commands in a sandbox do.
   */
  setUser(user: string): this {
    this.user = user;
    return this;
  }

  /** Variables for the next steps. Here they are set in the template's sandboxes too. */
  setEnvs(envs: Record<string, string>): this {
    for (const [name, value] of Object.entries(envs)) {
      if (value.includes("\n") || !/^[A-Za-z_]\w*$/.test(name)) throw new InvalidArgumentError(`${name.slice(0, 80)}: a variable has a name of letters, digits and _, and a value on one line`);
      this.names.add(name);
      const known = [...this.names].sort().join("|");
      // $PATH and variables set before are filled in; any other $ is itself.
      const kept = value.replaceAll("\\", "\\\\").replaceAll('"', '\\"').replace(new RegExp(`\\$(?!(?:${known})\\b|\\{(?:${known})\\})`, "g"), "\\$");
      this.lines.push(`ENV ${name}="${kept}"`);
    }
    return this;
  }

  /** Nothing to skip: every build here starts from nothing. */
  skipCache(): this {
    return this;
  }

  pipInstall(names?: string | string[], { g = true }: { g?: boolean } = {}): this {
    return this.run(words("pip", "install", !g && "--user", ...(names?.length ? packages(names) : ["."])), g ? "root" : undefined);
  }

  npmInstall(names?: string | string[], { g, dev }: { g?: boolean; dev?: boolean } = {}): this {
    return this.run(words("npm", "install", g && "-g", dev && "--save-dev", ...packages(names)), g ? "root" : undefined);
  }

  bunInstall(names?: string | string[], { g, dev }: { g?: boolean; dev?: boolean } = {}): this {
    return this.run(words("bun", "install", g && "-g", dev && "--dev", ...packages(names)), g ? "root" : undefined);
  }

  aptInstall(names: string | string[], o: { noInstallRecommends?: boolean; fixMissing?: boolean } = {}): this {
    const install = "apt-get update && DEBIAN_FRONTEND=noninteractive DEBCONF_NOWARNINGS=yes apt-get install -y";
    return this.run(words(install, o.noInstallRecommends && "--no-install-recommends", o.fixMissing && "--fix-missing", ...packages(names)), "root");
  }

  gitClone(url: string, path?: PathLike, o: { branch?: string; depth?: number; user?: string } = {}): this {
    return this.run(words("git", "clone", sh(url), o.branch && `--branch ${sh(o.branch)} --single-branch`, o.depth !== undefined && `--depth ${o.depth}`, path && sh(text(path))), o.user);
  }

  addMcpServer(_servers: unknown): this {
    throw new InvalidArgumentError("E2B's MCP gateway isn't here, so a template can't add servers to it");
  }

  betaDevContainerPrebuild(_devcontainerDirectory: string): this {
    throw new InvalidArgumentError("Dev containers aren't supported here. Build from the Dockerfile the dev container uses");
  }

  betaSetDevContainerStart(devcontainerDirectory: string): this {
    return this.betaDevContainerPrebuild(devcontainerDirectory);
  }

  /**
   * What every new sandbox runs, and what says it is ready. Here it starts with each sandbox, not once while
   * building, so Sandbox.create() takes as long as it needs, up to 75 seconds.
   */
  setStartCmd(startCommand: string, readyCommand?: string | ReadyCmd): this {
    this.start = { cmd: startCommand };
    return readyCommand ? this.setReadyCmd(readyCommand) : this;
  }

  setReadyCmd(readyCommand: string | ReadyCmd): this {
    const { port, cmd } = typeof readyCommand === "string" ? { port: undefined, cmd: readyCommand } : { port: readyCommand.port, cmd: readyCommand.getCmd() };
    this.start = { cmd: this.start?.cmd ?? "true", ...(port ? { port } : { readyCmd: cmd }), timeoutSec: MAX_WAIT_SEC };
    return this;
  }

  // what it comes to

  /** @internal */
  dockerfile(): string {
    const ours = onOurs(this.from);
    const first = [
      // The user and home E2B code expects, before anything runs as them.
      "set -e",
      "grep -q '^user:' /etc/passwd || echo 'user:x:1000:1000::/home/user:/bin/sh' >> /etc/passwd",
      "grep -q '^user:' /etc/group || echo 'user:x:1000:' >> /etc/group",
      "mkdir -p /home/sandbox",
      "if [ ! -L /home/user ]; then",
      "  if [ -d /home/user ]; then cp -a /home/user/. /home/sandbox/ && rm -rf /home/user; fi",
      "  ln -s sandbox /home/user",
      "fi",
      "chown -R 1000:1000 /home/sandbox",
    ];
    const last: string[] = [];
    if (!ours) {
      first.push(local("a+w"));
      last.push(local("go-w"));
    }
    if (this.sudo) {
      first.push(
        "if [ ! -x /usr/bin/sudo ]; then",
        "  if command -v apt-get; then apt-get update && apt-get install -y --no-install-recommends sudo",
        "  elif command -v apk; then apk add --no-cache sudo",
        "  elif command -v pacman; then pacman -Sy --noconfirm sudo",
        "  else dnf install -y sudo; fi",
        "fi",
        "mkdir -p /etc/sudoers.d && echo '#1000 ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/qr-build",
      );
      last.push("rm -f /etc/sudoers.d/qr-build");
    }
    const root = (script: string[]) => `USER 0:0\nRUN <<'QR_RUN'\n${script.join("\n")}\nQR_RUN`;
    return `${[this.from, root(first), `WORKDIR ${real(this.firstWorkdir)}`, ...this.lines, ...(last.length ? ["WORKDIR /", root(last)] : [])].join("\n")}\n`;
  }

  /** @internal */
  startCommand(): TemplateStart | undefined {
    if (!this.start) return undefined;
    // Root goes through sudo in plain sight, so an approval rule on sudo sees it.
    return { ...this.start, cmd: this.user === "root" ? `${sudo()} sh -c ${sh(this.start.cmd)}` : this.start.cmd, cwd: this.workdir };
  }

  /** @internal */
  async files(): Promise<Uint8Array | undefined> {
    if (!this.wholeFolder && !this.sources.length) return undefined;
    try {
      return await pack(this.folder ?? ".", { only: [...(this.wholeFolder ? ["."] : []), ...this.sources], ignore: this.ignore, follow: this.followed });
    } catch (e) {
      throw new FileUploadError((e as Error).message);
    }
  }
}

/** E2B's names for what the chained calls return. */
export type TemplateFinal = TemplateBuilder;
export type TemplateClass = TemplateBuilder;

// -- building -------------------------------------------------------------------

export type BuildOptions = ConnectionOpts & {
  /** Another way to give the name. */
  alias?: string;
  /** Not here: give each version a name of its own. */
  tags?: string[];
  /** Rounded up to one of our sizes. It is what a sandbox gets that names none. */
  cpuCount?: number;
  memoryMB?: number;
  /** Every build here starts from nothing. */
  skipCache?: boolean;
  onBuildLogs?: (entry: LogEntry) => void;
};

function sizeFor({ cpuCount = 0, memoryMB = 0 }: BuildOptions): { cpus?: number; memoryMb?: number } {
  if (!cpuCount && !memoryMB) return {};
  const size = SIZES.find(([cpus, memory]) => cpus >= cpuCount && memory >= memoryMB);
  if (!size) throw new InvalidArgumentError(`No sandbox is that large. The largest here has ${SIZES.at(-1)!.join(" vCPUs and ")} MB`);
  return { cpus: size[0], memoryMb: size[1] };
}

/** A build's own failure as E2B's BuildError. A wrong key, a limit and the like keep their own. */
const failed = (e: unknown) =>
  e instanceof SandboxesError && !(e instanceof BuildError) && ["build_failed", "build_timeout", "invalid_dockerfile"].includes(e.code) ? new BuildError(e.message, e.status, e.code) : e;

type Named = [name: string, options?: BuildOptions] | [options: BuildOptions & { alias: string }];
const named = ([a, b]: Named): BuildOptions & { name?: string } => (typeof a === "string" ? { ...b, name: a } : { ...a, name: a.alias });
const logLines = (log: string) => log.split("\n").filter((l) => l.trim()).map(line);

/** Starts the build and returns at once. getBuildStatus() says how it goes. */
async function buildInBackground(template: TemplateClass, ...args: Named): Promise<BuildInfo> {
  const { name: given, tags, onBuildLogs, ...o } = named(args);
  if (!given) throw new InvalidArgumentError('Name the template: Template.build(template, "my-template")');
  if (tags?.length) throw new InvalidArgumentError("Templates have no tags here. Give each version a name of its own, such as my-template-v2");
  const name = ownTemplate(given);
  const size = sizeFor(o);
  const client = connectClient(o).within({ signal: o.signal });
  const [dockerfile, start, packed] = [template.dockerfile(), template.startCommand(), await template.files()];
  let info: { templateId: string; buildId: string };
  try {
    const files = packed && (await client.sendTemplateFiles(packed));
    if (packed) onBuildLogs?.(line(`Sent ${Math.round(packed.length / 1024)} KB of files`));
    try {
      const made = await client.createTemplate({ name, dockerfile, files, start, ...size, wait: false });
      info = { templateId: made.id, buildId: (made.latestBuild as { id: string }).id };
    } catch (e) {
      if (!(e instanceof SandboxesError) || e.code !== "conflict") throw e;
      const again = await client.rebuildTemplate(name, { dockerfile, files: files ?? null, start: start ?? null });
      info = { templateId: again.templateId ?? name, buildId: again.id };
      await client.updateTemplate(info.templateId, { cpus: size.cpus ?? null, memoryMb: size.memoryMb ?? null });
    }
  } catch (e) {
    throw failed(e);
  }
  onBuildLogs?.(line(`Building ${name}`));
  return { ...info, name, alias: name, tags: [] };
}

/** Builds the template and waits until it is ready, or throws BuildError. A template of this name is built again. */
async function build(template: TemplateClass, ...args: Named): Promise<BuildInfo> {
  const { onBuildLogs, ...o } = named(args);
  onBuildLogs?.(new LogEntryStart(new Date(), "Build started"));
  try {
    const info = await buildInBackground(template, ...args);
    // The log comes in pieces that may end inside a line.
    let rest = "";
    const onLog = (more: string) => {
      const lines = (rest + more).split("\n");
      rest = lines.pop()!;
      logLines(lines.join("\n")).forEach(onBuildLogs!);
    };
    try {
      await connectClient(o).within({ signal: o.signal }).waitForTemplate(info.templateId, undefined, onBuildLogs && onLog);
    } catch (e) {
      throw failed(e);
    } finally {
      if (onBuildLogs) onLog("\n");
    }
    return info;
  } finally {
    onBuildLogs?.(new LogEntryEnd(new Date(), "Build finished"));
  }
}

async function getBuildStatus(info: Pick<BuildInfo, "templateId" | "buildId">, o: ConnectionOpts & { logsOffset?: number } = {}): Promise<TemplateBuildStatusResponse> {
  const b = await connectClient(o).within(o).templateBuild(info.buildId);
  const logEntries = logLines(b.log ?? "").slice(o.logsOffset ?? 0);
  return {
    buildID: info.buildId,
    templateID: info.templateId,
    status: STATUS[b.status] ?? "error",
    logEntries,
    logs: logEntries.map(String),
    ...(b.error ? { reason: { message: b.error, logEntries: logEntries.slice(-20) } } : {}),
  };
}

/** Whether you have a template of this name. */
async function exists(name: string, o: ConnectionOpts = {}): Promise<boolean> {
  try {
    await connectClient(o).within(o).template(ownTemplate(name));
    return true;
  } catch (e) {
    if (e instanceof SandboxesError && e.status === 404) return false;
    throw e;
  }
}

/**
 * Describes and builds a template of your own.
 *
 *   const template = Template().fromNodeImage("24").aptInstall("git").copy("app", "/home/user/app");
 *   await Template.build(template, "my-app", { cpuCount: 2, memoryMB: 4096 });
 *   await Sandbox.create("my-app");
 */
export const Template = Object.assign((options?: TemplateOptions) => new TemplateBuilder(options), {
  build,
  buildInBackground,
  getBuildStatus,
  exists,
  aliasExists: exists,
  /** Deletes a template. Sandboxes that run from it keep running. */
  delete: async (name: string, o: ConnectionOpts = {}): Promise<void> => void (await connectClient(o).within(o).deleteTemplate(ownTemplate(name))),
  /** The Dockerfile that is built here. */
  toDockerfile: (template: TemplateClass): string => template.dockerfile(),
  /** What is sent to be built, without the files. */
  toJSON: async (template: TemplateClass): Promise<string> => JSON.stringify({ dockerfile: template.dockerfile(), start: template.startCommand() }, null, 2),
});
