# A terminal in your app

Your page, your design, and a real Linux terminal in it. The page talks to the sandbox directly with a token that
works on that one sandbox. Your API key stays on your server.

```bash
npm install
export QR_API_KEY=qr_live_...      # a key from your dashboard
npm start                          # then open http://localhost:3000
```

Making a token needs a card on file.

| File | What it is |
|---|---|
| `server.mjs` | Your server: holds the API key, starts a sandbox for each person, makes and extends their token. |
| `index.html` | Your page: xterm.js and `@quietrobot/sandboxes/browser`. |

Before you use it for real:

- **Put your own sign-in in `whoIs()`.** The demo makes up a person for each browser, and anyone who can reach the
  server gets a sandbox you pay for. That is why it listens on your own machine only.
- **Give each person a sandbox of their own.** A terminal is full use of the sandbox: its files, its programs and any
  secret you gave it.
- **Set `ORIGIN`** to your site, such as `https://app.example.com`. The token works on no other site's pages.
- **Destroy the sandbox to end everything.** Revoking a token closes its terminals, but a program someone left running
  in the sandbox goes on until the sandbox stops.

Guide: https://quietrobot.ai/docs/sandboxes/terminal-in-your-app
