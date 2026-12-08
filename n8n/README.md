> **Agent Playground launches on Product Hunt Dec 9:** [get notified or come tell us what you'd build first](https://www.producthunt.com/products/quiet-robot-agent-playground?launch=quiet-robot-agent-playground).

# n8n-nodes-quietrobot

Run code, commands and browser tasks in [Quiet Robot Sandboxes](https://quietrobot.ai/sandboxes) from your n8n workflows, run your Agent Playground flows, and start workflows when something happens in Quiet Robot.

Every sandbox is its own small cloud computer. What runs there can't touch your n8n server, your organization's policy checks every command, and you can watch or step in from the Quiet Robot dashboard.

- [Installation](#installation)
- [Credentials](#credentials)
- [Operations](#operations)
- [Use it from an AI Agent](#use-it-from-an-ai-agent)
- [Trigger](#trigger)
- [Example workflows](#example-workflows)
- [Compatibility](#compatibility)
- [Resources](#resources)

## Installation

In n8n, open **Settings → Community Nodes**, choose **Install**, and enter `n8n-nodes-quietrobot`. See n8n's [community nodes installation guide](https://docs.n8n.io/integrations/community-nodes/installation/) for self-hosted setups.

## Credentials

1. Sign in at [quietrobot.ai](https://quietrobot.ai/app) (the Free plan works) and open **API keys** on the dashboard.
2. Create a key and copy it. It starts with `qr_live_`.
3. In n8n, add a **Quiet Robot API** credential and paste the key. Leave **Base URL** as `https://api.quietrobot.ai`.

n8n checks the key when you save the credential. Use a key with an expiry and a monthly spending limit if you share the workflow.

## Operations

| Resource | Operation | What it does |
|---|---|---|
| Sandbox | Create | Starts a sandbox from a template (Base, Code Interpreter, Agent Browser and more, or one you built). Options for size, region, time limit, allowed websites, environment variables, stored keys and a saved login. |
| Sandbox | Get, Get Many | Reads one sandbox, or lists them by status. |
| Sandbox | Pause, Resume | Pauses a sandbox with its files kept, and resumes it. |
| Sandbox | Destroy | Stops a sandbox and deletes it. |
| Command | Run | Runs a shell command and returns `stdout`, `stderr` and `exitCode`. |
| Code | Run | Runs Python, JavaScript (Node.js) or Bash. Leave **Sandbox ID** empty to run in a fresh sandbox that is deleted afterwards. Print a JSON object on the last line to get it back as `result`. |
| File | Read | Reads a file as text or as an n8n binary file. |
| File | Write | Writes text, or an n8n binary file, into a sandbox. |
| File | List, Delete | Lists a folder, or deletes a file. |
| Flow | Run | Runs a saved Agent Playground flow. By default waits for it to finish and returns its result and files. |
| Flow | Get Run | Reads a run and its results. |
| Browser | Open Page | Opens a web page in the Quiet Robot Agent Browser and returns its title, text and, if you ask, a full-page screenshot. |
| Browser | Run Script | Runs your Playwright (Python) steps on a page. `page` is ready to use; put what you want back in `result`. |
| Browser | Fill Saved Login | Types a saved login's username, password and two-step code into the page. Your workflow never sees them, and they are typed only on the login's own websites. |
| Browser | Ask a Person for Help | Asks the people on your account to take over the browser for a step only a person should do, such as a CAPTCHA, and waits until one presses **Done**. |

**Approvals.** When your organization's policy holds a command for a person to approve, the node waits for the decision (30 minutes by default, set with **Approval Wait**). A denied command fails the node.

**Errors.** A command that exits with an error code still returns its output. Turn on **Fail on Error Exit Code** to stop the workflow instead. n8n's **Continue On Fail** setting works on every operation.

## Use it from an AI Agent

The Quiet Robot node is usable as a tool. Connect it to an **AI Agent** node's **Tool** input, pick an operation such as **Code → Run** or **Browser → Open Page**, and let the model fill the fields with `$fromAI()`. The agent can then run code or read web pages in a sandbox on its own, and your policy still checks each command.

## Trigger

The **Quiet Robot Trigger** node starts a workflow when Quiet Robot sends an event. Pick the events you want, for example:

- **Run Finished**, **Run Failed**: an Agent Playground flow run ended.
- **Browser Help Requested**: a browser agent needs a person, for example to post the request in your team chat.
- **Approval Requested**: a command is waiting for a person to approve it.
- **Sandbox Created**, **Sandbox Stopped** and more.

When you activate the workflow, the node adds a webhook to your Quiet Robot account, and removes it when you deactivate the workflow. Every request is signed, and the node drops any request whose signature doesn't match.

Quiet Robot sends events only to public `https` addresses, so the trigger needs an n8n the internet can reach (n8n Cloud, or a self-hosted n8n with `WEBHOOK_URL` set to its public address).

## Example workflows

**Analyze a CSV that arrives by email.** Gmail Trigger → Quiet Robot (**File → Write**, from the attachment) → Quiet Robot (**Code → Run**, Python with pandas) → Slack.

**Check a supplier portal every morning.** Schedule Trigger → Quiet Robot (**Sandbox → Create**, template Agent Browser, saved login `supplier-portal`, Keep it) → Quiet Robot (**Browser → Run Script**) → Quiet Robot (**Sandbox → Destroy**). If the site shows a check meant for people, add **Browser → Ask a Person for Help** before the script.

**Let an agent write and test code.** Chat Trigger → AI Agent with the Quiet Robot node as a tool (**Code → Run**).

**Send flow results to a sheet.** Quiet Robot Trigger (**Run Finished**) → Google Sheets (append the run's output).

## Compatibility

Built and tested with n8n 2.x. Needs Node.js 20 or later.

## Resources

- [Quiet Robot n8n guide](https://quietrobot.ai/docs/sandboxes/n8n)
- [Sandboxes docs](https://quietrobot.ai/docs/sandboxes) and [API reference](https://quietrobot.ai/docs/sandboxes/api-reference)
- [n8n community nodes](https://docs.n8n.io/integrations/#community-nodes)

## License

[MIT](LICENSE.md)
