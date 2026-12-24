---
name: preview-web-app
description: Start a web app in a Quiet Robot sandbox and share it on a preview link, private or public, with an optional expiry. Use when the user wants to see, demo or share a running app, try a prototype, or check a page in a real browser without running anything on their machine.
license: Apache-2.0
metadata:
  homepage: https://quietrobot.ai/sandboxes
---

# Preview a web app from a sandbox

Read the `sandboxes` skill first if you haven't: it covers the tools, the
network rules and approvals.

## Steps

1. **Start a sandbox** with a template that fits: `base` for Node.js and
   Python (add pnpm or Bun with `npm install -g pnpm bun`), `coding-agent` when
   something has to compile, `postgres` when the app needs a database. Allow only the package registries and git
   hosts the install needs.
2. **Get the app in**: clone it, write its files, or scaffold it in place.
3. **Install dependencies** (in the background if they're slow).
4. **Start the server in the background** with `run_command` and
   `background: true`. It must listen on `0.0.0.0`, not `127.0.0.1` or
   `localhost`, or the preview link can't reach it:
   - Vite: `npm run dev -- --host 0.0.0.0 --port 5173`
   - Next.js: `npx next dev -H 0.0.0.0 -p 3000`
   - Python: `python3 -m http.server 8000 --bind 0.0.0.0`,
     `uvicorn app:app --host 0.0.0.0 --port 8000`,
     `flask run --host 0.0.0.0 --port 8000`
   Read its output with `get_command` until it says it is listening. If it
   exits, read the error and fix it before going on.
5. **Check it answers** inside the sandbox: `curl -sS -o /dev/null -w "%{http_code}" http://127.0.0.1:<port>/`.
6. **Share it** with `expose_port`:
   - Private (the default): give people the `shareUrl` it returns, a short
     link that signs their browser in. The plain `url` asks them to sign in
     to Quiet Robot. Prefer private.
   - `public: true` only when the user asks for a public page.
   - `expiresIn` (for example `"1h"`, `"24h"`, `"7d"`) when the link is for someone
     else or for a demo, so it stops working on its own.
   - `name` gives the address readable words, such as `"pricing-demo"`.
7. **Give the user the link**, say whether it is private or public and when
   it expires, and that the link stops answering when the sandbox stops at its
   time limit or is paused. A paused sandbox costs no running time and picks
   up where it was with `resume_sandbox`.

## When it doesn't load

- 502 or nothing: the server listens on `localhost` only, on another port,
  or has crashed. Check `get_command` output and `ss -ltnp` in the sandbox.
- Assets fail or redirect loops: set the app's base URL or allowed hosts to
  the preview host (for example Vite `server.allowedHosts`, Django
  `ALLOWED_HOSTS`, Next.js `allowedDevOrigins`).
- WebSockets and hot reload work through the link; if hot reload keeps
  reconnecting, run a production build (`npm run build && npm run preview -- --host 0.0.0.0`).
