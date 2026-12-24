# Quiet Robot Sandbox GitHub Action

Runs your tests, a build or an AI agent task in a Quiet Robot sandbox instead
of on the runner: a fresh Linux microVM per run, with your organization's
network rules, secrets that never enter the sandbox, approvals for commands a
rule holds, and every command in the audit log.

The action copies your checkout in, runs the command there, copies any
results back, and destroys the sandbox. The step fails with the command's exit
code.

What is copied in: the folder in `upload` (default `.`), without a top-level
`.git`, `node_modules`, `.venv` or `__pycache__`, and without files that
commonly hold secrets (`.env`, `.npmrc`, `.pypirc`, `.netrc`, `*.pem`, `*.key`,
`id_*` private keys). The step's log names what was left out. Set
`include-secrets: true` to copy those too. Check out with `persist-credentials: false` so the job's token is not
left in `.git/config` on the runner.

## Run tests

```yaml
on: [pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - uses: Quiet-Robot/sandboxes-sdk/action@v0
        with:
          api-key: ${{ secrets.QR_API_KEY }}
          setup: pip install -r requirements.txt
          run: pytest -q --junitxml=report.xml
          allow: pypi.org, files.pythonhosted.org
          download: work/report.xml:report.xml
```

## Run an agent task

Store the model key as a Quiet Robot secret (Dashboard → Secrets) so the agent
can call the model but never sees the key, then:

```yaml
      - uses: Quiet-Robot/sandboxes-sdk/action@v0
        with:
          api-key: ${{ secrets.QR_API_KEY }}
          secrets: ANTHROPIC_API_KEY
          allow: api.anthropic.com, registry.npmjs.org
          # The copy in the sandbox has no .git, so commit a starting point to diff against.
          setup: |
            npm ci
            git init -q && git add -A
            git -c user.name=ci -c user.email=ci@example.com commit -qm start
          run: npx tsx scripts/fix-lint.ts && git add -A && git diff --cached > agent.patch
          download: work/agent.patch:agent.patch
          timeout: 1800
      - run: git apply agent.patch && git diff --stat
```

## Inputs

| Input | Default | |
| --- | --- | --- |
| `api-key` | | Required. A Quiet Robot API key, from a repository secret |
| `run` | | Required. The shell command |
| `setup` | | A command to run first (installs and the like) |
| `upload` | `.` | Local folder or file to copy in; the command runs in it. Empty copies nothing |
| `upload-to` | `work` | Where it goes, relative to `/home/sandbox` |
| `download` | | Paths to copy back afterwards, one per line, as `remote` or `remote:local` |
| `egress` | your policy's default | `deny`, `allowlist` or `open` |
| `allow` | | Domains, IPs or CIDR ranges the sandbox may reach (comma or newline separated) |
| `secrets` | | Names of stored Quiet Robot secrets to use through the gateway |
| `env` | | `KEY=VALUE` lines for the command |
| `template`, `region`, `cpus`, `memory-mb` | | Sandbox size and place |
| `timeout` | `900` | The command's time limit in seconds |
| `session-timeout` | `1800` | The sandbox's lifetime in seconds |
| `keep` | `false` | `true` leaves the sandbox running afterwards |
| `base-url` | | The API address, if not the hosted service |

Output: `exit-code`, the command's exit code.

The runner needs Python 3.9 or newer, which every GitHub-hosted runner has.

Licensed under Apache 2.0.
