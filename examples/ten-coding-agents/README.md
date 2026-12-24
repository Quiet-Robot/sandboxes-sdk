# Ten coding agents from one sandbox

Set up one sandbox with T3 Code, Claude Code and Codex. Fork it for every agent. Each fork is a computer of its own,
with its own files and programs, open in T3 Code on your laptop and your phone. Delete the forks when the work is done
and keep the original for next time.

```bash
pip install quietrobot-sandboxes
qr login
git clone https://github.com/Quiet-Robot/sandboxes-sdk && cd sandboxes-sdk/examples/ten-coding-agents
python ten_agents.py start 10 --repo https://github.com/you/your-project
```

The first start makes the original too, and took under three minutes for ten agents when we timed it. After that a start
only forks it, and took under two.

| Command | What it does |
|---|---|
| `python ten_agents.py start 10` | Forks the original into ten agents and prints how to open each one. |
| `python ten_agents.py start 1 --json` | One more agent, as JSON. Your main agent can call this when it wants a helper. |
| `python ten_agents.py setup` | Only makes the original, so you can change it first with `qr shell ten-agents`. Run it again after a long pause to put the tools back. |
| `python ten_agents.py list` | The original and the forks. |
| `python ten_agents.py stop [NAME ...]` | Deletes the forks, or only the ones you name. |
| `python ten_agents.py delete` | Deletes the original too. |

Forks are also deleted by themselves after `--hours` (8 unless you say otherwise). **Push work you want to keep before
then.** Ten agents are ten sandboxes at once, so this needs a card on file.

## Keys

Save your API keys once, and no fork ever holds them:

```bash
qr secrets set ANTHROPIC_API_KEY --allowed-host api.anthropic.com
qr secrets set OPENAI_API_KEY --allowed-host api.openai.com
```

The script uses the ones you have when it makes the original. Without a key, that agent starts signed out, and you sign
in on each fork from T3 Code. Don't sign in on the original with a ChatGPT account and fork it: OpenAI asks for one copy
of that login per machine.

## Reach them with Tailscale, or with a private link

Set `TS_AUTHKEY` and each fork joins your tailnet, where T3 Code on any of your devices can open it:

```bash
read -rs TS_AUTHKEY && export TS_AUTHKEY      # paste the key, press Enter
python ten_agents.py start 10
```

Make the key reusable, ephemeral and tagged, and let your devices reach that tag but not the other way round. The guide
has the policy to paste. Without `TS_AUTHKEY`, each fork gets a private link that opens T3 Code in your browser.

## Files

| File | What it is |
|---|---|
| `ten_agents.py` | The command you run. |
| `setup.sh` | Runs once in the original: installs the tools, points the agents at your saved keys and gets your project. |
| `tools.sh` | Installs Tailscale, and T3 Code and the agents if the template doesn't have them, in the original and in each fork. They stay outside the home folder, which is what a fork copies, so forks start quickly. Every fork gets the versions the original has. |
| `agent.sh` | Runs in each fork: installs the tools, starts T3 Code with an identity of its own and joins your tailnet. |
| `test_ten_agents.py` | Tests that need no key and start nothing. |

Guide: https://quietrobot.ai/docs/sandboxes/examples/ten-coding-agents
