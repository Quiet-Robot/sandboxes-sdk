# Run GitHub Actions jobs on Quiet Robot Sandboxes

Every job gets its own fresh Linux microVM. The VM runs GitHub's own runner
for that one job and is destroyed when the job ends, so nothing carries over
from one job to the next. You pay by the second for the time the job runs.

```yaml
jobs:
  test:
    runs-on: quietrobot          # or quietrobot-4cpu, quietrobot-performance-8cpu
    steps:
      - uses: actions/checkout@v4
      - run: npm ci && npm test
```

## Set it up in one click

1. On the dashboard, open **GitHub runners** and choose **Install the GitHub App**.
2. On GitHub, pick your account or organization and the repositories. Personal
   accounts work too.
3. Change `runs-on: ubuntu-latest` to `runs-on: quietrobot` in a workflow.

No token to make and no webhook to paste. The page then shows every job, what
it cost, and what GitHub's own runners would have charged for the same job.
Pick which repositories run jobs on the connection's settings page, or with
`PATCH /api/v1/github-runners/{id}` and `"repositories": ["acme/app"]`.

**Public repositories:** pull requests from forks don't get a runner, because
anyone on GitHub can open one. You can let them run from the connection's
settings; they then run without sudo and reach only GitHub and package sites.

## Or connect with a token (5 minutes)

For GitHub Enterprise setups, or when you can't install apps.

### 1. Make a GitHub token

A [fine-grained personal access token](https://github.com/settings/personal-access-tokens/new)
that can manage self-hosted runners:

- **One repository:** pick the repository, then *Repository permissions →
  Administration: Read and write*.
- **A whole organization:** pick the organization as the resource owner, then
  *Organization permissions → Self-hosted runners: Read and write*.

Quiet Robot keeps the token encrypted on its servers and uses it only to
register one runner per job. It never enters a sandbox.

### 2. Make a runner pool

```bash
curl -X POST https://api.quietrobot.ai/api/v1/github-runners \
  -H "Authorization: Bearer $QR_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"repository": "acme/app", "token": "github_pat_..."}'
```

Use `"organization": "acme"` instead of `repository` for every repository in
an organization. The answer has a `webhookUrl` and a `webhookSecret`. The
secret is shown once.

### 3. Add the webhook on GitHub

In the repository (or organization): **Settings → Webhooks → Add webhook**.

- Payload URL: the `webhookUrl`
- Content type: `application/json`
- Secret: the `webhookSecret`
- Events: *Let me select individual events* → **Workflow jobs** only

GitHub sends a ping; the pool's `lastEventAt` shows it arrived.

### 4. Use it

Put `runs-on: quietrobot` in a job. That's it.

## Move a repository's workflows

`qr runners migrate` reads the workflow files in `.github/workflows` and
changes the `runs-on` labels it knows. It needs no API key.

```bash
qr runners migrate            # show what would change; nothing is written
qr runners migrate --write    # edit the files in place
qr runners migrate --pr       # edit, then open a pull request with your own git and gh
```

Give it a folder to work on another checkout: `qr runners migrate ../app`.

| `runs-on` | Becomes |
| --- | --- |
| `ubuntu-latest`, `ubuntu-24.04` | `quietrobot` |
| `ubuntu-latest-4-cores`, `ubuntu-24.04-8-cores` and the like (2, 4, 8 or 16 cores) | `quietrobot-performance-4cpu`, `quietrobot-performance-8cpu`, ... |

Only the label changes: comments, quotes, indentation and line endings stay
as they were. When a job has `runs-on: ${{ matrix.os }}` and the matrix lists
its systems, the Ubuntu entries in that list change and the others stay.

Jobs it leaves alone are listed with the reason: macOS, Windows and Arm
runners, `ubuntu-22.04` and `ubuntu-20.04` (pinned to an older Ubuntu),
self-hosted runners that aren't ours, runner groups, and a `runs-on` set by an
expression it can't follow.

It also warns about jobs it moved (or found already on `quietrobot`) that ask
for something a runner can't give, so you check them after the merge, not
when they fail:

| It sees | It says |
| --- | --- |
| `/dev/kvm`, `enable-kvm`, an Android emulator action | needs hardware virtualization, which runners don't have |
| `--privileged`, `--cap-add`, `--security-opt`, `--device` | asks Docker for privileges; Docker on a runner runs without them |
| QEMU setup, `--platform linux/arm64` builds | emulated builds need privileges Docker on a runner doesn't have |
| an image from `quay.io`, `gcr.io`, `mcr.microsoft.com`, `public.ecr.aws` and similar | that registry isn't on the default allowlist: add it in the connection's egress settings |
| `systemctl start`, `service x start` | nothing runs as a system service; use a `services:` container |
| Android SDK, Swift, Julia, Haskell, Miniconda, Homebrew, vcpkg, minikube, Podman, Packer, Pulumi, Ansible, Bazel | not in the runner image; the job has to install it |
| `sudo` | works only when the connection allows sudo |

`services:`, `container:` and Docker actions are not in this list: they run.
The warnings are in the text, in `--json` (`warnings`) and in the pull
request's description, and never change a file.

`--pr` makes the branch `chore/quietrobot-runners`, commits the edit, pushes
it and opens the pull request. It stops before changing anything when `git` or
`gh` is missing, the folder isn't a git repository, or there are uncommitted
changes. `--json` prints the report for a script.

`--fallback` writes `runs-on: ${{ vars.CI_RUNS_ON || 'quietrobot' }}` in place
of the bare label, so a variable can move the jobs back to GitHub's runners.
Jobs with a size (`quietrobot-performance-4cpu`) and matrix entries keep the
plain label, because one variable can't carry several sizes; the report says
which.

## Keep a way back

Write the label through a variable, and one setting moves the jobs back to
GitHub's runners with no pull request:

```yaml
jobs:
  test:
    runs-on: ${{ vars.CI_RUNS_ON || 'quietrobot' }}
```

With no variable set, the job runs on `quietrobot`. Set the repository or
organization variable `CI_RUNS_ON` to `ubuntu-latest` (**Settings → Secrets
and variables → Actions → Variables**) and every job written this way runs on
GitHub's runners from its next run. Delete the variable to come back.
`qr runners migrate --fallback` writes this form for you.

## See what it cost

```bash
qr runners savings        # last 30 days: jobs, minutes, cost, GitHub's price, the saving
qr runners jobs --limit 20
```

Or `qr.githubRunners.summary()` / `qr.github_runners.summary()` in the SDKs,
and the `github_runners_report` tool in the MCP server.

A row with the status `idle` is not a job: it is a runner that was started and
got no job, because its job ran on another runner or was withdrawn. It has no
error and isn't counted as a job; the summary counts these in `idleRunners`.

## Sizes

| `runs-on` | Machine |
| --- | --- |
| `quietrobot` | the pool's default (2 vCPU) |
| `quietrobot-2cpu`, `-4cpu`, `-8cpu`, `-16cpu` | that many vCPUs, 4 GB of memory each where the CPU class allows |
| `quietrobot-performance` | performance CPUs, the pool's default count |
| `quietrobot-performance-4cpu` | 4 performance vCPUs, 16 GB |

Performance CPUs are the ones to use for builds and test suites, and new
pools use them when your plan includes them. How many vCPUs you can use
depends on your plan.

A job can also ask for `self-hosted`, `linux` and `x64`, plus any extra labels
you give the pool (`"labels": ["big-disk"]`). Jobs asking for labels the pool
doesn't have are left for your other runners.

## Network

Runners can reach GitHub (including Actions logs, artifacts and caches),
GitHub's container registry, and the common package sites (PyPI, npm, Debian).
Add what your jobs need on top:

```bash
curl -X PATCH https://api.quietrobot.ai/api/v1/github-runners/ghr_... \
  -H "Authorization: Bearer $QR_API_KEY" -H "Content-Type: application/json" \
  -d '{"egress": {"mode": "allowlist", "allow": ["crates.io", "*.crates.io", "proxy.golang.org"]}}'
```

Or `"mode": "open"` for the whole internet (Pay as you go).

## What's on the runner

The `github-runner` template: Debian 12 with Python 3, Node.js, git, the
GitHub CLI, build-essential, ripgrep and uv, plus GitHub's runner. Actions
such as `actions/setup-node`, `setup-python` and `setup-go` download what they
need as usual.

Need more on every runner? Build your own template on top of it and give the
pool its name:

```dockerfile
FROM quietrobot/github-runner
RUN sudo apt-get update && sudo apt-get install -y libpq-dev
```

```bash
curl -X PATCH .../api/v1/github-runners/ghr_... -d '{"template": "my-runner"}' ...
```

### sudo

Steps that use `sudo` (such as `sudo apt-get install`) need root inside the
VM. Your organization's policy holds sudo for a person by default, so a pool
starts with it off. A person signed in to the dashboard can turn it on for a
pool (`"allowSudo": true`); an API key can't. Root stays inside the job's own
microVM: it can't change the network rules or reach other jobs.

### Not supported yet

- Docker: `container:` jobs, `services:` containers and Docker-based actions.
- Windows, macOS and Arm runners.
- GitHub Enterprise Server.

## Price

Billed by the second while the job runs, at the usual
[Sandboxes prices](https://quietrobot.ai/pricing). GitHub rounds every job up
to a whole minute.

At list prices on 2026-12-04, Linux x64:

| Size | Quiet Robot (performance CPUs) | GitHub-hosted |
| --- | --- | --- |
| 2 vCPU, 8 GB | $0.0032 a minute | $0.006 a minute |
| 4 vCPU, 16 GB | $0.0064 a minute | $0.012 a minute |
| 8 vCPU, 32 GB | $0.0128 a minute | $0.022 a minute |
| 16 vCPU, 64 GB | $0.0256 a minute | $0.042 a minute |

GitHub's prices are from its
[Actions runner pricing](https://docs.github.com/en/billing/reference/actions-runner-pricing)
page. Standard GitHub-hosted runners are free for public repositories.

## Watching and stopping

```bash
# The pool and its latest jobs (queued, waiting, running, done, cancelled, failed)
curl https://api.quietrobot.ai/api/v1/github-runners/ghr_... -H "Authorization: Bearer $QR_API_KEY"

# Pause the pool (new jobs are left for other runners), or remove it
curl -X PATCH .../ghr_... -d '{"enabled": false}' ...
curl -X DELETE .../ghr_... ...

# A new webhook secret (paste it into GitHub)
curl -X POST .../ghr_.../rotate-secret ...
```

Every runner is a sandbox in your dashboard, named `qr-ghj_...`, with the
repository and job id in its metadata, and its network use in the audit log.

Settings you can change with `PATCH`: `name`, `labels`, `template`,
`cpuClass`, `cpus`, `region`, `egress`, `maxRunners` (runners at once, default
5), `jobTimeoutSec` (default 3600, up to your plan's session length),
`enabled`, `allowSudo` (dashboard only) and `token`.

## If a job stays queued

- Check the pool's `lastEventAt`: no events means the webhook isn't reaching
  us (check its *Recent Deliveries* on GitHub).
- Check `lastError` and the job's `error`: a token without the right
  permission, a plan limit, or a template that doesn't exist.
- The pool starts at most `maxRunners` at once, and never more than your
  plan's sandboxes at once; other jobs wait their turn.
- An organization pool registers runners in the *Default* runner group. If
  you limited that group to some repositories, others can't use the runners.
