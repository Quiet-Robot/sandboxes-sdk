# Quiet Robot Sandboxes SDKs

Official clients for [Quiet Robot Sandboxes](https://quietrobot.ai/sandboxes):
governed sandboxes for AI agents. Your policy decides what a sandbox may run
and reach, and commands your rules hold wait for a person to approve them.

| | Install | Docs |
| --- | --- | --- |
| TypeScript / JavaScript | `npm install @quietrobot/sandboxes` | [typescript/](typescript/README.md) |
| Python | `pip install quietrobot-sandboxes` | [python/](python/README.md) |
| `qr` command line | `pipx install quietrobot-sandboxes`, or a standalone binary from [Releases](../../releases) | [python/](python/README.md#command-line) |

You need an API key: sign in, open Dashboard → API keys, then

```sh
export QR_API_KEY=qr_live_...
```

Both SDKs read `QR_API_KEY`, and `QR_BASE_URL` if you need to point them
somewhere else. The full API is described at `/api/v1/openapi.json`.

## Contributing

Bug reports and pull requests are welcome. Run the checks in
`.github/workflows/check.yml` before opening a pull request. How releases are
made is in [RELEASING.md](RELEASING.md).

## License

Apache 2.0. See [LICENSE](LICENSE).
