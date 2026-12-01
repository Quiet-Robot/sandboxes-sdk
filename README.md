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

## Repository layout

| Path | What |
| --- | --- |
| `typescript/` | The `@quietrobot/sandboxes` package |
| `python/` | The `quietrobot-sandboxes` package and the `qr` command line |
| `scripts/` | Version, default address and release checks |
| `.github/workflows/` | `check.yml` (every pull request) and `release.yml` (tags) |

## Contributing

Bug reports and pull requests are welcome. Before opening a pull request, run
the same checks as `.github/workflows/check.yml`:

```sh
scripts/check-sdk-release.sh
cd typescript && npx tsc -p . && npm pack --dry-run && cd ..
python -m build python --outdir dist-py && python -m twine check --strict dist-py/*
```
 How releases are
made is in [RELEASING.md](RELEASING.md).

## License

Apache 2.0. See [LICENSE](LICENSE).
