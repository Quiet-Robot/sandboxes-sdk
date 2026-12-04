# @quietrobot/cli

`qr`, the Quiet Robot command line, from npm.

```bash
npx @quietrobot/cli login          # try it without installing
npm install -g @quietrobot/cli     # then: qr login, qr run -- echo hello
```

This package downloads the standalone `qr` for your computer from the matching
[GitHub release](https://github.com/Quiet-Robot/sandboxes-sdk/releases) the first
time it runs, checks it against the release's `SHA256SUMS.txt`, and keeps it in a
cache folder. Node.js 18 or newer. Linux (x64, arm64), macOS (Apple silicon, Intel)
and Windows (x64).

Without npm: `curl -fsSL https://quietrobot.ai/install.sh | sh` (Linux and macOS) or
`irm https://quietrobot.ai/install.ps1 | iex` (Windows PowerShell).

Docs: [quietrobot.ai/docs/sandboxes/cli](https://quietrobot.ai/docs/sandboxes/cli).
