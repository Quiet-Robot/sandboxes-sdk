import { createHmac, timingSafeEqual } from 'crypto';
import {
	NodeConnectionTypes,
	NodeOperationError,
	type NodeApiError,
	type IDataObject,
	type IHookFunctions,
	type INodeType,
	type INodeTypeDescription,
	type IWebhookFunctions,
	type IWebhookResponseData,
} from 'n8n-workflow';
import { enc, qrRequest } from '../QuietRobot/shared/transport';

/** Every event Quiet Robot sends, by name, with what it means. */
export const EVENTS: Array<{ name: string; value: string; description: string }> = [
	{ name: 'Any Event', value: '*', description: 'Every event below' },
	{
		name: 'Approval Approved',
		value: 'approval.approved',
		description: 'A person approved a held command',
	},
	{
		name: 'Approval Denied',
		value: 'approval.denied',
		description: 'A person denied a held command',
	},
	{
		name: 'Approval Requested',
		value: 'approval.requested',
		description: 'Your policy held a command for a person to approve',
	},
	{
		name: 'Browser Help Finished',
		value: 'browser.help_finished',
		description: 'A person finished helping a browser, or the request was cancelled',
	},
	{
		name: 'Browser Help Requested',
		value: 'browser.help_requested',
		description: 'A browser agent asked a person for help, such as with a CAPTCHA',
	},
	{
		name: 'Command Finished',
		value: 'execution.finished',
		description: 'A command finished in a sandbox',
	},
	{
		name: 'Outbound Connection Blocked',
		value: 'egress.blocked',
		description: 'A sandbox tried to reach a site its rules do not allow',
	},
	{
		name: 'Run Budget Warning',
		value: 'run.budget_warning',
		description: 'A flow run spent 50% or 80% of its budget',
	},
	{ name: 'Run Cancelled', value: 'run.cancelled', description: 'A flow run was cancelled' },
	{ name: 'Run Continued', value: 'run.continued', description: 'A paused flow run went on' },
	{ name: 'Run Failed', value: 'run.failed', description: 'A flow run failed' },
	{ name: 'Run Finished', value: 'run.finished', description: 'A flow run finished' },
	{ name: 'Run Paused', value: 'run.paused', description: 'A flow run paused at a limit' },
	{ name: 'Run Started', value: 'run.started', description: 'A flow run started' },
	{
		name: 'Run Stopped',
		value: 'run.stopped',
		description: 'A flow run ended at one of its limits',
	},
	{ name: 'Run Waiting', value: 'run.waiting', description: 'A flow run is waiting for a person' },
	{ name: 'Sandbox Created', value: 'sandbox.created', description: 'A sandbox started' },
	{
		name: 'Sandbox Failed',
		value: 'sandbox.failed',
		description: 'A sandbox failed to start or crashed',
	},
	{ name: 'Sandbox Forked', value: 'sandbox.forked', description: 'A sandbox was copied' },
	{ name: 'Sandbox Paused', value: 'sandbox.paused', description: 'A sandbox was paused' },
	{ name: 'Sandbox Resumed', value: 'sandbox.resumed', description: 'A sandbox was resumed' },
	{
		name: 'Sandbox Rewound',
		value: 'sandbox.rewound',
		description: 'A sandbox was rewound to a snapshot',
	},
	{
		name: 'Sandbox Stopped',
		value: 'sandbox.stopped',
		description: 'A sandbox was stopped and deleted',
	},
	{
		name: 'Sandbox Time Limit Changed',
		value: 'sandbox.timeout_changed',
		description: "A sandbox's time limit was changed",
	},
	{
		name: 'Secret Used Outside',
		value: 'secret.outside_use',
		description: 'A stand-in for a secret was used outside its sandbox',
	},
	{ name: 'Snapshot Created', value: 'snapshot.created', description: 'A snapshot was taken' },
	{ name: 'Snapshot Deleted', value: 'snapshot.deleted', description: 'A snapshot was deleted' },
	{
		name: 'Volume Save Failed',
		value: 'volume.save_failed',
		description: 'A volume could not be saved',
	},
	{ name: 'Volume Saved', value: 'volume.saved', description: 'A volume was saved' },
];

/**
 * Checks a Standard Webhooks signature: "v1,<base64 HMAC-SHA256 of
 * id.timestamp.body>", keyed with the base64 secret after "whsec_". The
 * header may carry several signatures, space-separated.
 */
export function verifySignature(
	secret: string,
	id: string | undefined,
	timestamp: string | undefined,
	signatures: string | undefined,
	body: string,
	nowSec = Date.now() / 1000,
	toleranceSec = 300,
): boolean {
	if (!secret || !id || !timestamp || !signatures) return false;
	if (!/^\d+$/.test(timestamp) || Math.abs(nowSec - Number(timestamp)) > toleranceSec) return false;
	const key = Buffer.from(secret.replace(/^whsec_/, ''), 'base64');
	const expected = Buffer.from(
		createHmac('sha256', key).update(`${id}.${timestamp}.${body}`).digest('base64'),
	);
	return signatures.split(' ').some((s) => {
		const [version, sig] = s.split(',');
		if (version !== 'v1' || !sig) return false;
		const got = Buffer.from(sig);
		return got.length === expected.length && timingSafeEqual(got, expected);
	});
}

/**
 * Remembers delivery ids for ten minutes (twice the signature window) in the node's static data and
 * says whether this one was already seen, so a captured signed request can't start the workflow again.
 */
export function seenBefore(store: IDataObject, id: string, nowSec = Date.now() / 1000, keepSec = 600): boolean {
	const seen = (store.seenDeliveries ?? {}) as Record<string, number>;
	const fresh: Record<string, number> = {};
	for (const [k, t] of Object.entries(seen)) if (nowSec - t < keepSec) fresh[k] = t;
	const dup = id in fresh;
	if (!dup) fresh[id] = nowSec;
	store.seenDeliveries = fresh as unknown as IDataObject;
	return dup;
}

function header(v: string | string[] | undefined): string | undefined {
	return Array.isArray(v) ? v[0] : v;
}

export class QuietRobotTrigger implements INodeType {
	description: INodeTypeDescription = {
		displayName: 'Quiet Robot Trigger',
		name: 'quietRobotTrigger',
		icon: {
			light: 'file:../../icons/quietrobot.svg',
			dark: 'file:../../icons/quietrobot.dark.svg',
		},
		group: ['trigger'],
		version: 1,
		subtitle: '={{$parameter["events"].join(", ")}}',
		description:
			'Starts the workflow when something happens in Quiet Robot, such as a flow run finishing or a browser agent asking for help',
		defaults: {
			name: 'Quiet Robot Trigger',
		},
		inputs: [],
		outputs: [NodeConnectionTypes.Main],
		credentials: [{ name: 'quietRobotApi', required: true }],
		webhooks: [
			{
				name: 'default',
				httpMethod: 'POST',
				responseMode: 'onReceived',
				path: 'webhook',
			},
		],
		properties: [
			{
				displayName:
					'Quiet Robot only sends events to public https addresses, so this trigger needs an n8n that the internet can reach',
				name: 'notice',
				type: 'notice',
				default: '',
			},
			{
				displayName: 'Events',
				name: 'events',
				type: 'multiOptions',
				required: true,
				options: EVENTS,
				default: ['run.finished'],
				description: 'The events that start this workflow',
			},
		],
	};

	webhookMethods = {
		default: {
			async checkExists(this: IHookFunctions): Promise<boolean> {
				const data = this.getWorkflowStaticData('node');
				if (!data.webhookId) return false;
				try {
					const w = await qrRequest<IDataObject>(
						this,
						'GET',
						`/webhooks/${enc(String(data.webhookId))}`,
					);
					const events = this.getNodeParameter('events') as string[];
					const same =
						w.url === this.getNodeWebhookUrl('default') &&
						JSON.stringify([...((w.events as string[]) ?? [])].sort()) ===
							JSON.stringify([...events].sort());
					if (same && w.enabled !== false) return true;
					await qrRequest(this, 'DELETE', `/webhooks/${enc(String(data.webhookId))}`).catch(
						() => undefined,
					);
				} catch (error) {
					// Deleted on the dashboard: make a new one. Anything else is a real failure.
					if ((error as NodeApiError).httpCode !== '404')
						throw new NodeOperationError(this.getNode(), error as Error);
				}
				delete data.webhookId;
				delete data.secret;
				return false;
			},
			async create(this: IHookFunctions): Promise<boolean> {
				const url = this.getNodeWebhookUrl('default');
				const events = this.getNodeParameter('events') as string[];
				const w = await qrRequest<IDataObject>(this, 'POST', '/webhooks', {
					body: {
						url,
						events,
						description: `n8n: ${this.getWorkflow().name ?? 'workflow'}`.slice(0, 200),
					},
				});
				const data = this.getWorkflowStaticData('node');
				data.webhookId = w.id;
				data.secret = w.secret;
				return true;
			},
			async delete(this: IHookFunctions): Promise<boolean> {
				const data = this.getWorkflowStaticData('node');
				if (data.webhookId) {
					try {
						await qrRequest(this, 'DELETE', `/webhooks/${enc(String(data.webhookId))}`);
					} catch (error) {
						// Already gone is fine; otherwise say so, but still let the workflow stop.
						if ((error as NodeApiError).httpCode !== '404') {
							this.logger.warn(
								`Could not remove Quiet Robot webhook ${String(data.webhookId)}: ${(error as Error).message}`,
							);
						}
					}
				}
				delete data.webhookId;
				delete data.secret;
				return true;
			},
		},
	};

	async webhook(this: IWebhookFunctions): Promise<IWebhookResponseData> {
		const req = this.getRequestObject();
		const res = this.getResponseObject();
		const secret = String(this.getWorkflowStaticData('node').secret ?? '');
		const raw = (req as unknown as { rawBody?: Buffer }).rawBody;
		const body = raw ? raw.toString('utf8') : JSON.stringify(req.body);
		const ok = verifySignature(
			secret,
			header(req.headers['webhook-id']),
			header(req.headers['webhook-timestamp']),
			header(req.headers['webhook-signature']),
			body,
		);
		if (!ok) {
			res.status(401).json({ error: 'The signature does not match' });
			return { noWebhookResponse: true };
		}
		if (seenBefore(this.getWorkflowStaticData('node'), String(header(req.headers['webhook-id'])))) {
			return { webhookResponse: { received: true, duplicate: true } };
		}
		const event = (raw ? JSON.parse(body) : req.body) as IDataObject;
		const events = this.getNodeParameter('events') as string[];
		if (!events.includes('*') && !events.includes(String(event.type))) {
			return { webhookResponse: { received: true, ignored: true } };
		}
		return { workflowData: [this.helpers.returnJsonArray([event])] };
	}
}
