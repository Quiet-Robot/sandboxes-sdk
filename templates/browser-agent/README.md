# Browser agent

Claude drives a real Chromium that runs inside a Quiet Robot sandbox, not on
your machine: a page can't reach your files or your signed-in sessions, and
the sandbox's egress rules decide which sites it may open. Screenshots of each
step are saved to `./shots`.

```sh
pip install -r requirements.txt
export QR_API_KEY=qr_live_...        # Dashboard → API keys
export ANTHROPIC_API_KEY=sk-ant-...
python agent.py "Find today's top story on news.ycombinator.com and summarize the discussion"
```

The first run installs Playwright and Chromium (a few minutes) and saves a
snapshot. Later runs start from that snapshot in seconds; its id is kept in
`.browser-snapshot`.

The browser lives in the sandbox's notebook kernel (`run_code`), so it stays
open between tool calls. Claude gets three tools: `open_page`, `click` and
`fill`. Each returns the page's text and links, which the system prompt tells
Claude to treat as information, never as instructions.

To limit where it may go, replace `egress={"mode": "open"}` with an allowlist,
for example `{"mode": "allowlist", "allow": ["*.wikipedia.org"]}`.

To keep `QR_API_KEY` and `ANTHROPIC_API_KEY` out of shell history and `.env`
files, edit the `op://` item references in `1password.env.example` and run with
1Password CLI v2:

```sh
op run --env-file 1password.env.example -- python agent.py "Find today's top story on news.ycombinator.com and summarize the discussion"
```
