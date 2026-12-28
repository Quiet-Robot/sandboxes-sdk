// MCP tools for Agent Browser automation, purchases, volumes, snapshots, and sandbox lifecycle.

import { type Sandbox } from "@quietrobot/sandboxes";
import { z } from "zod";
import { type McpToolContext, failure, json, text } from "./shared.js";

const itemsSchema = z
  .array(z.object({ name: z.string().max(200), quantity: z.number().int().min(1).optional(), priceCents: z.number().int().min(0).optional() }))
  .min(1)
  .max(50)
  .describe("What is in the cart");

const LIFECYCLE_ACTIONS = [
  ["pause_sandbox", "Pause a sandbox", "Freezes the sandbox (memory, files and processes kept); paused time isn't billed."],
  ["resume_sandbox", "Resume a sandbox", "Resumes a paused sandbox."],
  ["destroy_sandbox", "Destroy a sandbox", "Stops the sandbox for good and deletes its files, unless snapshotted. Its volumes are saved first; when they can't be, it isn't destroyed and the error says why. It answers status stopped; the record stays in list_sandboxes under stopped, and costs nothing."],
] as const;

type LifecycleActionName = (typeof LIFECYCLE_ACTIONS)[number][0];

function applyLifecycleAction(name: LifecycleActionName, s: Sandbox, discardVolumeChanges = false) {
  if (name === "pause_sandbox") return s.pause();
  if (name === "resume_sandbox") return s.resume();
  return s.destroy({ discardVolumeChanges });
}

function registerBrowserAuthTools(ctx: McpToolContext) {
  const { server, sandbox, sid } = ctx;
  server.registerTool(
    "fill_login",
    {
      title: "Sign in with a saved login",
      annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
      description:
        "Types a saved login's username, password and current two-step code into the sandbox's Quiet Robot Agent Browser and presses Enter, so you can sign in without ever seeing them. Open the site's sign-in page first: it types only into an https page of the login's own sites (wrong_site otherwise). Sites that ask for the username, the password and the code on separate pages need one call per page. list_browser_logins shows which logins have a password or two-step code saved.",
      inputSchema: {
        sandboxId: sid,
        login: z.string().describe("The saved login's name"),
        submit: z.boolean().optional().describe("Press Enter after the last field (default true). A site that asks in the browser's own box is only answered when this is true"),
      },
    },
    async (a) => json(await (await sandbox(a.sandboxId)).fillLogin(a.login, a.submit === undefined ? {} : { submit: a.submit })),
  );

  server.registerTool(
    "fill_card",
    {
      title: "Type a card into the checkout page",
      annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
      description:
        "Types a Privacy card's number, expiry and security code into the checkout page open in the sandbox's Quiet Robot Agent Browser, so you can pay without ever seeing the number. The saved Privacy key's spending rules decide first: a small card goes, a bigger one waits for a person (approval_required: send the same call again after they approve), an unlimited or too large one is refused. It types only into an https page (sites narrows it to given hosts) and shows the fields as dots. Open the payment step first (no_card_fields otherwise).",
      inputSchema: {
        sandboxId: sid,
        secret: z.string().describe("The saved Privacy key's name"),
        card: z.string().describe("The card's token"),
        sites: z.array(z.string()).optional().describe("Only type into a page on one of these hosts"),
        submit: z.boolean().optional().describe("Press Enter after the last field (default false)"),
      },
    },
    async (a) => json(await (await sandbox(a.sandboxId)).fillCard(a.secret, a.card, { ...(a.sites ? { sites: a.sites } : {}), ...(a.submit === undefined ? {} : { submit: a.submit }) })),
  );
}

function registerBrowserPageTools(ctx: McpToolContext) {
  const { server, sandbox, sid } = ctx;
  server.registerTool(
    "browser_look",
    {
      title: "Read the browser's page",
      annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: true },
      description:
        "Reads the page open in the sandbox's Quiet Robot Agent Browser as text: one numbered line for each thing you can act on (`[12] button \"Save\"`), headings, text, and a `*` on what is new since your last look. Password, card and code fields show only dots, and are blacked out in a screenshot. Use the numbers with browser_act. Ask for a screenshot only when the text isn't enough: it costs more to read. Safer and cheaper than raw DevTools access, which can reveal passwords, secrets and card details.",
      inputSchema: {
        sandboxId: sid,
        maxChars: z.number().int().min(200).max(200000).optional().describe("Size of the snapshot (default 3000)"),
        all: z.boolean().optional().describe("Mark nothing as new"),
        screenshot: z.boolean().optional().describe("Also send a picture of what is on the screen, for charts, maps and images"),
      },
    },
    async (a) => {
      const { screenshot, ...page } = await (await sandbox(a.sandboxId)).browserLook({ ...(a.maxChars ? { maxChars: a.maxChars } : {}), ...(a.all ? { all: true } : {}), ...(a.screenshot ? { screenshot: true } : {}) });
      const said = json(page);
      return screenshot ? { ...said, content: [...said.content, { type: "image" as const, data: screenshot.data, mimeType: screenshot.mimeType }] } : said;
    },
  );

  server.registerTool(
    "browser_act",
    {
      title: "Act on the browser's page",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description:
        "Does one thing on the page open in the sandbox's Quiet Robot Agent Browser, then answers a one-line result (navigated, page changed, no change) and the new page, so you rarely need browser_look in between. A click that opens a new tab goes on in that tab; back closes it. Actions: go (url), back, click (id), type (id, text), press (key), select (id, option), scroll (direction), wait (ms), dialog (accept, text: answers an alert, confirm or prompt box), hover (id), double_click (id), right_click (id), drag (id onto to), upload (id, path), save (the PDF or file the page is). ids are the numbers from browser_look. Typing into a password, card or code field is refused: use fill_login and fill_card, which never show you the value.",
      inputSchema: {
        sandboxId: sid,
        action: z.enum(["go", "back", "click", "type", "press", "select", "scroll", "wait", "dialog", "hover", "double_click", "right_click", "drag", "upload", "save"]),
        url: z.string().optional().describe("For go: an http or https address"),
        id: z.number().int().optional().describe("For the actions on an element: the number in front of a line of the page"),
        text: z.string().optional().describe("For type (a date field takes 2026-05-31, a time 18:30), and for dialog when a prompt box asks for text"),
        key: z.string().max(40).optional().describe("For press: Enter, Tab, Escape, Backspace, Delete, ArrowUp, ArrowDown, ArrowLeft, ArrowRight, Space, PageDown, PageUp, Home, End or one character, with Control+, Shift+, Alt+ or Meta+ in front to hold those (Control+a, Shift+Tab). Copy, cut and paste are refused"),
        option: z.string().optional().describe("For select: the option's text or value. Works on a site's own drop-downs too"),
        direction: z.enum(["up", "down"]).optional().describe("For scroll. On a long page the answer shows what is on the screen after it"),
        ms: z.number().int().min(0).max(30000).optional().describe("For wait"),
        path: z.string().max(1000).optional().describe("For upload: a file in the sandbox, like report.csv"),
        to: z.number().int().optional().describe("For drag: the number of the element to drop it on"),
        accept: z.boolean().optional().describe("For dialog: true presses OK, false presses Cancel"),
      },
    },
    async (a) => {
      const { sandboxId: _s, ...body } = a;
      // The API checks every field of the chosen action; the SDK type is for callers.
      return json(await (await sandbox(a.sandboxId)).browserAct(body as never));
    },
  );
}

function registerBrowserHelpTools(ctx: McpToolContext) {
  const { server, sandbox, sid } = ctx;
  server.registerTool(
    "ask_for_help",
    {
      title: "Ask a person for help with the browser",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
      description:
        "When the sandbox's Quiet Robot Agent Browser meets a CAPTCHA, a sign-in step or anything else only a person should do, ask for help instead of trying to get around it. The people who get approval emails are told; one opens the live view, takes control, does it, hands back and presses Done. Returns the request at once (status open); then call check_help with its id to wait. Asking again while one is open returns the open one. A request nobody answers expires after 30 minutes.",
      inputSchema: {
        sandboxId: sid,
        reason: z.enum(["captcha", "sign_in", "code", "other"]).optional().describe("What it's stuck on (default captcha)"),
        message: z.string().max(500).optional().describe("A short note for the person"),
        url: z.string().optional().describe("The page it's stuck on (the email shows only its host)"),
      },
    },
    async (a) => json(await (await sandbox(a.sandboxId)).askForHelp({ reason: a.reason, message: a.message, url: a.url, waitMs: 0 })),
  );

  server.registerTool(
    "check_help",
    {
      title: "Wait for a person's help",
      annotations: { readOnlyHint: true },
      description:
        "Waits up to 55 seconds for a person to finish a help request from ask_for_help, and returns it. status done: carry on (the page is past the check; read their note). open: call again. cancelled or expired: nobody helped, so stop or try another way.",
      inputSchema: { sandboxId: sid, helpId: z.string().describe("The id ask_for_help returned"), waitSeconds: z.number().int().min(0).max(55).optional().describe("Default 55") },
    },
    async (a) => json(await (await sandbox(a.sandboxId)).help(a.helpId, a.waitSeconds ?? 55)),
  );
}

function registerBrowserPurchaseTools(ctx: McpToolContext) {
  const { server, sandbox, sid } = ctx;
  server.registerTool(
    "request_purchase",
    {
      title: "Ask before buying something",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
      description:
        "Call this at a checkout BEFORE pressing Pay, with the cart and the total. The sandbox's budget answers at once: status approved (you may pay), pending (a person is deciding on the Approvals page, where they see the cart and your screenshot: call check_purchase to wait) or blocked (over the limit or a site you may not buy from: don't buy). With no budget set, every purchase asks. Only pay when status is approved, and pay no more than totalCents. Never put a card number anywhere in the request: it is refused. After paying, call purchase_receipt.",
      inputSchema: {
        sandboxId: sid,
        url: z.string().describe("The checkout page"),
        items: itemsSchema,
        totalCents: z.number().int().min(0).describe("The total you are about to pay, in cents (1999 is $19.99)"),
        currency: z.string().length(3).optional().describe("Default USD"),
        merchant: z.string().max(100).optional(),
        note: z.string().max(500).optional().describe("Why you are buying this"),
        screenshot: z.string().optional().describe("A base64 PNG, JPEG or WebP of the checkout page, up to about 500 KB"),
      },
    },
    async (a) => {
      const { sandboxId, ...rest } = a;
      return json(await (await sandbox(sandboxId)).requestPurchase({ ...rest, waitMs: 0 }));
    },
  );

  server.registerTool(
    "check_purchase",
    {
      title: "Wait for a person to decide a purchase",
      annotations: { readOnlyHint: true },
      description:
        "Waits up to 55 seconds for a person to approve or deny a purchase from request_purchase, and returns it. status approved: you may pay (within an hour, no more than totalCents). pending: call again. denied, blocked, cancelled or expired: don't buy.",
      inputSchema: { sandboxId: sid, purchaseId: z.string().describe("The id request_purchase returned"), waitSeconds: z.number().int().min(0).max(55).optional().describe("Default 55") },
    },
    async (a) => json(await (await sandbox(a.sandboxId)).purchase(a.purchaseId, a.waitSeconds ?? 55)),
  );

  server.registerTool(
    "purchase_receipt",
    {
      title: "Record what was bought",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
      description:
        "After checkout, record the order number, the total actually charged and the last four digits of the card (nothing more: never the number). Only an approved purchase takes a receipt, once. A total over what was approved is flagged and a person is emailed. If you decided not to buy after all, pass cancel true instead.",
      inputSchema: {
        sandboxId: sid,
        purchaseId: z.string(),
        totalCents: z.number().int().min(0).optional().describe("What was charged, in cents (required unless cancel)"),
        currency: z.string().length(3).optional(),
        orderId: z.string().max(120).optional(),
        last4: z.string().regex(/^\d{4}$/).optional(),
        confirmationUrl: z.string().optional(),
        note: z.string().max(500).optional(),
        cancel: z.boolean().optional().describe("Cancel the purchase instead of recording a receipt"),
      },
    },
    async (a) => {
      const sbx = await sandbox(a.sandboxId);
      if (a.cancel) return json(await sbx.cancelPurchase(a.purchaseId));
      if (a.totalCents === undefined) return failure(new Error("totalCents is what was charged, in cents"));
      const { sandboxId: _s, purchaseId, cancel: _c, ...receipt } = a;
      return json(await sbx.purchaseReceipt(purchaseId, { ...receipt, totalCents: a.totalCents }));
    },
  );
}

function registerBrowserPolicyAndIdentityTools(ctx: McpToolContext) {
  const { server, sandbox, sid } = ctx;
  server.registerTool(
    "browser_budget",
    {
      title: "See or tighten what the browser may buy",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
      description:
        "Shows what this sandbox's browser may buy and what it has spent. Pass any of limitCents, autoUnderCents, merchants or otherMerchants to set it: a key can only tighten a budget (a lower limit, a lower no-approval amount, fewer sites), so an agent can't raise its own. People loosen it on the dashboard.",
      inputSchema: {
        sandboxId: sid,
        limitCents: z.number().int().min(0).nullable().optional().describe("The most the session may spend in all"),
        autoUnderCents: z.number().int().min(0).nullable().optional().describe("Purchases at or under this need no approval"),
        merchants: z.array(z.string()).max(100).optional().describe("Sites it may buy from, such as shop.example.com"),
        otherMerchants: z.enum(["ask", "block"]).optional().describe("What any other site gets"),
      },
    },
    async (a) => {
      const { sandboxId, ...b } = a;
      const sbx = await sandbox(sandboxId);
      return json(Object.keys(b).length ? await sbx.setBrowserBudget(b) : await sbx.browserBudget());
    },
  );

  server.registerTool(
    "solve_captcha",
    {
      title: "Solve a CAPTCHA with your own solving account",
      annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
      description:
        "Asks the organization's own CAPTCHA-solving account (CapSolver or 2Captcha, set by an owner or admin on the dashboard) to solve one CAPTCHA the browser can't pass, and waits for the answer. The token comes once: put it in the page's response field. It is off unless an owner or admin turned it on, is refused on sign-in and payment pages and for a browser signed with Quiet Robot's agent identity, and each sandbox has a limit. When it is off or refused, use ask_for_help so a person does it.",
      inputSchema: {
        sandboxId: sid,
        kind: z.enum(["recaptcha_v2", "hcaptcha", "turnstile"]).describe("The kind of CAPTCHA"),
        siteKey: z.string().describe("The page's public site key"),
        url: z.string().describe("The address of the page that shows the CAPTCHA"),
      },
    },
    async (a) => json(await (await sandbox(a.sandboxId)).solveCaptcha({ kind: a.kind, siteKey: a.siteKey, url: a.url })),
  );

  server.registerTool(
    "browser_identity",
    {
      title: "Check the browser's identity is consistent",
      annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
      description:
        "Shows what the sandbox's browser presents (time zone, language, screen, mode) against where its traffic leaves, and whatever disagrees. Sites compare these, so a browser that says Berlin and arrives from Quebec reads as a script. Read only.",
      inputSchema: { sandboxId: sid },
    },
    async (a) => json(await (await sandbox(a.sandboxId)).browserIdentity()),
  );
}

function registerBrowserCatalogTools(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "list_browser_logins",
    {
      title: "List saved logins",
      description:
        "Lists the organization's saved logins for the Quiet Robot Agent Browser: websites a person has signed in to once. Pass a name as create_sandbox's browserLogin (with template browser-agent) and the browser starts signed in. People add and replace logins on the dashboard's Saved logins page; an agent can't read the passwords or cookies.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      const rows = await qr().browserLogins.list();
      return json({
        logins: rows.map((l) => ({ name: l.name, sites: l.sites, signedIn: l.signedIn, canFill: !!(l.vault?.hasPassword || l.vault?.hasTwoStep), savedAt: l.savedAt, lastUsedAt: l.lastUsedAt })),
        note: rows.some((l) => !l.signedIn) ? "Logins with signedIn false have never been saved: a person needs to sign in on the Saved logins page first" : undefined,
      });
    },
  );

  server.registerTool(
    "list_browser_proxies",
    {
      title: "List browser proxies",
      description:
        "Lists the organization's browser proxies: ways out for the Quiet Robot Agent Browser's traffic, like the team's own proxy or one in another country. Pass a name as create_sandbox's browser.proxy. People add them on the dashboard's Browser proxies page; their addresses and passwords are never shown.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      const rows = await qr().browserProxies.list();
      return json({ proxies: rows.map((p) => ({ name: p.name, country: p.country, lastUsedAt: p.lastUsedAt })) });
    },
  );
}

function registerVolumeTools(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "list_volumes",
    {
      title: "List volumes",
      description:
        "Lists the organization's volumes: folders kept between sandboxes. mode exclusive is saved as an archive and held by one sandbox at a time; mode shared is a live folder many sandboxes mount at once (when offered). Attach one with create_sandbox's volumes.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => {
      const vols = await qr().volumes.list();
      return json({ volumes: vols, total: vols.length });
    },
  );

  server.registerTool(
    "create_volume",
    {
      title: "Make a volume",
      description:
        "Makes an empty volume. mode exclusive (default) is held by one sandbox at a time. mode shared is a live folder many sandboxes mount at once; refused while shared volumes aren't offered. durability (shared only): peer (default: a write survives the loss of a machine) or local (faster, but the last few seconds of writes can be lost if the machine fails).",
      annotations: { readOnlyHint: false, destructiveHint: false },
      inputSchema: {
        name: z.string().describe("1 to 63 letters, digits, dots, dashes or underscores"),
        mode: z.enum(["exclusive", "shared"]).optional(),
        durability: z.enum(["peer", "local"]).optional().describe("Shared volumes only"),
      },
    },
    async (a) => json(await qr().volumes.create(a.name, { mode: a.mode, durability: a.durability })),
  );
}

function registerSnapshotTools(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "list_snapshots",
    {
      title: "List snapshots",
      description:
        "Lists the organization's saved snapshots, newest first, with their size and the sandbox each came from. kind says what each holds: manual the files, memory the running sandbox with its memory, disk the whole disk. Snapshots outlive their sandbox, so clean up the ones you no longer need with delete_snapshot.",
      inputSchema: {
        sandboxId: z.string().optional().describe("Only snapshots taken from this sandbox"),
        limit: z.number().int().min(1).max(100).optional().describe("Default 20"),
      },
      annotations: { readOnlyHint: true },
    },
    async (a) => {
      const all = await qr().snapshots();
      const rows = a.sandboxId ? all.filter((x) => x.sourceSandboxId === a.sandboxId) : all;
      const limit = a.limit ?? 20;
      return json({
        snapshots: rows.slice(0, limit).map((x) => ({ id: x.id, name: x.name, kind: x.kind, status: x.status, sizeBytes: x.sizeBytes, sourceSandboxId: x.sourceSandboxId, createdAt: x.createdAt, expiresAt: x.expiresAt ?? undefined })),
        shown: Math.min(limit, rows.length),
        total: rows.length,
        note: rows.length > limit ? `${rows.length - limit} more; raise limit to see them` : undefined,
      });
    },
  );

  server.registerTool(
    "delete_snapshot",
    {
      title: "Delete a snapshot",
      description: "Deletes a saved snapshot for good. Sandboxes already started from it run on and keep their files; one started from a disk snapshot can lose what is installed outside its home folder if it is later archived and woken. Only delete snapshots you made or were asked to remove.",
      inputSchema: { snapshotId: z.string() },
      annotations: { readOnlyHint: false, destructiveHint: true },
    },
    async (a) => {
      const r = await qr().deleteSnapshot(a.snapshotId);
      return json({ deleted: true, id: r.id ?? a.snapshotId });
    },
  );
}

async function untrackDestroyedSandbox(ctx: McpToolContext, id: string) {
  ctx.started.delete(id);
  ctx.known.delete(id);
  if (ctx.getCurrent() === id) await ctx.setCurrent(undefined);
}

function registerResizeSandboxTool(ctx: McpToolContext) {
  const { server, sandbox, load, setCurrent, started, known, sid } = ctx;
  server.registerTool(
    "resize_sandbox",
    {
      title: "Resize a sandbox",
      description:
        "Gives a sandbox more or fewer vCPUs, memory or disk, running or paused. It is copied at the new size and the original destroyed: the copy has a new id and the same files, but running processes stop. Shared ports keep their addresses, but the server behind one must be started again. The copy becomes the current sandbox. A sandbox started from a disk snapshot is refused: save its disk (snapshot_sandbox with disk true) and start one from that at the new size.",
      inputSchema: {
        sandboxId: sid,
        cpus: z.union([z.literal(1), z.literal(2), z.literal(4), z.literal(8), z.literal(16)]).optional(),
        memoryMb: z.number().int().optional(),
        diskGb: z.union([z.literal(8), z.literal(16), z.literal(32)]).optional().describe("Disk in GB: 8, 16 or 32"),
        cpuClass: z.enum(["eco", "standard", "performance"]).optional(),
        stopRunning: z.boolean().optional().describe("Stop commands still running in it, such as a dev server, and go ahead. Without it, a running command refuses the resize. They aren't started again."),
      },
      annotations: { destructiveHint: true },
    },
    async (a) => {
      if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
      const s = await sandbox(a.sandboxId);
      const copy = await s.resize({ cpus: a.cpus, memoryMb: a.memoryMb, cpuClass: a.cpuClass, ...(a.diskGb ? { diskGb: a.diskGb } : {}), ...(a.stopRunning ? { stopRunning: true } : {}) });
      const wasOurs = started.delete(s.id);
      known.delete(s.id);
      if (wasOurs) started.set(copy.id, copy);
      known.set(copy.id, copy);
      await setCurrent(copy.id);
      return json({ previousId: s.id, id: copy.id, status: copy.info.status, cpus: copy.info.cpus, memoryMb: copy.info.memoryMb, diskGb: copy.info.diskGb, cpuClass: copy.info.cpuClass });
    },
  );
}

function registerRewindSandboxTool(ctx: McpToolContext) {
  const { server, sandbox, sid } = ctx;
  server.registerTool(
    "rewind_sandbox",
    {
      title: "Rewind to a snapshot",
      annotations: { readOnlyHint: false, destructiveHint: true },
      description:
        "Puts the sandbox's files back as they were in a snapshot (the latest by default). Useful to undo a failed attempt. Running programs keep running, except template services such as Postgres, which are stopped for the rewind and started again.",
      inputSchema: { sandboxId: sid, snapshotId: z.string().optional(), saveCurrent: z.boolean().optional() },
    },
    async (a) => {
      const r = await (await sandbox(a.sandboxId)).rewind({ snapshotId: a.snapshotId, saveCurrent: a.saveCurrent });
      return json({ sandboxId: r.sandbox.id, snapshotId: a.snapshotId ?? "latest", status: r.sandbox.status, savedSnapshot: r.savedSnapshot?.id, restarted: r.restarted, warnings: r.warnings });
    },
  );
}

function registerPowerLifecycleTools(ctx: McpToolContext) {
  const { server, sandbox, load, sid } = ctx;
  for (const [name, title, act] of LIFECYCLE_ACTIONS) {
    const annotations = name === "destroy_sandbox" ? { readOnlyHint: false, destructiveHint: true } : { readOnlyHint: false, destructiveHint: false };
    const run = async (a: { sandboxId?: string; discardVolumeChanges?: boolean }) => {
      if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
      const s = await sandbox(a.sandboxId);
      const info = await applyLifecycleAction(name, s, a.discardVolumeChanges);
      if (name === "destroy_sandbox") await untrackDestroyedSandbox(ctx, s.id);
      return json({ id: info.id, status: info.status });
    };
    if (name === "destroy_sandbox") {
      const discardVolumeChanges = z.boolean().optional().describe("Destroy it even when the latest changes in its volumes can't be saved. They are lost for good, so ask the person first");
      server.registerTool(name, { title, description: act, inputSchema: { sandboxId: sid, discardVolumeChanges }, annotations }, run);
    } else server.registerTool(name, { title, description: act, inputSchema: { sandboxId: sid }, annotations }, run);
  }
}

/** Switch a running sandbox between the two products in place (docs/designs/ephemeral-and-persistent-sandboxes.md). */
function registerModeTools(ctx: McpToolContext) {
  const { server, load, sandbox, sid } = ctx;
  server.registerTool(
    "persist_sandbox",
    {
      title: "Make a sandbox persistent",
      annotations: { readOnlyHint: false, destructiveHint: false },
      description:
        "Makes a running ephemeral sandbox persistent, in place: same id, same machine, no restart. Its home folder is saved first, so its files survive pauses, the time limit and a lost host; a paid plan keeps it until you delete it (Free: 7 days after its last use) and stored files are billed per GiB-month. Pass name to give it one, which also works as its id. Only a running sandbox; resume it first otherwise.",
      inputSchema: { sandboxId: sid, name: z.string().optional().describe("A name for it: 1 to 63 letters, digits, dots, dashes or underscores") },
    },
    async (a) => {
      if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
      const info = await (await sandbox(a.sandboxId)).persist(a.name ? { name: a.name } : {});
      return json({ id: info.id, name: info.name, mode: info.mode, status: info.status });
    },
  );
  server.registerTool(
    "keep_machine",
    {
      title: "Keep the whole machine longer when paused",
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
      description:
        "Sets how long a pause keeps a persistent sandbox's whole machine: memory, running programs and everything on its disk, so it wakes exactly where it was. After that only its home folder is kept. keepMachineSec is 3600 (an hour) to 31536000 (a year) seconds, 0 until the sandbox is deleted, or null for the plan's default (a day on a paid plan, an hour on Free, which can't have more). Works while it runs or is paused, and counts from the pause, so a shorter time can end the machine of a paused one now. Longer than the default counts the disk space it uses and its memory toward paused storage, and its disk is billed while the machine is kept. An ephemeral sandbox keeps its whole machine already.",
      inputSchema: { sandboxId: sid, keepMachineSec: z.number().int().min(0).max(31_536_000).nullable().describe("Seconds, 0 until it is deleted, or null for the plan's default") },
    },
    async (a) => {
      if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
      const info = await (await sandbox(a.sandboxId)).keepMachine(a.keepMachineSec);
      return json({ id: info.id, status: info.status, keepMachineSec: info.keepMachineSec ?? null, machineUntil: info.storage?.machineUntil ?? null });
    },
  );
  server.registerTool(
    "release_sandbox",
    {
      title: "Make a sandbox ephemeral",
      annotations: { readOnlyHint: false, destructiveHint: true },
      description:
        "Makes a running persistent sandbox ephemeral, in place. Its stored copy is deleted and from then on a stop or the time limit deletes its files, so ask the person first and pass confirm: true. Only a running sandbox with no volumes attached.",
      inputSchema: { sandboxId: sid, confirm: z.boolean().describe("Must be true: the stored copy is deleted") },
    },
    async (a) => {
      if (!a.sandboxId && !(await load())) return text("No current sandbox.", true);
      const info = await (await sandbox(a.sandboxId)).release({ confirm: a.confirm === true });
      return json({ id: info.id, mode: info.mode, status: info.status });
    },
  );
}

function registerDomainTools(ctx: McpToolContext) {
  const { server, qr } = ctx;
  server.registerTool(
    "list_domains",
    {
      title: "List your own domains",
      description: "Lists the organization's own domains for shared ports: which sandbox and port each opens, and whether its DNS record was found. connect_domain adds or moves one.",
      inputSchema: {},
      annotations: { readOnlyHint: true },
    },
    async () => json({ domains: (await qr().domains.list()).map((d) => ({ hostname: d.hostname, status: d.status, sandboxId: d.sandboxId, port: d.port, access: d.access, shareUrl: d.shareUrl ?? undefined })) }),
  );

  server.registerTool(
    "connect_domain",
    {
      title: "Open a port on your own domain",
      description:
        "Opens a sandbox's shared port on a domain the person owns, such as demo.example.com. Share the port first (expose_port), which also decides who may open it. The answer has the DNS record the person must set; once they have, call this again with the same values. A domain that is already verified moves to the new sandbox at once, with no DNS change. When status is verified, give people shareUrl. Only connect a domain the person named.",
      inputSchema: { hostname: z.string().max(253).describe("Like demo.example.com"), sandboxId: z.string(), port: z.number().int().min(1).max(65535) },
      annotations: { readOnlyHint: false, destructiveHint: true, openWorldHint: true },
    },
    async (a) => {
      const hostname = a.hostname.trim().toLowerCase();
      const target = { sandboxId: a.sandboxId, port: a.port };
      const have = (await qr().domains.list()).some((d) => d.hostname === hostname);
      if (have) await qr().domains.point(hostname, target);
      else await qr().domains.add(hostname, target);
      const d = await qr().domains.verify(hostname);
      if (d.status === "verified") return json({ hostname: d.hostname, status: d.status, access: d.access, shareUrl: d.shareUrl ?? undefined, problem: d.problem ?? undefined });
      return json({ hostname: d.hostname, status: d.status, problem: d.problem, setThisRecord: d.dns.cname, orIfItCannotHaveACname: d.dns.txt });
    },
  );
}

export function registerBrowserAndLifecycleTools(ctx: McpToolContext) {
  registerDomainTools(ctx);
  registerBrowserAuthTools(ctx);
  registerBrowserPageTools(ctx);
  registerBrowserHelpTools(ctx);
  registerBrowserPurchaseTools(ctx);
  registerBrowserPolicyAndIdentityTools(ctx);
  registerBrowserCatalogTools(ctx);
  registerVolumeTools(ctx);
  registerSnapshotTools(ctx);
  registerResizeSandboxTool(ctx);
  registerRewindSandboxTool(ctx);
  registerPowerLifecycleTools(ctx);
  registerModeTools(ctx);
}
