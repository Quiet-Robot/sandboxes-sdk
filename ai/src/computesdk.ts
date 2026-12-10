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
import { type CreateOptions, type OfficialTemplate, Sandbox, Sandboxes } from "@quietrobot/sandboxes";

export interface QuietRobotConfig {
  apiKey?: string;
  baseUrl?: string;
  /**
   * Defaults for every sandbox: CPU class, size, template, egress, region, secrets...
   * `compute.sandbox.create()` options of the same name win over these: `cpuClass`,
   * `region`, `cpus`, `memoryMb`, `diskGb`, `durable` and `ephemeral`. A sandbox is
   * ephemeral unless `durable: true` (or `ephemeral: false`) asks for a saved one.
   */
  create?: CreateOptions;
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
  "base", "minimal", "code-interpreter", "browser", "desktop", "coding-agent", "fullstack-js", "go", "rust", "postgres",
  "github-runner", "agent-frameworks", "documents", "browser-agent", "mcp-toolbox", "reverse-engineering", "ubuntu", "docker",
]);

/** Whether these options ask for a saved sandbox: `durable` says so, else `ephemeral` says the opposite. */
const wantsSaved = (c?: { durable?: unknown; ephemeral?: unknown }) =>
  typeof c?.durable === "boolean" ? c.durable : typeof c?.ephemeral === "boolean" ? !c.ephemeral : undefined;

const STATUS: Record<string, "running" | "stopped" | "error"> = { running: "running", starting: "running", error: "error" };

type RunOpts = { cwd?: string; env?: Record<string, string>; timeout?: number; background?: boolean; onStdout?: (d: string) => void; onStderr?: (d: string) => void };

async function runCommand(s: Sandbox, command: string, o: RunOpts = {}) {
  const t = Date.now();
  if (o.background) {
    await s.spawn(command, { cwd: o.cwd, env: o.env, timeoutMs: o.timeout ?? 0 });
    return { stdout: "", stderr: "", exitCode: 0, durationMs: Date.now() - t };
  }
  const e = await s.exec(command, { cwd: o.cwd, env: o.env, timeoutMs: o.timeout, onStdout: o.onStdout, onStderr: o.onStderr });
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
        const s = await client(config).create({
          ...config.create,
          durable: saved ? true : undefined,
          ephemeral: saved ? undefined : true,
          name: o.name,
          timeoutSec: o.timeout ? Math.max(10, Math.round(o.timeout / 1000)) : config.create?.timeoutSec,
          snapshotId: o.snapshotId ?? config.create?.snapshotId,
          template: OURS.has(o.templateId) ? o.templateId : config.create?.template,
          env: { ...config.create?.env, ...o.envs },
          metadata: { ...config.create?.metadata, ...o.metadata },
          cpuClass: o.cpuClass ?? config.create?.cpuClass,
          region: o.region ?? config.create?.region,
          cpus: o.cpus ?? o.cpu ?? o.vcpus ?? config.create?.cpus,
          memoryMb: o.memoryMb ?? o.memoryMiB ?? o.memory ?? config.create?.memoryMb,
          diskGb: o.diskGb ?? o.diskSizeGb ?? config.create?.diskGb,
        });
        return { instance: s, instanceId: s.id };
      },
      getById: async (config, id) => {
        try {
          const s = await client(config).get(id);
          return { instance: s, instanceId: s.id };
        } catch {
          return null;
        }
      },
      list: async (config) => {
        const rows = await client(config).list("running");
        return Promise.all(rows.map(async (r) => ({ instance: await client(config).get(r.id), instanceId: r.id })));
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
      extendLifetime: async (s, ms) => {
        const left = new Date(s.info.deadlineAt).getTime() - Date.now();
        await s.setTimeout(Math.max(10, Math.round((left + ms) / 1000)));
      },
      getInstance: (s) => s,
      filesystem: {
        readFile: async (s, path) => s.files.readText(path),
        writeFile: async (s, path, content) => {
          await s.files.write(path, content);
        },
        mkdir: async (s, path) => {
          await s.exec(`mkdir -p '${path.replace(/'/g, `'\\''`)}'`);
        },
        readdir: async (s, path) =>
          (await s.files.list(path)).entries.map((e) => ({
            name: e.name,
            type: e.type === "dir" || e.type === "directory" ? ("directory" as const) : ("file" as const),
            size: e.size,
            modified: e.modified ? new Date(e.modified) : undefined,
          })),
        exists: async (s, path) => (await s.exec(`test -e '${path.replace(/'/g, `'\\''`)}'`)).exitCode === 0,
        remove: async (s, path) => {
          await s.files.remove(path);
        },
      },
    },
  },
});
