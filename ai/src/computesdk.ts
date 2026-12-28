/**
 * A ComputeSDK provider, so code written for ComputeSDK runs on Quiet Robot
 * Sandboxes.
 *
 *   import { createCompute } from "computesdk";
 *   import { quietrobot } from "@quietrobot/sandboxes-ai/computesdk";
 *   const compute = createCompute({ provider: quietrobot({ apiKey: process.env.QR_API_KEY }) });
 *   const sbx = await compute.sandbox.create();
 *   const r = await sbx.runCommand("echo hi");
 */
import { defineProvider } from "computesdk";
import { type CreateOptions, type Execution, type OfficialTemplate, Sandbox, Sandboxes, type SnapshotInfo, type VolumeInfo } from "@quietrobot/sandboxes";

export interface QuietRobotConfig {
  apiKey?: string;
  baseUrl?: string;
  /**
   * Defaults for every sandbox: CPU class, size, template, egress, region, secrets...
   * `compute.sandbox.create()` options of the same name win over these: `cpuClass`,
   * `region`, `cpus`, `memoryMb`, `diskGb`, `volumes`, `durable` and `ephemeral`. A sandbox is
   * ephemeral unless `durable: true` (or `ephemeral: false`) asks for a saved one.
   */
  create?: CreateOptions;
  /**
   * What happens to a command one of the organization's approval rules holds for a person (a new
   * organization's rules hold `sudo` and `rm -rf`, among others). By default it fails at once and says which
   * rule held it, because code written for ComputeSDK expects a command to run or fail within its timeout.
   * `true` waits for the person instead, up to 30 minutes.
   */
  waitForApproval?: boolean;
}

const clients = new WeakMap<object, Sandboxes>();
const client = (c: QuietRobotConfig) => {
  let x = clients.get(c);
  if (!x) clients.set(c, (x = new Sandboxes({ apiKey: c.apiKey, baseUrl: c.baseUrl })));
  return x;
};

/**
 * Our templates. A `templateId` that names one is used; any other (another provider's id, passed to
 * every provider alike) is left to `create.template`, which is also where a template you built goes.
 */
const OURS: ReadonlySet<unknown> = new Set<OfficialTemplate | "docker">([
  "base", "minimal", "code-interpreter", "browser", "desktop", "coding-agent", "t3-code", "postgres",
  "github-runner", "browser-agent", "ubuntu", "docker",
]);

/**
 * Templates of ours archived on 2026-12-24. One is still sent, so the API answers with what to use
 * instead (`template_archived`) and a create never starts another template without saying so.
 */
const ARCHIVED: ReadonlySet<unknown> = new Set(["fullstack-js", "rust", "agent-frameworks", "documents"]);

/**
 * Images we have as a template, by their name on Docker Hub. `image` is used only when it names one of
 * these: we start templates, not any image, and a create that got another base than it asked for would
 * be worse than one that says so.
 */
const IMAGES: ReadonlyMap<unknown, OfficialTemplate> = new Map([["ubuntu:24.04", "ubuntu"]]);

/** The home folder: what a snapshot keeps, and where a volume goes. */
const HOME = "/home/sandbox";

type Mount = { volume?: string | { id?: string; name?: string }; mountPath?: string; readOnly?: boolean };

/**
 * ComputeSDK's volume mounts as ours. A volume is named by its id (vol_...) or its name, and goes in a
 * folder of the home folder: the API refuses a path outside it, in words that say so.
 */
function mounts(v: unknown): CreateOptions["volumes"] {
  if (!Array.isArray(v) || !v.length) return undefined;
  return (v as Mount[]).map((m) => {
    // In words ComputeSDK doesn't read as "the volume is still settling", which it would retry for minutes.
    if (m.readOnly) throw new Error("A Quiet Robot volume can't be read-only");
    const ref = typeof m.volume === "string" ? m.volume : (m.volume?.id ?? m.volume?.name);
    if (!ref || !m.mountPath) throw new Error("Each volume needs an id or a name, and a mountPath in /home/sandbox");
    return ref.startsWith("vol_") ? { id: ref, path: m.mountPath } : { name: ref, path: m.mountPath };
  });
}

/** A sandbox in one of these states holds its volumes; one that is stopping lets go once they are saved. */
const HOLDS: ReadonlySet<string> = new Set(["starting", "running", "pausing", "paused", "archived"]);

/** Whether a sandbox that is staying holds one of these volumes, as opposed to one being saved as its sandbox stops. */
async function held(c: Sandboxes, volumes: NonNullable<CreateOptions["volumes"]>) {
  for (const v of volumes) {
    try {
      const by = (await c.volumes.get((v.id ?? v.name)!)).attachedTo;
      if (typeof by === "string" && HOLDS.has((await c.get(by)).info.status)) return true;
    } catch {
      // The volume or its sandbox is gone by now: nothing holds it.
    }
  }
  return false;
}

const snapshotOf = (s: SnapshotInfo) => ({
  id: s.id,
  provider: "quietrobot",
  createdAt: new Date(s.createdAt),
  metadata: { name: s.name, sizeBytes: s.sizeBytes, sourceSandboxId: s.sourceSandboxId },
});

const volumeOf = (v: VolumeInfo) => ({ id: v.id, name: v.name, sizeBytes: v.sizeBytes, createdAt: v.createdAt });

/** Whether an error is the API saying the thing isn't there. */
const notFound = (e: unknown) => (e as { status?: number })?.status === 404;

/** Whether these options ask for a saved sandbox: `durable` says so, else `ephemeral` says the opposite. */
const wantsSaved = (c?: { durable?: unknown; ephemeral?: unknown }) =>
  typeof c?.durable === "boolean" ? c.durable : typeof c?.ephemeral === "boolean" ? !c.ephemeral : undefined;

const STATUS: Record<string, "running" | "stopped" | "error"> = { running: "running", starting: "running", error: "error" };

/** Whether a sandbox's commands wait for a person when a rule holds them: its provider's `waitForApproval`. */
const waits = new WeakMap<Sandbox, boolean>();
const known = (config: QuietRobotConfig, s: Sandbox) => {
  waits.set(s, config.waitForApproval === true);
  return { instance: s, instanceId: s.id };
};

/** A command that was held and not waited for didn't run: say so, and say what to do, where exit code 1 would say nothing. */
function ran(e: Execution): Execution {
  if (e.status !== "pending_approval") return e;
  throw new Error(
    `The command didn't run: the organization's approval rule "${e.approval?.reason ?? "unknown"}" holds it for a person (${e.id}). ` +
      "Approve it on the dashboard, turn the rule off on the Policies page, or set waitForApproval: true on the provider to wait.",
  );
}

type RunOpts = { cwd?: string; env?: Record<string, string>; timeout?: number; background?: boolean; onStdout?: (d: string) => void; onStderr?: (d: string) => void };

async function runCommand(s: Sandbox, command: string, o: RunOpts = {}) {
  const t = Date.now();
  const waitForApproval = waits.get(s) ?? false;
  if (o.background) {
    ran((await s.spawn(command, { cwd: o.cwd, env: o.env, timeoutMs: o.timeout ?? 0, waitForApproval })).execution);
    return { stdout: "", stderr: "", exitCode: 0, durationMs: Date.now() - t };
  }
  const e = ran(await s.exec(command, { cwd: o.cwd, env: o.env, timeoutMs: o.timeout, onStdout: o.onStdout, onStderr: o.onStderr, waitForApproval }));
  return { stdout: e.stdout ?? "", stderr: e.stderr ?? "", exitCode: e.exitCode ?? (e.status === "completed" ? 0 : 1), durationMs: e.durationMs ?? Date.now() - t };
}

export const quietrobot = defineProvider<Sandbox, QuietRobotConfig>({
  name: "quietrobot",
  methods: {
    instances: {
      create: async (config, options = {}) => {
        const o = options as Record<string, any>;
        // In ComputeSDK a sandbox's `timeout` is its whole life: when the time is up it is gone. Ours are saved by
        // default, and a saved sandbox is paused at its time limit and woken by the next call. So a sandbox made
        // here is ephemeral unless it is asked to be saved (`durable: true` or `ephemeral: false`), by this create
        // first and by the provider's defaults otherwise. One of the two is sent, never both.
        const saved = wantsSaved(o) ?? wantsSaved(config.create) ?? false;
        const volumes = mounts(o.volumes) ?? config.create?.volumes;
        const snapshotId = o.snapshotId ?? config.create?.snapshotId;
        // A disk snapshot has its own template and region: the provider's defaults for them would be refused.
        const base = snapshotId?.startsWith("dsk_") ? { ...config.create, template: undefined, region: undefined } : config.create;
        const s = await client(config).create({
          ...config.create,
          durable: saved ? true : undefined,
          ephemeral: saved ? undefined : true,
          name: o.name,
          timeoutSec: o.timeout ? Math.max(10, Math.round(o.timeout / 1000)) : config.create?.timeoutSec,
          snapshotId,
          template: OURS.has(o.templateId) || ARCHIVED.has(o.templateId) ? o.templateId : (IMAGES.get(o.image) ?? base?.template),
          env: { ...config.create?.env, ...o.envs },
          metadata: { ...config.create?.metadata, ...o.metadata },
          cpuClass: o.cpuClass ?? config.create?.cpuClass,
          region: o.region ?? base?.region,
          cpus: o.cpus ?? o.cpu ?? o.vcpus ?? config.create?.cpus,
          memoryMb: o.memoryMb ?? o.memoryMiB ?? o.memory ?? config.create?.memoryMb,
          diskGb: o.diskGb ?? o.diskSizeGb ?? config.create?.diskGb,
          volumes,
        }).catch(async (e) => {
          // One sandbox holds a volume at a time. ComputeSDK tries a create again for a few minutes while a
          // volume is let go by a sandbox that is stopping; told that one that is staying holds it, it stops at once.
          if (volumes && e?.code === "volume_in_use" && (await held(client(config), volumes))) e.volumeHeld = true;
          throw e;
        });
        return known(config, s);
      },
      getById: async (config, id) => {
        try {
          return known(config, await client(config).get(id));
        } catch {
          return null;
        }
      },
      list: async (config) => {
        const rows = await client(config).list("running");
        return Promise.all(rows.map(async (r) => known(config, await client(config).get(r.id))));
      },
      // One call, where looking the sandbox up first made two. A sandbox that is already gone is not an error.
      destroy: async (config, id) => {
        const r = await client(config).destroyMany({ ids: [id] });
        const f = r.failed[0];
        if (f) throw new Error(`Sandbox ${id} couldn't be destroyed: ${f.message}`);
      },
      runCommand: (s, command, options) => runCommand(s, command, options),
      streamCommand: (s, command, options) => runCommand(s, command, options),
      getInfo: async (s) => {
        const i = await s.refresh();
        return {
          id: i.id,
          provider: "quietrobot",
          status: STATUS[i.status] ?? "stopped",
          createdAt: new Date(i.createdAt),
          timeout: Math.max(0, new Date(i.deadlineAt).getTime() - Date.now()),
          metadata: i.metadata,
        };
      },
      getUrl: async (s, { port, public: isPublic }) => (await s.ports.expose(port, isPublic === false ? "private" : "public")).url,
      pause: async (s) => {
        await s.pause();
      },
      resume: async (s) => {
        await s.resume();
      },
      pauseCapabilities: { memory: true },
      // ComputeSDK refuses, from 4.1.40, a provider that extends a lifetime and can't say when it ends.
      getExpiresAt: async (s: Sandbox) => {
        const { deadlineAt, noTimeLimit } = await s.refresh();
        return noTimeLimit ? null : new Date(deadlineAt);
      },
      extendLifetime: async (s, ms) => {
        const { deadlineAt, noTimeLimit } = await s.refresh();
        if (noTimeLimit) return;
        const left = Math.max(0, new Date(deadlineAt).getTime() - Date.now());
        await s.setTimeout(Math.max(10, Math.round((left + ms) / 1000)));
      },
      getInstance: (s) => s,
      filesystem: {
        readFile: async (s, path) => s.files.readText(path),
        writeFile: async (s, path, content) => {
          await s.files.write(path, content);
        },
        mkdir: async (s, path) => {
          await runCommand(s, `mkdir -p '${path.replace(/'/g, `'\\''`)}'`);
        },
        readdir: async (s, path) =>
          (await s.files.list(path)).entries.map((e) => ({
            name: e.name,
            type: e.type === "dir" || e.type === "directory" ? ("directory" as const) : ("file" as const),
            size: e.size,
            modified: e.modified ? new Date(e.modified) : undefined,
          })),
        exists: async (s, path) => (await runCommand(s, `test -e '${path.replace(/'/g, `'\\''`)}'`)).exitCode === 0,
        remove: async (s, path) => {
          await s.files.remove(path);
        },
      },
    },
    snapshot: {
      // A copy of the home folder. The sandbox keeps running, and the snapshot can be started from as soon
      // as this returns. One call: the sandbox isn't looked up first.
      create: async (config, id, options) =>
        snapshotOf(await client(config).request<SnapshotInfo>("POST", `/sandboxes/${encodeURIComponent(id)}/snapshots`, { name: options?.name })),
      list: async (config, options) => {
        const of = options?.instanceId ?? options?.sandboxId;
        // One saved with its memory can't be created from, only started (client.startSnapshot), so it isn't listed here.
        const rows = (await client(config).snapshots()).filter((s) => s.kind !== "memory" && (!of || s.sourceSandboxId === of));
        return (options?.limit ? rows.slice(0, options.limit) : rows).map(snapshotOf);
      },
      delete: async (config, id) => {
        await client(config).deleteSnapshot(id);
      },
      // What a snapshot keeps: the files under the home folder, and nothing outside it; no memory and no
      // running programs. Any number of sandboxes can start from one.
      capabilities: { scope: "volume", path: HOME, memory: false, destroysSource: false, source: "kept", fork: true, readiness: "immediate" },
    },
    // A volume is a folder kept between sandboxes: its files are put in a folder of the home folder when a
    // sandbox starts and saved when it stops, is paused or is destroyed. One running sandbox holds it at a time.
    volume: {
      create: async (config, options) => volumeOf(await client(config).volumes.create(options.name)),
      get: async (config, idOrName) => {
        try {
          return volumeOf(await client(config).volumes.get(idOrName));
        } catch (e) {
          if (notFound(e)) return null;
          throw e;
        }
      },
      list: async (config) => (await client(config).volumes.list()).map(volumeOf),
      delete: async (config, idOrName) => {
        await client(config).volumes.delete(idOrName);
      },
    },
  },
});
