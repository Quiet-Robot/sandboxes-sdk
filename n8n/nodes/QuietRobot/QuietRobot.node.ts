import {
	NodeConnectionTypes,
	type NodeApiError,
	NodeOperationError,
	type IDataObject,
	type IExecuteFunctions,
	type ILoadOptionsFunctions,
	type INodeExecutionData,
	type INodeListSearchResult,
	type INodeType,
	type INodeTypeDescription,
} from 'n8n-workflow';
import { allProperties } from './descriptions';
import {
	codeCommand,
	enc,
	exec,
	heredocTag,
	qrRequest,
	waitForRun,
	type Execution,
	type Run,
} from './shared/transport';

const SCREENSHOT = '/tmp/qr-n8n-screenshot.png';

/** A resourceLocator's value, or a plain string. */
function locatorValue(ctx: IExecuteFunctions, name: string, i: number): string {
	const v = ctx.getNodeParameter(name, i, '', { extractValue: true }) as string;
	return String(v ?? '').trim();
}

function list(v: unknown): string[] {
	return String(v ?? '')
		.split(',')
		.map((s) => s.trim())
		.filter(Boolean);
}

function pairs(v: unknown): IDataObject {
	const out: IDataObject = {};
	for (const p of ((v as IDataObject)?.values as IDataObject[] | undefined) ?? []) {
		if (p.name) out[String(p.name)] = String(p.value ?? '');
	}
	return out;
}

/** The last line of stdout, parsed, when it is a JSON object. */
function lastJson(stdout: string | null): IDataObject | undefined {
	const line = (stdout ?? '').trim().split('\n').pop() ?? '';
	if (!line.startsWith('{')) return undefined;
	try {
		return JSON.parse(line) as IDataObject;
	} catch {
		return undefined;
	}
}

function commandResult(e: Execution): IDataObject {
	return {
		executionId: e.id,
		sandboxId: e.sandboxId,
		status: e.status,
		exitCode: e.exitCode,
		stdout: e.stdout ?? '',
		stderr: e.stderr ?? '',
		durationMs: e.durationMs ?? null,
		timedOut: e.timedOut ?? false,
	};
}

/** Starts a sandbox and returns its info once it can take commands. */
async function createSandbox(ctx: IExecuteFunctions, body: IDataObject): Promise<IDataObject> {
	return qrRequest<IDataObject>(ctx, 'POST', '/sandboxes', { body });
}

/**
 * The Python a browser step runs: connects to the browser already running in
 * the sandbox, opens the page and prints one JSON line. The URL arrives in an
 * environment variable so it is never pasted into the code.
 */
function browserScript(kind: 'open' | 'script', userScript = ''): string {
	const lines = [
		'import json, os, sys, time, urllib.request',
		'from playwright.sync_api import sync_playwright',
		"cdp = os.environ['BROWSER_CDP_URL']",
		'# A browser that has just started may need a moment before it answers.',
		'for _ in range(60):',
		'    try:',
		"        urllib.request.urlopen(cdp + '/json/version', timeout=2).read()",
		'        break',
		'    except Exception:',
		'        time.sleep(1)',
		'with sync_playwright() as p:',
		'    browser = p.chromium.connect_over_cdp(cdp, timeout=30000)',
		'    ctx = browser.contexts[0] if browser.contexts else browser.new_context()',
		"    url = os.environ.get('QR_N8N_URL', '')",
		'    if url:',
		'        page = ctx.new_page()',
		"        page.goto(url, wait_until='load', timeout=int(os.environ['QR_N8N_TIMEOUT_MS']))",
		'    else:',
		'        page = ctx.pages[-1] if ctx.pages else ctx.new_page()',
		'    page.set_default_timeout(int(os.environ["QR_N8N_TIMEOUT_MS"]))',
	];
	if (kind === 'open') {
		lines.push(
			"    text = page.inner_text('body')",
			"    cut = int(os.environ.get('QR_N8N_MAX_TEXT', '20000'))",
			"    out = {'url': page.url, 'title': page.title(), 'text': text[:cut], 'textCut': len(text) > cut}",
		);
	} else {
		lines.push('    result = None');
		lines.push(...userScript.split('\n').map((l) => '    ' + l));
		lines.push("    out = {'url': page.url, 'title': page.title(), 'result': result}");
	}
	lines.push(
		"    if os.environ.get('QR_N8N_SHOT') == '1':",
		`        page.screenshot(path='${SCREENSHOT}', full_page=True)`,
		"    print('QR_N8N_RESULT ' + json.dumps(out, default=str))",
	);
	return lines.join('\n');
}

export class QuietRobot implements INodeType {
	description: INodeTypeDescription = {
		displayName: 'Quiet Robot',
		name: 'quietRobot',
		icon: {
			light: 'file:../../icons/quietrobot.svg',
			dark: 'file:../../icons/quietrobot.dark.svg',
		},
		group: ['transform'],
		version: 1,
		subtitle: '={{$parameter["operation"] + ": " + $parameter["resource"]}}',
		description:
			'Run code, commands and browser tasks in secure cloud sandboxes, and run Agent Playground flows',
		defaults: {
			name: 'Quiet Robot',
		},
		usableAsTool: true,
		inputs: [NodeConnectionTypes.Main],
		outputs: [NodeConnectionTypes.Main],
		credentials: [{ name: 'quietRobotApi', required: true }],
		properties: allProperties,
	};

	methods = {
		listSearch: {
			async searchSandboxes(
				this: ILoadOptionsFunctions,
				filter?: string,
			): Promise<INodeListSearchResult> {
				const r = await qrRequest<{ sandboxes: IDataObject[] }>(this, 'GET', '/sandboxes');
				const f = (filter ?? '').toLowerCase();
				return {
					results: r.sandboxes
						.filter((s) => s.status !== 'stopped')
						.map((s) => ({
							name: `${s.name ? `${String(s.name)} (${String(s.id)})` : String(s.id)}, ${String(s.template)}, ${String(s.status)}`,
							value: String(s.id),
						}))
						.filter((s) => !f || s.name.toLowerCase().includes(f)),
				};
			},
			async searchFlows(
				this: ILoadOptionsFunctions,
				filter?: string,
			): Promise<INodeListSearchResult> {
				const r = await qrRequest<{ flows: IDataObject[] }>(this, 'GET', '/flows');
				const f = (filter ?? '').toLowerCase();
				return {
					results: r.flows
						.map((fl) => ({ name: String(fl.name), value: String(fl.id), url: undefined }))
						.filter((fl) => !f || fl.name.toLowerCase().includes(f)),
				};
			},
		},
	};

	async execute(this: IExecuteFunctions): Promise<INodeExecutionData[][]> {
		const items = this.getInputData();
		const out: INodeExecutionData[] = [];

		for (let i = 0; i < items.length; i++) {
			try {
				const resource = this.getNodeParameter('resource', i) as string;
				const operation = this.getNodeParameter('operation', i) as string;
				const results = await run(this, resource, operation, i);
				for (const r of results) out.push({ ...r, pairedItem: { item: i } });
			} catch (error) {
				if (this.continueOnFail()) {
					out.push({ json: { error: (error as Error).message }, pairedItem: { item: i } });
					continue;
				}
				throw new NodeOperationError(this.getNode(), error as Error, {
					itemIndex: i,
					description: (error as NodeApiError).description ?? undefined,
				});
			}
		}
		return [out];
	}
}

async function run(
	ctx: IExecuteFunctions,
	resource: string,
	operation: string,
	i: number,
): Promise<INodeExecutionData[]> {
	const one = (json: IDataObject): INodeExecutionData[] => [{ json }];

	if (resource === 'sandbox') {
		if (operation === 'create') {
			const template = ctx.getNodeParameter('template', i) as string;
			const o = ctx.getNodeParameter('createOptions', i, {}) as IDataObject;
			const body: IDataObject = { template: (o.customTemplate as string) || template };
			for (const k of [
				'name',
				'cpuClass',
				'cpus',
				'memoryMb',
				'timeoutSec',
				'region',
				'browserLogin',
			]) {
				if (o[k] !== undefined && o[k] !== '') body[k] = o[k];
			}
			if (o.ephemeral) body.ephemeral = true;
			if (o.allow) body.egress = { mode: 'allowlist', allow: list(o.allow) };
			if (o.storedKeys) body.secrets = list(o.storedKeys);
			const env = pairs(o.env);
			if (Object.keys(env).length) body.env = env;
			if (o.browserMode === 'chrome') body.browser = { mode: 'chrome' };
			return one(await createSandbox(ctx, body));
		}
		if (operation === 'getAll') {
			const status = ctx.getNodeParameter('status', i, '') as string;
			const r = await qrRequest<{ sandboxes: IDataObject[] }>(ctx, 'GET', '/sandboxes', {
				qs: status ? { status } : undefined,
			});
			const all = ctx.getNodeParameter('returnAll', i) as boolean;
			const limit = all ? r.sandboxes.length : (ctx.getNodeParameter('limit', i) as number);
			return r.sandboxes.slice(0, limit).map((json) => ({ json }));
		}
		const id = locatorValue(ctx, 'sandboxId', i);
		const path = `/sandboxes/${enc(id)}`;
		if (operation === 'get') return one(await qrRequest(ctx, 'GET', path));
		if (operation === 'destroy') return one(await qrRequest(ctx, 'DELETE', path));
		if (operation === 'pause') return one(await qrRequest(ctx, 'POST', `${path}/pause`));
		if (operation === 'resume') return one(await qrRequest(ctx, 'POST', `${path}/resume`));
	}

	if (resource === 'command' || resource === 'code') {
		const o = ctx.getNodeParameter('runOptions', i, {}) as IDataObject;
		const opts = {
			cwd: (o.cwd as string) || undefined,
			timeoutMs: ((o.timeoutSec as number) ?? 60) * 1000,
			approvalTimeoutMs: ((o.approvalTimeoutMin as number) ?? 30) * 60_000,
			itemIndex: i,
		};
		const check = (e: Execution): Execution => {
			if (o.failOnExitCode && e.exitCode !== 0) {
				throw new NodeOperationError(
					ctx.getNode(),
					`The command exited with code ${String(e.exitCode)}: ${(e.stderr || e.stdout || '').slice(-500)}`,
					{ itemIndex: i },
				);
			}
			return e;
		};
		if (resource === 'command') {
			const id = locatorValue(ctx, 'sandboxId', i);
			const cmd = ctx.getNodeParameter('command', i) as string;
			return one(commandResult(check(await exec(ctx, id, cmd, opts))));
		}
		const language = ctx.getNodeParameter('language', i) as string;
		const code = ctx.getNodeParameter('code', i) as string;
		let id = (ctx.getNodeParameter('sandboxId', i, '') as string).trim();
		const fresh = !id;
		if (fresh) {
			const sbx = await createSandbox(ctx, {
				template: (o.template as string) || 'code-interpreter',
			});
			id = String(sbx.id);
		}
		try {
			const e = check(await exec(ctx, id, codeCommand(language, code), opts));
			const json = commandResult(e);
			const parsed = lastJson(e.stdout);
			if (parsed) json.result = parsed;
			if (fresh && !o.keepSandbox) json.sandboxId = null;
			return one(json);
		} finally {
			if (fresh && !o.keepSandbox)
				await qrRequest(ctx, 'DELETE', `/sandboxes/${enc(id)}`).catch(() => undefined);
		}
	}

	if (resource === 'file') {
		const id = locatorValue(ctx, 'sandboxId', i);
		const path = ctx.getNodeParameter('path', i, '') as string;
		const base = `/sandboxes/${enc(id)}/files`;
		if (operation === 'list') {
			const r = await qrRequest<{ entries: IDataObject[] }>(ctx, 'GET', `${base}/list`, {
				qs: path ? { path } : undefined,
			});
			return r.entries.map((json) => ({ json }));
		}
		if (operation === 'delete') return one(await qrRequest(ctx, 'DELETE', base, { qs: { path } }));
		if (operation === 'read') {
			const bytes = await qrRequest<Buffer>(ctx, 'GET', base, { qs: { path }, raw: true });
			if ((ctx.getNodeParameter('returnAs', i) as string) === 'text') {
				return one({ sandboxId: id, path, bytes: bytes.length, text: bytes.toString('utf8') });
			}
			const field = ctx.getNodeParameter('binaryPropertyName', i) as string;
			const name = path.split('/').pop() || 'file';
			return [
				{
					json: { sandboxId: id, path, bytes: bytes.length },
					binary: { [field]: await ctx.helpers.prepareBinaryData(bytes, name) },
				},
			];
		}
		if (operation === 'write') {
			let data: Buffer;
			if ((ctx.getNodeParameter('contentFrom', i) as string) === 'binary') {
				const field = ctx.getNodeParameter('binaryPropertyName', i) as string;
				ctx.helpers.assertBinaryData(i, field);
				data = await ctx.helpers.getBinaryDataBuffer(i, field);
			} else {
				data = Buffer.from(ctx.getNodeParameter('text', i, '') as string, 'utf8');
			}
			return one({
				sandboxId: id,
				...(await qrRequest(ctx, 'PUT', base, { qs: { path }, body: data })),
			});
		}
	}

	if (resource === 'flow') {
		if (operation === 'getRun') {
			const runId = (ctx.getNodeParameter('runId', i) as string).trim();
			return one(await qrRequest<Run>(ctx, 'GET', `/runs/${enc(runId)}`));
		}
		const flowId = locatorValue(ctx, 'flowId', i);
		const o = ctx.getNodeParameter('flowOptions', i, {}) as IDataObject;
		const body: IDataObject = { metadata: { source: 'n8n', ...pairs(o.metadata) } };
		if (o.budgetUsd !== undefined) body.guards = { budgetUsd: o.budgetUsd };
		const started = await qrRequest<Run>(ctx, 'POST', `/flows/${enc(flowId)}/runs`, { body });
		if (!(ctx.getNodeParameter('wait', i) as boolean)) return one(started);
		return one(await waitForRun(ctx, started.id, ((o.waitMin as number) ?? 30) * 60_000));
	}

	if (resource === 'browser') {
		if (operation === 'fillLogin') {
			const id = locatorValue(ctx, 'sandboxId', i);
			return one(
				await qrRequest(ctx, 'POST', `/sandboxes/${enc(id)}/browser-fill`, {
					body: {
						login: ctx.getNodeParameter('login', i) as string,
						submit: ctx.getNodeParameter('submit', i) as boolean,
					},
				}),
			);
		}
		if (operation === 'askForHelp') {
			const id = locatorValue(ctx, 'sandboxId', i);
			const body: IDataObject = { reason: ctx.getNodeParameter('reason', i) as string };
			const message = ctx.getNodeParameter('message', i, '') as string;
			if (message) body.message = message;
			let h = await qrRequest<IDataObject>(ctx, 'POST', `/sandboxes/${enc(id)}/browser-help`, {
				body,
			});
			const until = Date.now() + (ctx.getNodeParameter('waitMin', i) as number) * 60_000;
			while (h.status === 'open' && Date.now() < until) {
				const wait = Math.max(1, Math.min(55, Math.ceil((until - Date.now()) / 1000)));
				h = await qrRequest<IDataObject>(
					ctx,
					'GET',
					`/sandboxes/${enc(id)}/browser-help/${enc(String(h.id))}`,
					{
						qs: { wait },
					},
				);
			}
			return one(h);
		}

		// openPage and runScript
		const o = ctx.getNodeParameter('browserOptions', i, {}) as IDataObject;
		let id = (ctx.getNodeParameter('sandboxId', i, '') as string).trim();
		const fresh = !id;
		if (fresh) {
			const body: IDataObject = { template: 'browser-agent' };
			if (o.browserLogin) body.browserLogin = o.browserLogin;
			if (o.chrome) body.browser = { mode: 'chrome' };
			id = String((await createSandbox(ctx, body)).id);
		}
		try {
			const url = ctx.getNodeParameter('url', i, '') as string;
			const timeoutSec = (o.timeoutSec as number) ?? 120;
			const script =
				operation === 'openPage'
					? browserScript('open')
					: browserScript('script', ctx.getNodeParameter('script', i) as string);
			const env: IDataObject = {
				QR_N8N_URL: url,
				QR_N8N_TIMEOUT_MS: String(timeoutSec * 1000),
				QR_N8N_MAX_TEXT: String((o.maxText as number) ?? 20000),
				QR_N8N_SHOT: o.screenshot ? '1' : '0',
			};
			const tag = heredocTag(script);
			const e = await exec(ctx, id, `python3 - <<'${tag}'\n${script}\n${tag}`, {
				env,
				timeoutMs: (timeoutSec + 30) * 1000,
				itemIndex: i,
			});
			const line = (e.stdout ?? '').split('\n').find((l) => l.startsWith('QR_N8N_RESULT '));
			if (!line) {
				throw new NodeOperationError(
					ctx.getNode(),
					`The browser step failed: ${((e.stderr || e.stdout || '').trim().split('\n').slice(-3).join(' ') || e.status).slice(0, 800)}`,
					{ itemIndex: i },
				);
			}
			const json: IDataObject = {
				sandboxId: fresh && !o.keepSandbox ? null : id,
				...(JSON.parse(line.slice('QR_N8N_RESULT '.length)) as IDataObject),
			};
			const res: INodeExecutionData = { json };
			if (o.screenshot) {
				const png = await qrRequest<Buffer>(ctx, 'GET', `/sandboxes/${enc(id)}/files`, {
					qs: { path: SCREENSHOT },
					raw: true,
				});
				res.binary = {
					screenshot: await ctx.helpers.prepareBinaryData(png, 'screenshot.png', 'image/png'),
				};
			}
			return [res];
		} finally {
			if (fresh && !o.keepSandbox)
				await qrRequest(ctx, 'DELETE', `/sandboxes/${enc(id)}`).catch(() => undefined);
		}
	}

	throw new NodeOperationError(ctx.getNode(), `Unknown operation ${resource}: ${operation}`, {
		itemIndex: i,
	});
}
