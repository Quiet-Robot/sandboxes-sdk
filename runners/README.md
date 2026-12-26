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

**Public repositories:** as on GitHub's own runners, pull requests from forks
run on a new connection like any job, with the connection's own sudo and network
settings (GitHub asks you to approve a first-time contributor's run and gives
fork pull requests no secrets). Set `forkPullRequests` to `block` to skip them.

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

## See what it cost

```bash
qr runners savings        # last 30 days: jobs, minutes, cost, GitHub's price, the saving
qr runners jobs --limit 20
```

Or `qr.githubRunners.summary()` / `qr.github_runners.summary()` in the SDKs,
and the `github_runners_report` tool in the MCP server.

## Sizes

| `runs-on` | Machine |
| --- | --- |
| `quietrobot` | the pool's default (2 vCPU) |
| `quietrobot-2cpu`, `-4cpu`, `-8cpu`, `-16cpu` | that many vCPUs, 4 GB of memory each where the CPU class allows |
| `quietrobot-performance` | performance CPUs, the pool's default count |
| `quietrobot-performance-4cpu` | 4 performance vCPUs, 16 GB |
| `quietrobot-ultra` | the fastest: 4 vCPUs, 16 GB, a 64 GB disk |
| `quietrobot-ultra-disk32gb` | the same, and at least a 32 GB disk if the job has to run on performance CPUs instead |
| `quietrobot-kvm` | performance CPUs and `/dev/kvm`, for virtual machines: the pool's default count, brought to 2, 4 or 8 vCPUs |
| `quietrobot-kvm-2cpu`, `-4cpu`, `-8cpu` | the same with that many vCPUs, 4 GB of memory each |

A job that names no CPU class runs on eco CPUs. Free, Pay as you go and Pro all
have every class, up to 8 vCPUs (`quietrobot-kvm` needs a card on file). When no Ultra machine is
free, the job runs on 4 performance vCPUs instead, is billed as performance and
says so at the top of its log.

A job can also ask for `self-hosted`, `linux` and `x64`, plus any extra labels
you give the pool (`"labels": ["big-disk"]`). Jobs asking for labels the pool
doesn't have are left for your other runners.

### Virtual machines and the Android emulator

`quietrobot-kvm` costs the same as performance CPUs of its size. It is the only
label with `/dev/kvm`, and when no such machine is free the job waits for one.

The job doesn't start, and the dashboard says why, when there is no card on
file, when the pool has a template of its own, or when its region
is set to anything but North America East (`na-east` or `us-east-1`).

The runner has no Java and no Android SDK, so set both up before the emulator:

```yaml
jobs:
  android:
    runs-on: quietrobot-kvm-4cpu
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-java@v5
        with: { distribution: temurin, java-version: 17 }
      - uses: android-actions/setup-android@v4
      - uses: reactivecircus/android-emulator-runner@v2
        with: { api-level: 30, arch: x86_64, script: ./gradlew connectedCheck }
```

The job has a network of its own, so `sudo` can make what Firecracker needs to
give its guests one: TAP devices, bridges and NAT rules. What leaves it follows
the same outbound rules as the rest of the job. A container can make them too:
`docker run --device /dev/kvm --device /dev/net/tun --cap-add NET_ADMIN`.

What doesn't work there: libvirt, and changing `net.core.somaxconn`, which stays
at 4096.

A virtual machine's own connections need open internet: `egress.mode` on `open`,
`egress.baseline` on `off` (for the pool and in the repository's
`.github/quietrobot.yml`), and no domain on your organization's always-block
list. With any other setting, web traffic goes through a proxy that a virtual
machine doesn't use.

## Network

Like GitHub's own runners, a connection has **open internet** by default, with
or without a card. Private networks, the host and other sandboxes stay blocked. To restrict outbound, set `egress.mode` to
`allowlist`: runners then reach GitHub (including Actions logs, artifacts and
caches), GitHub's container registry, the common package sites (PyPI, npm,
Debian) and the hosts you add:

```bash
curl -X PATCH https://api.quietrobot.ai/api/v1/github-runners/ghr_... \
  -H "Authorization: Bearer $QR_API_KEY" -H "Content-Type: application/json" \
  -d '{"egress": {"mode": "allowlist", "allow": ["crates.io", "*.crates.io", "proxy.golang.org"]}}'
```

Set `"mode": "open"` to go back to the whole internet.

## What's on the runner

Every label above runs the `github-runner` template: Ubuntu 26.04 with Docker,
Python 3, Node.js, git, the GitHub CLI, build-essential, ripgrep and uv, plus
GitHub's runner.
Actions such as `actions/setup-node`, `setup-python` and `setup-go` download
what they need as usual.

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

Steps can use `sudo` (such as `sudo apt-get install`), as on GitHub's own
runners. Turn it off for a pool with `"allowSudo": false`. Only a person signed
in to the dashboard can turn it back on; an API key can't. Root stays inside the job's own
microVM: it can't change the network rules or reach other jobs.

### Not supported yet

- Windows, macOS and Arm runners.
- GitHub Enterprise Server.

## Price

Billed by the second while the job runs, at the usual
[Sandboxes prices](https://quietrobot.ai/pricing). GitHub rounds every job up
to a whole minute.

At list prices on 2026-12-26, Linux x64:

| Size | Quiet Robot (performance CPUs) | GitHub-hosted |
| --- | --- | --- |
| 2 vCPU, 8 GB | $0.0036 a minute | $0.006 a minute |
| 4 vCPU, 16 GB | $0.0072 a minute | $0.012 a minute |
| 8 vCPU, 32 GB | $0.0144 a minute | $0.022 a minute |
| 16 vCPU, 64 GB | $0.0288 a minute | $0.042 a minute |

On standard CPUs, 2 vCPU with 8 GB is $0.002 a minute. `quietrobot-ultra` is
$0.010 a minute.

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
`cpuClass`, `cpus`, `region`, `egress`, `maxRunners` (runners at once, as
many as your plan allows by default), `jobTimeoutSec` (default 6 hours, or your
plan's session length if that is shorter),
`standbyRunners` (0 to 2 fresh, already registered runners kept waiting for each
of the 2 and 4 vCPU sizes in your most recently active private repository, so a
job starts in about a second; each takes one job and is replaced; needs a paid
plan with a card; you pay for them while they wait, by the second), `enabled`, `allowSudo`
(dashboard only) and `token`.

## If a job stays queued

- Check the pool's `lastEventAt`: no events means the webhook isn't reaching
  us (check its *Recent Deliveries* on GitHub).
- Check `lastError` and the job's `error`: a token without the right
  permission, a plan limit, or a template that doesn't exist.
- The pool starts at most `maxRunners` at once, and never more than your
  plan's sandboxes at once; other jobs wait their turn.
- An organization pool registers runners in the *Default* runner group. If
  you limited that group to some repositories, others can't use the runners.
