/**
 * sandbox.git, as E2B's: git commands with typed answers. Import its types from "@quietrobot/sandboxes/e2b".
 *
 * A user name and password are handed to git in the command's environment and answered only to the host they are for,
 * so they are never in the command, its audit log entry or the repository's settings.
 */

import type { CommandStartOpts, Commands } from "./e2b.js";
import { AuthenticationError, CommandExitError, type CommandResult, InvalidArgumentError, SandboxError } from "./e2b-types.js";

/** The git server asked for a user name and password, or refused the ones it got. */
export class GitAuthError extends AuthenticationError {
  constructor(message: string) {
    super(message, { status: 401, code: "git_auth" });
    this.name = "GitAuthError";
  }
}

/** The branch follows no remote branch, so git doesn't know where to push or pull. */
export class GitUpstreamError extends SandboxError {
  constructor(message: string) {
    super(message, undefined, ["GitUpstreamError", 0, "git_upstream"]);
  }
}

/** What every call takes, as commands.run does. clone, push and pull have no time limit unless you give one. */
export type GitRequestOpts = Pick<CommandStartOpts, "envs" | "user" | "cwd" | "timeoutMs" | "requestTimeoutMs">;

type Login = { username?: string; password?: string };

export interface GitCloneOpts extends GitRequestOpts, Login {
  path?: string;
  branch?: string;
  depth?: number;
  /** Leaves the user name and password in the repository's settings, where anything in the sandbox can read them. */
  dangerouslyStoreCredentials?: boolean;
}
export interface GitInitOpts extends GitRequestOpts {
  bare?: boolean;
  initialBranch?: string;
}
export interface GitRemoteAddOpts extends GitRequestOpts {
  fetch?: boolean;
  /** Changes the address of one that is there already. */
  overwrite?: boolean;
}
export interface GitCommitOpts extends GitRequestOpts {
  authorName?: string;
  authorEmail?: string;
  allowEmpty?: boolean;
}
export interface GitAddOpts extends GitRequestOpts {
  files?: string[];
  all?: boolean;
}
export type GitResetMode = "soft" | "mixed" | "hard" | "merge" | "keep";
export interface GitResetOpts extends GitRequestOpts {
  mode?: GitResetMode;
  target?: string;
  paths?: string[];
}
export interface GitRestoreOpts extends GitRequestOpts {
  paths: string[];
  /** Unstages them. */
  staged?: boolean;
  /** Undoes the changes to them. This one unless staged is given. */
  worktree?: boolean;
  source?: string;
}
export interface GitDeleteBranchOpts extends GitRequestOpts {
  force?: boolean;
}
export interface GitPullOpts extends GitRequestOpts, Login {
  remote?: string;
  branch?: string;
}
export interface GitPushOpts extends GitPullOpts {
  /** With a remote, the branch follows it from then on. true unless given. */
  setUpstream?: boolean;
}
export type GitConfigScope = "global" | "local" | "system";
export interface GitConfigOpts extends GitRequestOpts {
  scope?: GitConfigScope;
  /** The repository, for scope local. */
  path?: string;
}
export interface GitDangerouslyAuthenticateOpts extends GitRequestOpts {
  username: string;
  password: string;
  /** github.com unless given. */
  host?: string;
  protocol?: string;
}

export type GitStatusLabel = "conflict" | "renamed" | "copied" | "deleted" | "added" | "modified" | "typechange" | "untracked" | "unknown";
export interface GitFileStatus {
  name: string;
  status: GitStatusLabel;
  indexStatus: string;
  workingTreeStatus: string;
  staged: boolean;
  renamedFrom?: string;
}
export interface GitStatus {
  currentBranch?: string;
  upstream?: string;
  ahead: number;
  behind: number;
  detached: boolean;
  fileStatus: GitFileStatus[];
  isClean: boolean;
  hasChanges: boolean;
  hasStaged: boolean;
  hasUntracked: boolean;
  hasConflicts: boolean;
  totalCount: number;
  stagedCount: number;
  unstagedCount: number;
  untrackedCount: number;
  conflictCount: number;
}
export interface GitBranches {
  branches: string[];
  currentBranch?: string;
}

// -- reading git's answers ------------------------------------------------------

const LABELS: [string, GitStatusLabel][] = [["U", "conflict"], ["R", "renamed"], ["C", "copied"], ["D", "deleted"], ["A", "added"], ["M", "modified"], ["T", "typechange"], ["?", "untracked"]];
const ESCAPES: Record<string, string> = { a: "\x07", b: "\b", f: "\f", n: "\n", r: "\r", t: "\t", v: "\v" };
// Two status letters, the name, and for a rename the new name. Git quotes a name with a plain space in it, not one
// with another kind of space, such as U+3000.
const CHANGE = /^(.)(.) ("(?:[^"\\]|\\.)*"|[^ ]+)(?: -> ("(?:[^"\\]|\\.)*"|[^ ]+))?$/;

function fileName(text: string): string {
  if (!text.startsWith('"')) return text;
  return text.slice(1, -1).replace(/\\([0-7]{3}|.)/g, (_, c: string) => (c.length === 3 ? String.fromCharCode(parseInt(c, 8)) : (ESCAPES[c] ?? c)));
}

function fileStatus(line: string): GitFileStatus[] {
  const m = CHANGE.exec(line);
  if (!m) return [];
  const [, index, tree, name, renamed] = m;
  // AA and DD: both sides added it, or both deleted it.
  const status = /^(AA|DD)$/.test(index + tree) ? "conflict" : (LABELS.find(([letter]) => letter === index || letter === tree)?.[1] ?? "unknown");
  return [{ name: fileName(renamed ?? name), status, indexStatus: index, workingTreeStatus: tree, staged: index !== " " && index !== "?" && status !== "conflict", renamedFrom: renamed && fileName(name) }];
}

/** `git status --porcelain=1 -b` as a GitStatus. */
export function gitStatus(output: string): GitStatus {
  const [first, ...rest] = output.split("\n");
  const [where, distance = ""] = first.slice(3).split(" [");
  const head = where.replace(/^(No commits yet|Initial commit) on /, "");
  const detached = head.startsWith("HEAD (");
  const [branch, upstream] = detached ? [] : head.split("...");
  const steps = (word: string) => Number(new RegExp(`${word} (\\d+)`).exec(distance)?.[1] ?? 0);
  const files = rest.flatMap(fileStatus);
  const count = (is: (f: GitFileStatus) => boolean) => files.filter(is).length;
  const [stagedCount, untrackedCount, conflictCount] = [count((f) => f.staged), count((f) => f.status === "untracked"), count((f) => f.status === "conflict")];
  return {
    currentBranch: branch || undefined,
    upstream: upstream || undefined,
    ahead: steps("ahead"),
    behind: steps("behind"),
    detached,
    fileStatus: files,
    isClean: !files.length,
    hasChanges: files.length > 0,
    hasStaged: stagedCount > 0,
    hasUntracked: untrackedCount > 0,
    hasConflicts: conflictCount > 0,
    totalCount: files.length,
    stagedCount,
    unstagedCount: files.length - stagedCount,
    untrackedCount,
    conflictCount,
  };
}

type Remote = "clone" | "fetch" | "push" | "pull";

const AUTH = /authentication failed|terminal prompts disabled|could not read (username|password)|invalid username or password|access denied|permission denied( \(|, please)|not authorized|returned error: 40[13]/i;
const UPSTREAM = /no upstream|no tracking information|set the remote as upstream|specify which branch you want to merge with/i;
const NO_UPSTREAM: Partial<Record<Remote, string>> = {
  push: "The branch has no upstream. Give push() a remote and a branch: setUpstream: true, the default, remembers them.",
  pull: "The branch has no upstream. Give pull() a remote and a branch, or push once with setUpstream: true.",
};

function explain(e: unknown, action: Remote, asked: boolean): unknown {
  if (!(e instanceof CommandExitError)) return e;
  const said = `${e.stderr}\n${e.stdout}`;
  if (AUTH.test(said)) return new GitAuthError(`git ${action}: the server ${asked ? "refused the user name and password it was given" : "needs a user name and a password or token"}.\n${e.stderr}`);
  const upstream = NO_UPSTREAM[action];
  return upstream && UPSTREAM.test(said) ? new GitUpstreamError(upstream) : e;
}

// -- commands -------------------------------------------------------------------

type Env = Record<string, string>;
/** Part of a command that is already safe to put in it. */
type Raw = { raw: string };
type Arg = string | Raw;

// What git asks for a user name and password. It reads them from the environment.
const ASK = '!f() { test "$1" = get && printf "username=%s\\npassword=%s\\n" "$QR_GIT_USER" "$QR_GIT_PASSWORD"; }; f';

/** Quoted only where the shell needs it: an approval rule about "git push" has to see those words. */
const word = (s: string) => (/^[\w@%+=:,./-]+$/.test(s) ? s : q(s));
const git = (path: string | undefined, ...args: Arg[]) => ["git", ...(path ? ["-C", word(path)] : []), ...args.map((a) => (typeof a === "string" ? word(a) : a.raw))].join(" ");
/** Quoted for a shell, in the form the approval rules read as one word ('\'' ends it for them). */
const q = (s: string) => `'${s.replaceAll("'", `'"'"'`)}'`;

/** These arguments when there is a value for them. */
const when = (value: unknown, ...args: string[]) => (value ? args : []);

/** Takes the user name and password out of a web address, in the sandbox: your audit log keeps what a command prints. */
const NO_LOGIN = "sed -E 's#^([Hh][Tt][Tt][Pp][Ss]?://)[^/?]*@#\\1#'";
/** The same for the lines of `git remote -v`, where the @ stays to say that there was one. */
const NO_LOGINS = "sed -E 's#^([^[:space:]]+[[:space:]]+[Hh][Tt][Tt][Pp][Ss]?://)[^/?[:space:]]*@#\\1@#'";

/** A name for git's command line. Git would read one that starts with a dash as an option. */
function nameOf<T extends string | undefined>(what: string, value: T): T {
  if (value?.startsWith("-")) throw new InvalidArgumentError(`A ${what} can't start with a dash: ${value}`);
  return value;
}

/** A branch to push or pull. Git would read "a:b" as another branch there, ":a" as delete a, and "+a" as force. */
function oneBranch(branch: string | undefined): void {
  if (branch && (branch.includes(":") || branch.startsWith("+"))) throw new InvalidArgumentError(`Give one branch's name, with no : in it and no + in front: ${branch}`);
  nameOf("branch", branch);
}

const isWeb = (url: string) => /^https?:\/\//i.test(url);

/** An address without its user name and password, and those two. */
function split(url: string): { clean: string; username?: string; password?: string } {
  const m = /^(https?:\/\/)([^/?#]*)@(.*)$/i.exec(url);
  if (!m) return { clean: url };
  const colon = m[2].indexOf(":");
  const [username, password] = colon < 0 ? [m[2], ""] : [m[2].slice(0, colon), m[2].slice(colon + 1)];
  return { clean: m[1] + m[3], username: decodeURIComponent(username), password: decodeURIComponent(password) };
}

/** The git options and environment that answer with this user name and password, to this address's host only. */
function login(url: string, { username, password = "" }: Login): { args: Arg[]; envs: Env } {
  if (password && !username) throw new InvalidArgumentError("A password or token needs a username too");
  if (!username) return { args: [], envs: {} };
  if (/[\r\n\0]/.test(username + password)) throw new InvalidArgumentError("A username or password can't have a line break in it");
  if (!isWeb(url)) throw new InvalidArgumentError("A username and password work with an http(s) address only");
  const helper = `credential.${/^[^/]+\/\/[^/?#]*/.exec(url)![0]}.helper`;
  // The empty one drops the helpers set before, so none of them saves what this one answers.
  return { args: ["-c", `${helper}=`, "-c", `${helper}=${ASK}`], envs: { QR_GIT_USER: username, QR_GIT_PASSWORD: password } };
}

const URL_FROM_ENV: Raw = { raw: '"$QR_GIT_URL"' };

function scoped({ scope = "global", path }: GitConfigOpts): { where: string; repo?: string } {
  if (!["global", "local", "system"].includes(scope)) throw new InvalidArgumentError("scope is global, local or system");
  if (scope === "local" && !path) throw new InvalidArgumentError("scope local needs the repository's path");
  return { where: `--${scope}`, repo: scope === "local" ? path : undefined };
}

/** Git in the sandbox: sandbox.git. E2B is dropping its own; commands.run("git ...") does the same. */
export class Git {
  constructor(private commands: Commands) {}

  private run(cmd: string, { envs, user, cwd, timeoutMs, requestTimeoutMs }: GitRequestOpts = {}): Promise<CommandResult> {
    return this.commands.run(cmd, { envs: { GIT_TERMINAL_PROMPT: "0", ...envs }, user, cwd, timeoutMs, requestTimeoutMs });
  }

  /** A command that talks to a git server. */
  private async remote(action: Remote, cmd: string, asked: boolean, envs: Env, opts: GitRequestOpts): Promise<CommandResult> {
    try {
      return await this.run(cmd, { ...opts, timeoutMs: opts.timeoutMs ?? 0, envs: { ...opts.envs, ...envs } });
    } catch (e) {
      throw explain(e, action, asked);
    }
  }

  async clone(url: string, opts: GitCloneOpts = {}): Promise<CommandResult> {
    const { clean, ...inUrl } = split(url);
    const who = { username: opts.username || inUrl.username, password: opts.password || inUrl.password };
    const { args, envs } = login(clean, who);
    const { path, branch, depth } = opts;
    let cmd = git(undefined, ...args, "clone", ...when(branch, "--branch", branch!, "--single-branch"), ...when(depth, "--depth", String(depth)), "--", clean, ...when(path, path!));
    if (opts.dangerouslyStoreCredentials && who.username) {
      const folder = path ?? clean.replace(/\/+$/, "").split("/").pop()!.replace(/\.git$/, "");
      envs.QR_GIT_URL = clean.replace("//", () => `//${encodeURIComponent(who.username!)}:${encodeURIComponent(who.password ?? "")}@`);
      cmd += ` && ${git(folder, "remote", "set-url", "origin", URL_FROM_ENV)}`;
    }
    return this.remote("clone", cmd, !!who.username, envs, opts);
  }

  async init(path: string, opts: GitInitOpts = {}): Promise<CommandResult> {
    return this.run(git(undefined, "init", ...when(opts.initialBranch, "--initial-branch", opts.initialBranch!), ...when(opts.bare, "--bare"), nameOf("path", path)), opts);
  }

  async remoteAdd(path: string, name: string, url: string, opts: GitRemoteAddOpts = {}): Promise<CommandResult> {
    if (!name || !url) throw new InvalidArgumentError("remoteAdd needs a name and an address");
    nameOf("remote", name);
    nameOf("remote's address", url);
    const secret = split(url).username !== undefined;
    const at = secret ? URL_FROM_ENV : url;
    let cmd = git(path, "remote", "add", name, at);
    if (opts.overwrite) cmd = `{ ${git(path, "remote", "get-url", name)} >/dev/null 2>&1 && ${git(path, "remote", "set-url", name, at)} || ${cmd}; }`;
    if (opts.fetch) cmd += ` && ${git(path, "fetch", name)}`;
    return this.remote("fetch", cmd, secret, secret ? { QR_GIT_URL: url } : {}, opts.fetch ? opts : { timeoutMs: 60_000, ...opts });
  }

  /** A remote's address, without a user name and password saved in an http(s) one, or undefined when there is no such remote. */
  async remoteGet(path: string, name: string, opts?: GitRequestOpts): Promise<string | undefined> {
    if (!name) throw new InvalidArgumentError("remoteGet needs the remote's name");
    return (await this.run(`${git(path, "remote", "get-url", nameOf("remote", name))} | ${NO_LOGIN}`, opts)).stdout.trim() || undefined;
  }

  async status(path: string, opts?: GitRequestOpts): Promise<GitStatus> {
    return gitStatus((await this.run(git(path, "-c", "core.quotePath=false", "status", "--porcelain=1", "-b"), opts)).stdout);
  }

  async branches(path: string, opts?: GitRequestOpts): Promise<GitBranches> {
    const { stdout } = await this.run(git(path, "for-each-ref", "--format=%(refname:lstrip=2)\t%(HEAD)", "refs/heads"), opts);
    const rows = stdout.split("\n").filter(Boolean).map((r) => r.split("\t"));
    return { branches: rows.map((r) => r[0]), currentBranch: rows.find((r) => r[1] === "*")?.[0] };
  }

  /** Makes a branch and switches to it. */
  async createBranch(path: string, branch: string, opts?: GitRequestOpts): Promise<CommandResult> {
    return this.run(git(path, "checkout", "-b", nameOf("branch", branch)), opts);
  }

  async checkoutBranch(path: string, branch: string, opts?: GitRequestOpts): Promise<CommandResult> {
    return this.run(git(path, "checkout", nameOf("branch", branch)), opts);
  }

  async deleteBranch(path: string, branch: string, opts: GitDeleteBranchOpts = {}): Promise<CommandResult> {
    return this.run(git(path, "branch", opts.force ? "-D" : "-d", nameOf("branch", branch)), opts);
  }

  /** Stages these files, or everything. */
  async add(path: string, opts: GitAddOpts = {}): Promise<CommandResult> {
    const { files = [], all = true } = opts;
    return this.run(git(path, "add", ...(files.length ? ["--", ...files] : [all ? "-A" : "."])), opts);
  }

  async commit(path: string, message: string, opts: GitCommitOpts = {}): Promise<CommandResult> {
    const { authorName, authorEmail, allowEmpty } = opts;
    const who = [...when(authorName, "-c", `user.name=${authorName}`), ...when(authorEmail, "-c", `user.email=${authorEmail}`)];
    return this.run(git(path, ...who, "commit", "-m", message, ...when(allowEmpty, "--allow-empty")), opts);
  }

  async reset(path: string, opts: GitResetOpts = {}): Promise<CommandResult> {
    const { mode, target, paths = [] } = opts;
    if (mode && !["soft", "mixed", "hard", "merge", "keep"].includes(mode)) throw new InvalidArgumentError("mode is soft, mixed, hard, merge or keep");
    return this.run(git(path, "reset", ...when(mode, `--${mode}`), ...when(target, nameOf("target", target)!), ...when(paths.length, "--", ...paths)), opts);
  }

  /** Undoes changes to files, or with staged: true unstages them. */
  async restore(path: string, opts: GitRestoreOpts): Promise<CommandResult> {
    const { paths, staged, worktree = !staged, source } = opts;
    if (!paths?.length || !(staged || worktree)) throw new InvalidArgumentError("restore needs at least one path, and staged or worktree");
    return this.run(git(path, "restore", ...when(worktree, "--worktree"), ...when(staged, "--staged"), ...when(source, "--source", source!), "--", ...paths), opts);
  }

  /** Pushes the branch, or the current one. */
  async push(path: string, opts: GitPushOpts = {}): Promise<CommandResult> {
    nameOf("remote", opts.remote);
    oneBranch(opts.branch);
    const to = await this.toRemote("push", path, opts);
    const remote = opts.remote ?? to.name ?? (opts.branch ? "origin" : undefined);
    const keep = remote && (opts.setUpstream ?? true);
    // Git won't guess the name a new branch gets there: HEAD is its own.
    const branch = opts.branch ?? (keep ? "HEAD" : undefined);
    return this.remote("push", to.first + git(path, ...to.args, "push", ...when(keep, "--set-upstream"), ...when(remote, remote!), ...when(branch, branch!)), !!opts.username, to.envs, opts);
  }

  async pull(path: string, opts: GitPullOpts = {}): Promise<CommandResult> {
    nameOf("remote", opts.remote);
    oneBranch(opts.branch);
    const to = await this.toRemote("fetch", path, opts);
    const { branch } = opts;
    const remote = opts.remote ?? (branch ? (to.name ?? "origin") : undefined);
    return this.remote("pull", to.first + git(path, ...to.args, "pull", ...when(remote, remote!), ...when(branch, branch!)), !!opts.username, to.envs, opts);
  }

  /** What to run before a push or pull and what to add to it, so the remote gets this user name and password, and the remote's name. */
  private async toRemote(way: "push" | "fetch", path: string, opts: GitPullOpts): Promise<{ first: string; args: Arg[]; envs: Env; name?: string }> {
    if (!opts.username && !opts.password) return { first: "", args: [], envs: {} };
    const listed = `all="$(${git(path, "remote", "-v")})" && printf '%s\\n' "$all" | ${NO_LOGINS}`;
    const rows = (await this.run(listed, opts)).stdout.split("\n").map((r) => r.split(/\s+/));
    const found = rows.filter((r) => r[2] === `(${way})` && (!opts.remote || r[0] === opts.remote));
    // A remote with several push addresses has a line for each. The first is the one get-url gives below.
    if (new Set(found.map((r) => r[0])).size !== 1) throw new InvalidArgumentError(opts.remote ? `There is no remote ${opts.remote}` : `Name the remote: this repository has ${new Set(found.map((r) => r[0])).size}`);
    const [[name, url]] = found;
    const { clean } = split(url);
    const { args, envs } = login(clean, opts);
    let first = "";
    if (clean !== url) {
      // One saved in the address would be used before ours. The sandbox reads it, so no command or output has it.
      const saved = git(path, "remote", "get-url", ...when(way === "push", "--push"), name);
      // Read before, not inside the push: a rule that holds `git ... push` has to know it for one.
      first = `QR_GIT_SAVED="$(${saved})" && `;
      args.push("-c", { raw: `${q(`url.${clean}.insteadOf=`)}"$QR_GIT_SAVED"` });
    }
    return { first, args, envs, name };
  }

  async setConfig(key: string, value: string, opts: GitConfigOpts = {}): Promise<CommandResult> {
    if (!key) throw new InvalidArgumentError("setConfig needs a key");
    const { where, repo } = scoped(opts);
    return this.run(git(repo, "config", where, nameOf("key", key), value), opts);
  }

  /** The value, or undefined when it isn't set. */
  async getConfig(key: string, opts: GitConfigOpts = {}): Promise<string | undefined> {
    if (!key) throw new InvalidArgumentError("getConfig needs a key");
    const { where, repo } = scoped(opts);
    return (await this.run(`${git(repo, "config", where, "--get", nameOf("key", key))} || true`, opts)).stdout.trim() || undefined;
  }

  /**
   * Saves a user name and password for every git command in the sandbox. They are kept in plain text in
   * ~/.git-credentials: use a short-lived token, or give clone, push and pull theirs instead.
   */
  async dangerouslyAuthenticate(opts: GitDangerouslyAuthenticateOpts): Promise<CommandResult> {
    const { host = "github.com", protocol = "https" } = opts;
    if (!opts.username || !opts.password) throw new InvalidArgumentError("dangerouslyAuthenticate needs a username and a password");
    const { envs } = login(`${protocol}://${host}`, opts);
    const save = git(undefined, "config", "--global", "credential.helper", "store");
    const told = "printf 'protocol=%s\\nhost=%s\\nusername=%s\\npassword=%s\\n\\n'";
    return this.run(`${save} && ${told} ${q(protocol)} ${q(host)} "$QR_GIT_USER" "$QR_GIT_PASSWORD" | git credential approve`, { ...opts, envs: { ...opts.envs, ...envs } });
  }

  /** The name and email commits are made with. */
  async configureUser(name: string, email: string, opts: GitConfigOpts = {}): Promise<CommandResult> {
    if (!name || !email) throw new InvalidArgumentError("configureUser needs a name and an email");
    const { where, repo } = scoped(opts);
    return this.run(`${git(repo, "config", where, "user.name", name)} && ${git(repo, "config", where, "user.email", email)}`, opts);
  }
}
