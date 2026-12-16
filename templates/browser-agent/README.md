# Browser agent

Claude drives a real Chromium inside Quiet Robot's `browser-agent` Firecracker
microVM—connecting straight to the warm `qr-browser` in seconds instead of
installing Playwright on first boot.

It combines:

- **Quiet Robot Agent Browser governance**: Firecracker microVM isolation, warm
  ordinary-Chrome mode, microVM egress allowlists, private Watch live view with
  Take control (`port 9300`), saved logins + server-side credential vault
  (`fill_login`), human help handoffs (`ask_for_help`), and budget-gated Privacy
  card checkout (`request_purchase` -> `fill_approved_card` -> `record_receipt`).
- **Chrome DevTools automation & debugging patterns**: interactive accessibility
  snapshots with ephemeral element `uid`s (`e1`, `e2`, ...), multi-page `page_id`
  targeting, clean-slate `isolated_context` tabs, batched `fill_form`, network
  request/header inspection, console logs (with CDP filter status reporting),
  and computed CSS styles.
- **Parallel browser subagents**: run multiple independent tasks simultaneously
  across isolated microVMs (`--task` or `--tasks-file`), with sandboxed file
  staging (`--stage`), `browser_identity` preflight warnings, optional
  `--humanize` input planning, and a runtime-observed verification ledger
  (`shots/ledger.json`) recording actual final URLs, origins, and screenshot
  SHA-256 digests separately from untrusted page body content.

## Quick start

```sh
pip install -r requirements.txt
# For funded checkout, --humanize, and browser_identity before 0.5.1 is published on PyPI,
# install the local SDK from a repository checkout instead:
#   pip install -e ../../python
export QR_API_KEY=qr_live_...        # Dashboard -> API keys
export ANTHROPIC_API_KEY=sk-ant-...
python agent.py "Find today's top story on news.ycombinator.com and summarize the discussion"
```

## Parallel subagents with domain allowlists

Fan out across multiple sites concurrently—each task gets its own Firecracker
microVM and clean browser state:

```sh
python agent.py \
  --task 'Find the top 3 2022 RAV4 Hybrid listings under $30k on cars.com' \
  --task 'Find the top 3 2022 RAV4 Hybrid listings under $30k on autotrader.com' \
  --allow cars.com --allow www.cars.com \
  --allow autotrader.com --allow www.autotrader.com \
  --max-concurrency 4
```

## Secret injection (1Password CLI or Doppler)

To keep `QR_API_KEY`, `ANTHROPIC_API_KEY`, and optional card references out of
shell history and `.env` files, edit the `op://` item references in
`1password.env.example` and run with 1Password CLI v2:

```sh
op run --env-file 1password.env.example -- \
  python agent.py "Find today's top story on news.ycombinator.com and summarize the discussion"
```

To sync a website Login item from 1Password into a Quiet Robot saved login for
`--login`:

```sh
op run --env-file 1password.env.example -- \
  qr logins vault acme-portal --from-1password "Acme Portal"
```

Or inject the same variables through Doppler (`doppler.env.example`):

```sh
doppler run -- python agent.py "Find today's top story on news.ycombinator.com and summarize the discussion"
```

## Give the browser agent a $15 spending budget (Privacy card + human approval)

Load a single-session spending cap (for example `$15`) enforced at three layers:

1. **Sandbox purchase budget** (`--budget-usd 15` -> `PUT /sandboxes/{id}/browser-budget`),
   which an API key can only tighten, never raise. Every purchase waits for a
   person on the Approvals page (an API key cannot grant itself auto-approval).
2. **Checkout approval gate** (`request_purchase`), which captures a live
   checkout screenshot and pauses for human approval before payment.
3. **Server-side Privacy card fill** (`fill_approved_card` -> `POST /sandboxes/{id}/browser-fill-card`),
   which types the merchant-locked virtual card masked as dots directly into the
   verified HTTPS checkout page—the PAN and CVV never enter the model context,
   prompt, or screenshots—followed by `record_receipt` overcharge detection.

Note: only server-side card fill is gated by `fill_approved_card`; on a site
with a previously stored payment method, a normal click could still submit an
order unless you restrict domains or watch live. Element `uid`s (`e1`, `e2`, ...)
are regenerated on each `take_snapshot`.

Keep API keys and your Privacy card reference in Doppler (`doppler.env.example`)
or 1Password (`1password.env.example`) and run:

```sh
doppler run -- python agent.py \
  --budget-usd 15 \
  --merchant shop.example.com \
  --allow shop.example.com \
  --live \
  'Buy one USB-C cable under $15 on shop.example.com and report the order number'
```

If a merchant requires Apple Pay, Google Pay, SAML SSO, or a CAPTCHA—or if no
virtual card is attached—the agent pauses and calls `ask_for_help`, exposing the
private Watch live link so a person can Take control and finish that step.

## File staging, saved logins, and humanized input

```sh
# Stage local files into /home/sandbox/.qr-browser-staging (path-traversal blocked)
python agent.py --stage ./resume.pdf --login acme-portal --live --humanize \
  "Upload resume.pdf to my profile on acme-portal"
```

## Tests

```sh
python3 -m unittest discover -s tests -v
```
