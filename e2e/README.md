# @quietrobot/e2e

[Quiet Robot Sandboxes](https://quietrobot.ai/sandboxes) browsers for [`e2e`](https://www.npmjs.com/package/e2e):
`web({ browser: quietrobot() })` runs a web target in headless Chromium leased from a sandbox.

`quietrobot()` is a [browser provider](https://e2e.com/docs/reference/web#hosted-browsers).
Each worker slot, or each attempt, gets its own sandbox with Chromium in it. Tests stay
the same. Only the target's `browser` changes.

## Setup

`@quietrobot/e2e` lives in `e2e/` in this repository and is not published to
npm. Build it from a checkout of `sandboxes-sdk`, then install it in your
project alongside the Sandboxes SDK:

```bash
git clone https://github.com/Quiet-Robot/sandboxes-sdk.git
cd sandboxes-sdk && npm ci && npm run build -w typescript -w e2e
```

```bash
npm install --save-dev /path/to/sandboxes-sdk/e2e @quietrobot/sandboxes
```

Build the `e2e` sandbox template in your organization, once (and again after you
update `e2e/`):

```bash
QR_API_KEY=... npx quietrobot-e2e template
```

It builds from [`template/Dockerfile`](template/Dockerfile): `quietrobot/browser`
(Playwright and Chromium), plus `e2e`, `@e2e-dev/web` and `qr-cdp`, which serves
Chromium over CDP. A build takes a few minutes and is billed at Eco rates.

Set the target's `browser` to `quietrobot()`:

```ts title="e2e.config.ts"
import type { E2EConfig } from 'e2e';
import { web } from '@e2e-dev/web';
import { quietrobot } from '@quietrobot/e2e';

export default {
  targets: [
    {
      name: 'quietrobot',
      engine: web({ browser: quietrobot({ egress: { mode: 'allowlist', allow: ['staging.example.com'] } }) }),
      app: { url: 'https://staging.example.com' },
    },
  ],
  workers: 4,
} satisfies E2EConfig;
```

Set `QR_API_KEY` in the environment that `e2e run` starts in, such as a CI
secret ([create a key](https://quietrobot.ai/app/dashboard/keys)). `workers`
sets how many browsers run at the same time.

Without the key, without the template, or on an API error, the lease fails with
that message. In `worker` scope the run ends before any test. In `attempt`
scope only the attempt fails.

## The browser's network

The browser runs in the sandbox, so it reaches only what the sandbox's
[outbound rules](https://quietrobot.ai/docs/sandboxes/network) allow, and
`app.url` must be reachable from the internet. `egress` takes the same rules
as `create()`:

| `egress`                                       | The browser can reach |
| ---------------------------------------------- | --------------------- |
| `{ mode: 'allowlist', allow: ['example.com'] }` | Only these hosts (domains, `*.example.com`, IPs, CIDR ranges). Name every host the app loads from: its API, fonts, scripts. |
| `{ mode: 'open' }`                             | Anywhere. Needs the Pay as you go plan. |
| left out                                       | Your organization's default rules. |

A page that loads a host outside the allowlist sees that request fail, as if
it were offline.

## Options

`quietrobot(options)` takes these, all optional:

| Option          | Default    | Meaning |
| --------------- | ---------- | ------- |
| `scope`         | `'worker'` | One sandbox per worker slot, or per attempt. See [Scopes](#scopes). |
| `egress`        | your org's | The sandbox's outbound rules. See [The browser's network](#the-browsers-network). |
| `template`      | `'e2e'`    | The template to boot: one built from this package's Dockerfile, or your own on top of it. |
| `cpuClass`, `cpus`, `memoryMb`, `region`, `reservationId`, `pool` | the template's | The sandbox's size and placement, as in `create()`. |
| `timeoutSec`    | `3600`     | How long a sandbox may live: the backstop for a run that died before it cleaned up. |
| `env`           |            | Environment for Chromium: `QR_CDP_ARGS` adds Chromium flags, `QR_CDP_WINDOW` sets the window size (default `1280,800`). |
| `metadata`      |            | Tags on every sandbox, beside the run's. |
| `startTimeoutMs`| `120000`   | How long a lease may take, from create to a browser that answers. |
| `sweepAfterMs`  | 2 hours    | The end-of-run sweep also destroys this provider's sandboxes from any run older than this. `0` turns that off. |

`QR_BASE_URL` in the run's environment points the provider at another API.

## Scopes

`scope: 'worker'` keeps one sandbox per worker slot for the run. Each attempt
gets a new browser context on it, as in a local run, so a test never sees
another test's cookies, storage, or permissions.

`scope: 'attempt'` leases a new sandbox for each attempt, retries included.
Each test pays for a sandbox start (a few seconds), and
the [limits of a per-attempt lease](https://e2e.com/docs/reference/web#hosted-browsers)
apply.

## How the browser is reached

`qr-cdp start` runs in the sandbox as it boots: headless Chromium with
DevTools on `127.0.0.1:9222`, and a small gateway on port `9223`. The provider
exposes port 9223 as a private [preview link](https://quietrobot.ai/docs/sandboxes/commands-and-files)
and the lease's `cdpEndpoint` is `wss://<link host>/devtools/browser/<id>`, on the
link's own `*.quietrobot.dev` address.
The link's token is not in the lease: it goes on the CDP handshake as the
`X-QR-Preview-Token` header, resolved in each worker. The gateway passes
requests on with `Host` set to `127.0.0.1` (Chromium refuses DevTools requests
for a domain name), drops `Origin`, and rewrites the WebSocket URLs in `/json`
answers to the preview link. Right after DevTools accepts a WebSocket it sends
one ping frame, so the link's tunnel opens before Chromium has anything to say.

## Downloads

`browser.waitForDownload` works as it does locally, in both scopes. The browser
saves to `/tmp/e2e-downloads` in the sandbox, and the provider reads each file
back through the sandbox's files API into the attempt's artifacts.

## Watch and clean up sandboxes

The reporter logs `browser sandbox <id>` for each lease. The preview link stays
out of the log, since its token opens the browser. Each sandbox carries the
tags `e2e_run`, `e2e_target`, `e2e_slot`, and `e2e_attempt` in `'attempt'`
scope, on top of your `metadata`; the dashboard shows them on the sandbox.

When the run ends, the provider destroys every sandbox tagged with the run and
target, including the sandbox of a worker that died, and any it started more
than `sweepAfterMs` ago. If the run itself dies first, each sandbox ends after
`timeoutSec`.

## Run the whole suite in a sandbox

The same template runs `e2e` itself, so an agent can test an app from inside a
sandbox, browser and all. `e2e` is on `PATH`, and a config anywhere can import
`e2e` and `@e2e-dev/web` without installing them:

```ts
import { Sandboxes } from '@quietrobot/sandboxes';

const sbx = await new Sandboxes().create({ template: 'e2e', egress: { mode: 'allowlist', allow: ['staging.example.com'] } });
await sbx.files.write('/home/sandbox/suite/e2e.config.ts', config);
await sbx.files.write('/home/sandbox/suite/tests/home.e2e.ts', test);
const run = await sbx.exec('cd ~/suite && e2e run', { timeoutMs: 600_000 });
```

A plain `web()` works there: the web engine launches the template's Chromium,
which follows the sandbox's outbound proxy from the environment. To reuse one
browser across runs instead, start it with `qr-cdp start` and attach to it:
`web({ connect: { cdpEndpoint: async () => 'http://127.0.0.1:9222' } })`.

## License

Apache-2.0
