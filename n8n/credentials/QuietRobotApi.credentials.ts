import type {
	IAuthenticateGeneric,
	Icon,
	ICredentialTestRequest,
	ICredentialType,
	INodeProperties,
} from 'n8n-workflow';

export class QuietRobotApi implements ICredentialType {
	name = 'quietRobotApi';

	displayName = 'Quiet Robot API';

	icon: Icon = { light: 'file:../icons/quietrobot.svg', dark: 'file:../icons/quietrobot.dark.svg' };

	documentationUrl = 'https://quietrobot.ai/docs/sandboxes/n8n';

	properties: INodeProperties[] = [
		{
			displayName: 'API Key',
			name: 'apiKey',
			type: 'string',
			typeOptions: { password: true },
			required: true,
			default: '',
			description:
				'Create one on the Quiet Robot dashboard under API keys (quietrobot.ai/app/dashboard/keys)',
		},
		{
			displayName: 'Base URL',
			name: 'baseUrl',
			type: 'string',
			default: 'https://api.quietrobot.ai',
			description: 'Leave as it is unless Quiet Robot gave you another address',
		},
	];

	authenticate: IAuthenticateGeneric = {
		type: 'generic',
		properties: {
			headers: {
				Authorization: '=Bearer {{$credentials.apiKey}}',
			},
		},
	};

	test: ICredentialTestRequest = {
		request: {
			baseURL: '={{$credentials.baseUrl.replace(/\\/$/, "")}}/api/v1',
			url: '/policy',
			method: 'GET',
		},
	};
}
