import type {
	IDataObject,
	IExecuteFunctions,
	IHookFunctions,
	IHttpRequestMethods,
	IHttpRequestOptions,
	ILoadOptionsFunctions,
	IWebhookFunctions,
	JsonObject,
} from 'n8n-workflow';
import { NodeApiError, NodeOperationError, sleep } from 'n8n-workflow';

export type QrContext =
	| IExecuteFunctions
	| ILoadOptionsFunctions
	| IHookFunctions
	| IWebhookFunctions;

export const CREDENTIAL = 'quietRobotApi';

/** A command, as the API answers for it. */
export interface Execution extends IDataObject {
	id: string;
	sandboxId: string;
	status: 'pending_approval' | 'running' | 'completed' | 'denied' | 'failed';
	exitCode: number | null;
	stdout: string | null;
	stderr: string | null;
}

export interface Run extends IDataObject {
	id: string;
	status: 'queued' | 'running' | 'paused' | 'done' | 'failed' | 'stopped' | 'cancelled';
}

export const RUN_FINISHED = ['done', 'failed', 'stopped', 'cancelled'];

async function baseUrl(ctx: QrContext): Promise<string> {
	const c = await ctx.getCredentials(CREDENTIAL);
	const base = typeof c.baseUrl === 'string' && c.baseUrl ? c.baseUrl : 'https://api.quietrobot.ai';
	return base.replace(/\/$/, '') + '/api/v1';
}

/** One call to the Quiet Robot API, signed in with the node's credential. */
export async function qrRequest<T = IDataObject>(
	ctx: QrContext,
	method: IHttpRequestMethods,
	path: string,
	opts: { body?: IDataObject | Buffer | string; qs?: IDataObject; raw?: boolean } = {},
): Promise<T> {
	const isBytes = Buffer.isBuffer(opts.body) || typeof opts.body === 'string';
	const req: IHttpRequestOptions = {
		method,
		url: (await baseUrl(ctx)) + path,
		qs: opts.qs,
		body: opts.body,
		json: !isBytes && !opts.raw,
		headers: isBytes ? { 'Content-Type': 'application/octet-stream' } : undefined,
	};
	if (opts.raw) {
		req.encoding = 'arraybuffer';
		req.json = false;
	}
	let res: unknown;
	for (let attempt = 0; ; attempt++) {
		try {
			res = await ctx.helpers.httpRequestWithAuthentication.call(ctx, CREDENTIAL, req);
			break;
		} catch (error) {
			// A dropped connection on a read is safe to try once more.
			if (attempt === 0 && method === 'GET' && dropped(error)) {
				await sleep(1000);
				continue;
			}
			throw new NodeApiError(ctx.getNode(), error as JsonObject, { message: apiMessage(error) });
		}
	}
	if (opts.raw) return Buffer.from(res as ArrayBuffer) as unknown as T;
	if (typeof res === 'string' && res) return JSON.parse(res) as T;
	return res as T;
}

function dropped(error: unknown): boolean {
	const e = error as { code?: string; cause?: { code?: string } };
	return ['ECONNRESET', 'ETIMEDOUT', 'EPIPE', 'ECONNABORTED'].includes(
		String(e?.code ?? e?.cause?.code),
	);
}

/** The API's own words for an error ({ error: { message } }), when it sent them. */
function apiMessage(error: unknown): string | undefined {
	const e = error as {
		response?: { body?: unknown; data?: unknown };
		cause?: { response?: { data?: unknown } };
	};
	for (const b of [e?.response?.body, e?.response?.data, e?.cause?.response?.data]) {
		let v = b;
		if (Buffer.isBuffer(v)) v = v.toString('utf8');
		if (typeof v === 'string') {
			try {
				v = JSON.parse(v);
			} catch {
				continue;
			}
		}
		const msg = (v as { error?: { message?: string } } | undefined)?.error?.message;
		if (msg) return msg;
	}
	return undefined;
}

export const enc = encodeURIComponent;

/**
 * Waits for a command to leave pending_approval (a person approves or denies
 * it on the dashboard) and to finish. Commands start in the background and
 * are polled, so a long command never holds one request open.
 */
export async function settle(
	ctx: IExecuteFunctions,
	e: Execution,
	opts: { approvalTimeoutMs: number; runTimeoutMs: number; itemIndex: number },
): Promise<Execution> {
	let approvalDeadline = Date.now() + opts.approvalTimeoutMs;
	let runDeadline = Date.now() + opts.runTimeoutMs;
	let delay = 500;
	while (e.status === 'pending_approval' || e.status === 'running') {
		if (e.status === 'pending_approval') {
			runDeadline = Date.now() + opts.runTimeoutMs;
			if (Date.now() > approvalDeadline) {
				throw new NodeOperationError(
					ctx.getNode(),
					`Nobody approved command ${e.id} in time. It is still waiting on the dashboard's Approvals page.`,
					{ itemIndex: opts.itemIndex },
				);
			}
		} else {
			approvalDeadline = Infinity;
			if (Date.now() > runDeadline) {
				throw new NodeOperationError(
					ctx.getNode(),
					`Command ${e.id} is still running after its time limit`,
					{
						itemIndex: opts.itemIndex,
					},
				);
			}
		}
		await sleep(delay);
		delay = Math.min(delay * 1.5, 3000);
		e = await qrRequest<Execution>(ctx, 'GET', `/executions/${enc(e.id)}`);
	}
	if (e.status === 'denied') {
		throw new NodeOperationError(
			ctx.getNode(),
			`Command ${e.id} was denied by your organization's policy or a person`,
			{
				itemIndex: opts.itemIndex,
			},
		);
	}
	return e;
}

/** Runs a shell command in a sandbox and waits for it to finish. */
export async function exec(
	ctx: IExecuteFunctions,
	sandboxId: string,
	cmd: string,
	opts: {
		cwd?: string;
		env?: IDataObject;
		timeoutMs?: number;
		approvalTimeoutMs?: number;
		itemIndex: number;
	},
): Promise<Execution> {
	const body: IDataObject = { cmd, background: true };
	if (opts.cwd) body.cwd = opts.cwd;
	if (opts.env && Object.keys(opts.env).length) body.env = opts.env;
	if (opts.timeoutMs) body.timeoutMs = opts.timeoutMs;
	const e = await qrRequest<Execution>(ctx, 'POST', `/sandboxes/${enc(sandboxId)}/exec`, { body });
	return settle(ctx, e, {
		approvalTimeoutMs: opts.approvalTimeoutMs ?? 30 * 60_000,
		// A little longer than the command's own limit, which the sandbox enforces.
		runTimeoutMs: (opts.timeoutMs ?? 60_000) + 60_000,
		itemIndex: opts.itemIndex,
	});
}

/** A heredoc marker that does not appear in the text. */
export function heredocTag(text: string): string {
	let tag = 'QR_N8N_EOF';
	while (text.includes(tag)) tag += '_';
	return tag;
}

/** The shell command that runs a piece of code in the given language. */
export function codeCommand(language: string, code: string): string {
	const tag = heredocTag(code);
	const runner =
		language === 'javascript' ? 'node -' : language === 'bash' ? 'bash -s' : 'python3 -';
	return `${runner} <<'${tag}'\n${code}\n${tag}`;
}

/** Polls a Playground run until it ends or pauses at a limit, or until timeoutMs. */
export async function waitForRun(
	ctx: IExecuteFunctions,
	id: string,
	timeoutMs: number,
): Promise<Run> {
	const deadline = Date.now() + timeoutMs;
	for (;;) {
		const run = await qrRequest<Run>(ctx, 'GET', `/runs/${enc(id)}`);
		if (RUN_FINISHED.includes(run.status) || run.status === 'paused' || Date.now() > deadline)
			return run;
		await sleep(2000);
	}
}
