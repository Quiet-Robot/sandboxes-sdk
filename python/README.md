# quietrobot-sandboxes (Python)

Python client and `qr` command-line tool for Quiet Robot Sandboxes. It needs
Python 3.9 or newer and has no dependencies beyond the standard library.

```sh
pip install quietrobot-sandboxes   # or: pipx install quietrobot-sandboxes, for just the qr command
export QR_API_KEY=qr_live_...      # create one under Dashboard → API keys
```

## Library

```python
from quietrobot_sandboxes import Sandboxes, CommandDeniedError

qr = Sandboxes()  # reads QR_API_KEY, and QR_BASE_URL if set

with qr.create(egress={"mode": "allowlist", "allow": ["pypi.org"]}, timeout_sec=600) as sbx:
    sbx.files.write("/home/user/hello.py", "print('hello')")
    run = sbx.exec("python3 /home/user/hello.py")
    print(run["exitCode"], run["stdout"])

    try:
        sbx.exec("curl https://example.com")  # waits if a policy rule holds it
    except CommandDeniedError as e:
        print("denied:", e)
# leaving the block destroys the sandbox
```

Other calls: `qr.get(id)`, `qr.list()`, `sbx.pause()`, `sbx.resume()`,
`sbx.snapshot(name)`, `qr.create(snapshot_id=...)`, `sbx.set_timeout(sec)`,
`sbx.files.read/list/remove`, `sbx.executions()`, `sbx.audit()`, `qr.audit()`,
`qr.usage()`, `qr.snapshots()`, `qr.reservations()`.

Each client keeps one connection open per thread and reuses it, so only the
first call pays for connecting. `qr.close()` closes it. Requests honor
`HTTPS_PROXY` and `NO_PROXY`.

Errors raise `SandboxesError` with `.status`, `.code` and `.message`. A 429
from the rate limit also sets `.retry_after` in seconds.

## Command line

```sh
qr create --egress allowlist --allow pypi.org --timeout 600   # prints the id
qr exec sbx_123 python3 -c "'print(42)'"
qr put sbx_123 ./data.csv /home/user/data.csv
qr cat sbx_123 /home/user/out.txt
qr files sbx_123 /home/user
qr pause sbx_123 && qr resume sbx_123
qr snapshot sbx_123 --name with-deps
qr ls --status running
qr audit sbx_123
qr usage
qr rm sbx_123
```

`qr exec` exits with the command's exit code and waits when a command needs
approval (`--no-wait` returns at once). Add `--json` after any command for
machine-readable output. The full API is described at `/api/v1/openapi.json`.

Standalone `qr` binaries for Linux, macOS and Windows, which need no Python,
are attached to each release.

Licensed under Apache 2.0.
