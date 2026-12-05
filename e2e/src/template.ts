/** Builds the "e2e" template into an organization. */
import { Sandboxes, SandboxesError, type TemplateInfo } from "@quietrobot/sandboxes";
import { TEMPLATE_DOCKERFILE, TEMPLATE_NAME } from "./dockerfile.js";

/**
 * Builds (or rebuilds) the e2e template in the API key's organization and
 * waits for it. A template of the same name is rebuilt from this package's
 * Dockerfile, so upgrading the package and running this again updates it.
 */
export async function buildTemplate(
  opts: { apiKey?: string; baseUrl?: string; name?: string; timeoutMs?: number; log?: (line: string) => void } = {},
): Promise<TemplateInfo> {
  const client = new Sandboxes({ apiKey: opts.apiKey, baseUrl: opts.baseUrl });
  const name = opts.name ?? TEMPLATE_NAME;
  const log = opts.log ?? (() => {});
  const existing = await client.template(name).catch((e) => {
    if (e instanceof SandboxesError && e.status === 404) return null;
    throw e;
  });
  let templateId: string;
  let buildId: string | undefined;
  if (!existing) {
    log(`Building template ${name}...`);
    const t = await client.createTemplate({ name, dockerfile: TEMPLATE_DOCKERFILE, description: DESCRIPTION, wait: false });
    templateId = t.id;
    buildId = (t as { latestBuild?: { id?: string } }).latestBuild?.id ?? (await client.template(t.id)).builds?.[0]?.id;
  } else {
    // A template keeps serving its last good image while a rebuild runs, so wait on the build itself.
    log(`Rebuilding template ${name} (${existing.id})...`);
    templateId = existing.id;
    // The API answers { build, warnings }; SDKs before 0.2.2 typed it as the build itself.
    const r = (await client.rebuildTemplate(existing.id, TEMPLATE_DOCKERFILE)) as { build?: { id: string }; id?: string };
    buildId = r.build?.id ?? r.id;
  }
  if (!buildId) return client.waitForTemplate(templateId, opts.timeoutMs);
  const deadline = Date.now() + (opts.timeoutMs ?? 30 * 60_000);
  for (;;) {
    const b = await client.templateBuild(buildId);
    if (b.status === "ready") return client.template(templateId);
    if (b.status === "failed" || b.status === "cancelled") {
      const tail = (b.log ?? "").trim().split("\n").slice(-40).join("\n");
      throw new SandboxesError(422, "build_failed", `${b.error ?? `Template ${name} failed to build`}${tail ? `\n${tail}` : ""}`);
    }
    if (Date.now() > deadline) throw new SandboxesError(408, "build_timeout", `Template ${name} is still building`);
    await new Promise((r) => setTimeout(r, 5000));
  }
}

const DESCRIPTION = "e2e and @e2e-dev/web on the browser template, with qr-cdp for @quietrobot/e2e";
