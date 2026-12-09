import type { INodeProperties } from 'n8n-workflow';

const show = (resource: string, operation: string[]) => ({
	show: { resource: [resource], operation },
});

/** A sandbox picked by id or name, from a list or typed in. */
const sandboxIdField = (
	resource: string,
	operation: string[],
	extra: Partial<INodeProperties> = {},
): INodeProperties => ({
	displayName: 'Sandbox',
	name: 'sandboxId',
	type: 'resourceLocator',
	default: { mode: 'list', value: '' },
	required: true,
	description: 'The sandbox to use',
	modes: [
		{
			displayName: 'From List',
			name: 'list',
			type: 'list',
			typeOptions: { searchListMethod: 'searchSandboxes', searchable: true },
		},
		{
			displayName: 'ID or Name',
			name: 'id',
			type: 'string',
			placeholder: 'e.g. sbx_abc123 or my-saved-sandbox',
		},
	],
	displayOptions: show(resource, operation),
	...extra,
});

const OFFICIAL_TEMPLATES = [
	{ name: 'Base (Default)', value: 'base' },
	{
		name: 'Agent Browser',
		value: 'browser-agent',
		description: 'Our own browser for agents, already running in Chrome mode, with browser-use, Crawl4AI, Stagehand and Playwright',
	},
	{ name: 'Agent Browser (Minimal)', value: 'browser', description: 'The Agent Browser on its own, in light mode, with Playwright' },
	{
		name: 'Code Interpreter',
		value: 'code-interpreter',
		description: 'Python with pandas, numpy, matplotlib and more',
	},
	{ name: 'Coding Agent', value: 'coding-agent' },
	{ name: 'Desktop', value: 'desktop' },
	{
		name: 'Documents',
		value: 'documents',
		description: 'LibreOffice, pandoc, OCR and file conversion tools',
	},
	{ name: 'Full-Stack JavaScript', value: 'fullstack-js' },
	{ name: 'Go', value: 'go' },
	{ name: 'Minimal', value: 'minimal' },
	{ name: 'Postgres', value: 'postgres' },
	{ name: 'Rust', value: 'rust' },
];

/* -------------------------------------------------------------------------- */
/* Resource                                                                   */
/* -------------------------------------------------------------------------- */

export const resourceField: INodeProperties = {
	displayName: 'Resource',
	name: 'resource',
	type: 'options',
	noDataExpression: true,
	options: [
		{ name: 'Browser', value: 'browser' },
		{ name: 'Code', value: 'code' },
		{ name: 'Command', value: 'command' },
		{ name: 'File', value: 'file' },
		{ name: 'Flow', value: 'flow' },
		{ name: 'Sandbox', value: 'sandbox' },
	],
	default: 'code',
};

/* -------------------------------------------------------------------------- */
/* Operations                                                                 */
/* -------------------------------------------------------------------------- */

export const operationFields: INodeProperties[] = [
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: { show: { resource: ['sandbox'] } },
		options: [
			{
				name: 'Create',
				value: 'create',
				description: 'Start a sandbox',
				action: 'Create a sandbox',
			},
			{
				name: 'Destroy',
				value: 'destroy',
				description: 'Stop a sandbox and delete it',
				action: 'Destroy a sandbox',
			},
			{ name: 'Get', value: 'get', description: 'Get a sandbox', action: 'Get a sandbox' },
			{
				name: 'Get Many',
				value: 'getAll',
				description: 'List sandboxes',
				action: 'Get many sandboxes',
			},
			{
				name: 'Pause',
				value: 'pause',
				description: 'Pause a sandbox, keeping its files',
				action: 'Pause a sandbox',
			},
			{
				name: 'Resume',
				value: 'resume',
				description: 'Resume a paused sandbox',
				action: 'Resume a sandbox',
			},
		],
		default: 'create',
	},
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: { show: { resource: ['command'] } },
		options: [
			{
				name: 'Run',
				value: 'run',
				description: 'Run a shell command in a sandbox',
				action: 'Run a command',
			},
		],
		default: 'run',
	},
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: { show: { resource: ['code'] } },
		options: [
			{
				name: 'Run',
				value: 'run',
				description: 'Run Python, JavaScript or Bash code in a sandbox',
				action: 'Run code',
			},
		],
		default: 'run',
	},
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: { show: { resource: ['file'] } },
		options: [
			{
				name: 'Delete',
				value: 'delete',
				description: 'Delete a file in a sandbox',
				action: 'Delete a file',
			},
			{
				name: 'List',
				value: 'list',
				description: 'List the files in a folder',
				action: 'List files',
			},
			{
				name: 'Read',
				value: 'read',
				description: 'Read a file from a sandbox',
				action: 'Read a file',
			},
			{
				name: 'Write',
				value: 'write',
				description: 'Write a file into a sandbox',
				action: 'Write a file',
			},
		],
		default: 'read',
	},
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: { show: { resource: ['flow'] } },
		options: [
			{
				name: 'Get Run',
				value: 'getRun',
				description: 'Get a flow run and its results',
				action: 'Get a flow run',
			},
			{
				name: 'Run',
				value: 'run',
				description: 'Run a saved Agent Playground flow',
				action: 'Run a flow',
			},
		],
		default: 'run',
	},
	{
		displayName: 'Operation',
		name: 'operation',
		type: 'options',
		noDataExpression: true,
		displayOptions: { show: { resource: ['browser'] } },
		options: [
			{
				name: 'Ask a Person for Help',
				value: 'askForHelp',
				description:
					'Ask a person to take over the browser for a step only a person should do, such as a CAPTCHA',
				action: 'Ask a person for help',
			},
			{
				name: 'Fill Saved Login',
				value: 'fillLogin',
				description:
					"Type a saved login's username, password and two-step code into the page, without your workflow seeing them",
				action: 'Fill a saved login',
			},
			{
				name: 'Open Page',
				value: 'openPage',
				description: 'Open a web page and get its title, text and a screenshot',
				action: 'Open a web page',
			},
			{
				name: 'Run Script',
				value: 'runScript',
				description: 'Run your own Playwright (Python) steps on a page',
				action: 'Run a browser script',
			},
		],
		default: 'openPage',
	},
];

/* -------------------------------------------------------------------------- */
/* Sandbox                                                                    */
/* -------------------------------------------------------------------------- */

export const sandboxFields: INodeProperties[] = [
	{
		displayName: 'Template',
		name: 'template',
		type: 'options',
		options: OFFICIAL_TEMPLATES,
		default: 'base',
		description:
			'What the sandbox starts with. To use a template you built, pick any here and set Custom Template under Options.',
		displayOptions: show('sandbox', ['create']),
	},
	{
		displayName: 'Options',
		name: 'createOptions',
		type: 'collection',
		placeholder: 'Add Option',
		default: {},
		displayOptions: show('sandbox', ['create']),
		options: [
			{
				displayName: 'Allowed Websites',
				name: 'allow',
				type: 'string',
				default: '',
				placeholder: 'e.g. pypi.org, *.github.com',
				description:
					'Comma-separated domains the sandbox may reach. Setting this limits the sandbox to these sites.',
			},
			{
				displayName: 'Browser Look',
				name: 'browserMode',
				type: 'options',
				options: [
					{ name: 'Light (Default)', value: 'light' },
					{
						name: 'Normal Chrome',
						value: 'chrome',
						description: 'Runs as a normal Chrome, for sites that turn away automated browsers',
					},
				],
				default: 'light',
				description: 'Browser templates only',
			},
			{
				displayName: 'CPU Class',
				name: 'cpuClass',
				type: 'options',
				options: [
					{ name: 'Standard', value: 'standard' },
					{
						name: 'Performance',
						value: 'performance',
						description: 'Dedicated CPUs, needs a card on file',
					},
				],
				default: 'standard',
			},
			{
				displayName: 'CPUs',
				name: 'cpus',
				type: 'options',
				options: [
					{ name: '1', value: 1 },
					{ name: '2', value: 2 },
					{ name: '4', value: 4 },
					{ name: '8', value: 8 },
					{ name: '16', value: 16 },
				],
				default: 1,
			},
			{
				displayName: 'Custom Template',
				name: 'customTemplate',
				type: 'string',
				default: '',
				description: 'The name or ID of a template you built. Overrides Template.',
			},
			{
				displayName: 'Delete When Stopped',
				name: 'ephemeral',
				type: 'boolean',
				default: false,
				description:
					'Whether to delete the sandbox and its files when it stops or reaches its time limit',
			},
			{
				displayName: 'Environment Variables',
				name: 'env',
				type: 'fixedCollection',
				typeOptions: { multipleValues: true },
				default: {},
				options: [
					{
						name: 'values',
						displayName: 'Variable',
						values: [
							{ displayName: 'Name', name: 'name', type: 'string', default: '' },
							{ displayName: 'Value', name: 'value', type: 'string', default: '' },
						],
					},
				],
			},
			{
				displayName: 'Memory (MB)',
				name: 'memoryMb',
				type: 'number',
				typeOptions: { minValue: 256 },
				default: 2048,
				description: 'A multiple of 256, at least 1024',
			},
			{
				displayName: 'Name',
				name: 'name',
				type: 'string',
				default: '',
				description: 'A name you can use in place of the ID',
			},
			{
				displayName: 'Region',
				name: 'region',
				type: 'string',
				default: '',
				placeholder: 'e.g. us-virginia',
			},
			{
				displayName: 'Saved Login',
				name: 'browserLogin',
				type: 'string',
				default: '',
				placeholder: 'e.g. acme-crm',
				description:
					'Browser templates only: start the browser already signed in with this saved login',
			},
			{
				displayName: 'Time Limit (Seconds)',
				name: 'timeoutSec',
				type: 'number',
				typeOptions: { minValue: 60 },
				default: 3600,
				description: 'How long the sandbox runs before it stops',
			},
			{
				displayName: 'Use Stored Keys',
				name: 'storedKeys',
				type: 'string',
				default: '',
				description:
					'Comma-separated names of keys stored in Quiet Robot that the sandbox may use without ever holding them',
			},
		],
	},
	sandboxIdField('sandbox', ['get', 'destroy', 'pause', 'resume']),
	{
		displayName: 'Status',
		name: 'status',
		type: 'options',
		options: [
			{ name: 'Any', value: '' },
			{ name: 'Paused', value: 'paused' },
			{ name: 'Running', value: 'running' },
			{ name: 'Stopped', value: 'stopped' },
		],
		default: '',
		displayOptions: show('sandbox', ['getAll']),
	},
	{
		displayName: 'Return All',
		name: 'returnAll',
		type: 'boolean',
		default: false,
		description: 'Whether to return all results or only up to a given limit',
		displayOptions: show('sandbox', ['getAll']),
	},
	{
		displayName: 'Limit',
		name: 'limit',
		type: 'number',
		typeOptions: { minValue: 1 },
		default: 50,
		description: 'Max number of results to return',
		displayOptions: { show: { resource: ['sandbox'], operation: ['getAll'], returnAll: [false] } },
	},
];

/* -------------------------------------------------------------------------- */
/* Command and code                                                           */
/* -------------------------------------------------------------------------- */

const runOptions = (resource: string): INodeProperties => ({
	displayName: 'Options',
	name: 'runOptions',
	type: 'collection',
	placeholder: 'Add Option',
	default: {},
	displayOptions: show(resource, ['run']),
	options: [
		{
			displayName: 'Approval Wait (Minutes)',
			name: 'approvalTimeoutMin',
			type: 'number',
			typeOptions: { minValue: 1 },
			default: 30,
			description:
				'When your policy holds a command for a person to approve, how long to wait for them',
		},
		{
			displayName: 'Fail on Error Exit Code',
			name: 'failOnExitCode',
			type: 'boolean',
			default: false,
			description: 'Whether to fail the node when the command exits with a code other than 0',
		},
		{
			displayName: 'Time Limit (Seconds)',
			name: 'timeoutSec',
			type: 'number',
			typeOptions: { minValue: 1 },
			default: 60,
			description: 'How long the command may run',
		},
		{
			displayName: 'Working Directory',
			name: 'cwd',
			type: 'string',
			default: '',
			placeholder: 'e.g. ~/project',
		},
		...(resource === 'code'
			? [
					{
						displayName: 'Keep New Sandbox',
						name: 'keepSandbox',
						type: 'boolean' as const,
						default: false,
						description:
							'Whether to keep the sandbox started for this run instead of deleting it afterwards',
					},
					{
						displayName: 'Template for New Sandbox',
						name: 'template',
						type: 'string' as const,
						default: 'code-interpreter',
						description: 'Used when no sandbox is given',
					},
				]
			: []),
	],
});

export const commandFields: INodeProperties[] = [
	sandboxIdField('command', ['run']),
	{
		displayName: 'Command',
		name: 'command',
		type: 'string',
		typeOptions: { rows: 3 },
		required: true,
		default: '',
		placeholder: 'e.g. ls -la',
		description: "A shell command. Your organization's policy checks it before it runs.",
		displayOptions: show('command', ['run']),
	},
	runOptions('command'),
];

export const codeFields: INodeProperties[] = [
	{
		displayName: 'Sandbox ID',
		name: 'sandboxId',
		type: 'string',
		default: '',
		placeholder: 'Leave empty for a new sandbox',
		description:
			'The sandbox to run in. Leave empty to start a fresh one for this run and delete it afterwards.',
		displayOptions: show('code', ['run']),
	},
	{
		displayName: 'Language',
		name: 'language',
		type: 'options',
		options: [
			{ name: 'Python', value: 'python' },
			{ name: 'JavaScript (Node.js)', value: 'javascript' },
			{ name: 'Bash', value: 'bash' },
		],
		default: 'python',
		displayOptions: show('code', ['run']),
	},
	{
		displayName: 'Code',
		name: 'code',
		type: 'string',
		typeOptions: { rows: 8 },
		required: true,
		default: '',
		placeholder: 'print("hello")',
		description:
			'What it prints is returned as stdout. Print JSON on the last line to get it back as fields.',
		displayOptions: show('code', ['run']),
	},
	runOptions('code'),
];

/* -------------------------------------------------------------------------- */
/* File                                                                       */
/* -------------------------------------------------------------------------- */

export const fileFields: INodeProperties[] = [
	sandboxIdField('file', ['read', 'write', 'list', 'delete']),
	{
		displayName: 'Path',
		name: 'path',
		type: 'string',
		required: true,
		default: '',
		placeholder: 'e.g. report.csv or /home/user/out/chart.png',
		description: 'Relative paths start in the home folder',
		displayOptions: show('file', ['read', 'write', 'delete']),
	},
	{
		displayName: 'Folder',
		name: 'path',
		type: 'string',
		default: '',
		placeholder: 'Home folder when empty',
		displayOptions: show('file', ['list']),
	},
	{
		displayName: 'Return As',
		name: 'returnAs',
		type: 'options',
		options: [
			{ name: 'Text', value: 'text' },
			{ name: 'Binary File', value: 'binary' },
		],
		default: 'text',
		displayOptions: show('file', ['read']),
	},
	{
		displayName: 'Put Output File in Field',
		name: 'binaryPropertyName',
		type: 'string',
		default: 'data',
		required: true,
		hint: 'The name of the output binary field',
		displayOptions: { show: { resource: ['file'], operation: ['read'], returnAs: ['binary'] } },
	},
	{
		displayName: 'Content From',
		name: 'contentFrom',
		type: 'options',
		options: [
			{ name: 'Text', value: 'text' },
			{ name: 'Binary File', value: 'binary' },
		],
		default: 'text',
		displayOptions: show('file', ['write']),
	},
	{
		displayName: 'Text',
		name: 'text',
		type: 'string',
		typeOptions: { rows: 5 },
		default: '',
		displayOptions: { show: { resource: ['file'], operation: ['write'], contentFrom: ['text'] } },
	},
	{
		displayName: 'Input Binary Field',
		name: 'binaryPropertyName',
		type: 'string',
		default: 'data',
		required: true,
		hint: 'The name of the input binary field holding the file',
		displayOptions: { show: { resource: ['file'], operation: ['write'], contentFrom: ['binary'] } },
	},
];

/* -------------------------------------------------------------------------- */
/* Flow                                                                       */
/* -------------------------------------------------------------------------- */

export const flowFields: INodeProperties[] = [
	{
		displayName: 'Flow',
		name: 'flowId',
		type: 'resourceLocator',
		default: { mode: 'list', value: '' },
		required: true,
		modes: [
			{
				displayName: 'From List',
				name: 'list',
				type: 'list',
				typeOptions: { searchListMethod: 'searchFlows', searchable: true },
			},
			{ displayName: 'ID', name: 'id', type: 'string', placeholder: 'e.g. flw_abc123' },
		],
		displayOptions: show('flow', ['run']),
	},
	{
		displayName: 'Wait for It to Finish',
		name: 'wait',
		type: 'boolean',
		default: true,
		description:
			"Whether to wait for the run to end and return its results. Off returns the run at once; use the Quiet Robot Trigger's Run Finished event to pick it up later.",
		displayOptions: show('flow', ['run']),
	},
	{
		displayName: 'Options',
		name: 'flowOptions',
		type: 'collection',
		placeholder: 'Add Option',
		default: {},
		displayOptions: show('flow', ['run']),
		options: [
			{
				displayName: 'Max Wait (Minutes)',
				name: 'waitMin',
				type: 'number',
				typeOptions: { minValue: 1 },
				default: 30,
				description: 'When waiting, return the run as it stands after this long',
			},
			{
				displayName: 'Spending Limit (USD)',
				name: 'budgetUsd',
				type: 'number',
				typeOptions: { minValue: 0, numberPrecision: 2 },
				default: 1,
				description:
					"Stop the run when it has cost this much. The flow's own limit is used when not set.",
			},
			{
				displayName: 'Tags',
				name: 'metadata',
				type: 'fixedCollection',
				typeOptions: { multipleValues: true },
				default: {},
				description: 'Labels saved with the run, such as which workflow started it',
				options: [
					{
						name: 'values',
						displayName: 'Tag',
						values: [
							{ displayName: 'Name', name: 'name', type: 'string', default: '' },
							{ displayName: 'Value', name: 'value', type: 'string', default: '' },
						],
					},
				],
			},
		],
	},
	{
		displayName: 'Run ID',
		name: 'runId',
		type: 'string',
		required: true,
		default: '',
		placeholder: 'e.g. run_abc123',
		displayOptions: show('flow', ['getRun']),
	},
];

/* -------------------------------------------------------------------------- */
/* Browser                                                                    */
/* -------------------------------------------------------------------------- */

export const browserFields: INodeProperties[] = [
	{
		displayName: 'Sandbox ID',
		name: 'sandboxId',
		type: 'string',
		default: '',
		placeholder: 'Leave empty for a new browser',
		description:
			'A browser sandbox (template Agent Browser or Agent Browser (minimal)). Leave empty to start one for this step and delete it afterwards.',
		displayOptions: show('browser', ['openPage', 'runScript']),
	},
	sandboxIdField('browser', ['fillLogin', 'askForHelp'], {
		description: 'The browser sandbox (template Agent Browser or Agent Browser (minimal))',
	}),
	{
		displayName: 'URL',
		name: 'url',
		type: 'string',
		required: true,
		default: '',
		placeholder: 'https://example.com',
		displayOptions: show('browser', ['openPage']),
	},
	{
		displayName: 'URL',
		name: 'url',
		type: 'string',
		default: '',
		placeholder: 'https://example.com',
		description:
			'Opened before your script runs. Leave empty to start on the page the browser is on.',
		displayOptions: show('browser', ['runScript']),
	},
	{
		displayName: 'Script',
		name: 'script',
		type: 'string',
		typeOptions: { rows: 10 },
		required: true,
		default: "page.click('text=More information')\nresult = {'title': page.title()}",
		description:
			'Python using Playwright. `page` is ready to use. Put what you want back in `result` (anything JSON can hold).',
		displayOptions: show('browser', ['runScript']),
	},
	{
		displayName: 'Options',
		name: 'browserOptions',
		type: 'collection',
		placeholder: 'Add Option',
		default: {},
		displayOptions: show('browser', ['openPage', 'runScript']),
		options: [
			{
				displayName: 'Keep New Browser',
				name: 'keepSandbox',
				type: 'boolean',
				default: false,
				description:
					'Whether to keep a browser started for this step, so later steps can use it (its ID is in the output)',
			},
			{
				displayName: 'Max Text Length',
				name: 'maxText',
				type: 'number',
				typeOptions: { minValue: 0 },
				default: 20000,
				description: 'Open Page only: cut the page text to this many characters',
			},
			{
				displayName: 'Normal Chrome',
				name: 'chrome',
				type: 'boolean',
				default: false,
				description:
					'Whether a new browser runs as a normal Chrome, for sites that turn away automated browsers',
			},
			{
				displayName: 'Saved Login',
				name: 'browserLogin',
				type: 'string',
				default: '',
				placeholder: 'e.g. acme-crm',
				description: 'Start a new browser already signed in with this saved login',
			},
			{
				displayName: 'Screenshot',
				name: 'screenshot',
				type: 'boolean',
				default: false,
				description: 'Whether to add a full-page screenshot as a binary field named screenshot',
			},
			{
				displayName: 'Time Limit (Seconds)',
				name: 'timeoutSec',
				type: 'number',
				typeOptions: { minValue: 5 },
				default: 120,
			},
		],
	},
	{
		displayName: 'Saved Login',
		name: 'login',
		type: 'string',
		required: true,
		default: '',
		placeholder: 'e.g. acme-crm',
		description: "Its vault is typed into the page only on one of the login's own https websites",
		displayOptions: show('browser', ['fillLogin']),
	},
	{
		displayName: 'Press Enter After',
		name: 'submit',
		type: 'boolean',
		default: true,
		description: 'Whether to press Enter after the last field',
		displayOptions: show('browser', ['fillLogin']),
	},
	{
		displayName: 'Reason',
		name: 'reason',
		type: 'options',
		options: [
			{ name: 'CAPTCHA', value: 'captcha' },
			{ name: 'Sign In', value: 'sign_in' },
			{ name: 'Other', value: 'other' },
		],
		default: 'captcha',
		displayOptions: show('browser', ['askForHelp']),
	},
	{
		displayName: 'Message',
		name: 'message',
		type: 'string',
		default: '',
		placeholder: 'e.g. Please solve the check on the supplier portal',
		description: 'Shown to the person who helps',
		displayOptions: show('browser', ['askForHelp']),
	},
	{
		displayName: 'Wait (Minutes)',
		name: 'waitMin',
		type: 'number',
		typeOptions: { minValue: 0, maxValue: 30 },
		default: 30,
		description:
			'How long to wait for someone to press Done. 0 returns at once. Requests expire after 30 minutes.',
		displayOptions: show('browser', ['askForHelp']),
	},
];

export const allProperties: INodeProperties[] = [
	resourceField,
	...operationFields,
	...sandboxFields,
	...commandFields,
	...codeFields,
	...fileFields,
	...flowFields,
	...browserFields,
];
