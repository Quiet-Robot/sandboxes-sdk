#!/usr/bin/env bash
# Set one version for every package: the TypeScript SDK, the MCP server, the
# agent adapters, the Python SDK and the qr CLI (and its npm launcher).
#
#   scripts/set-sdk-version.sh 0.2.0
set -euo pipefail
v="${1:-}"
if [[ ! "$v" =~ ^[0-9]+\.[0-9]+\.[0-9]+([-.]?(a|b|rc|alpha|beta)\.?[0-9]+)?$ ]]; then
  echo "usage: $0 X.Y.Z   (optionally X.Y.Z-rc.1)" >&2
  exit 1
fi
cd "$(dirname "$0")/.."
for f in typescript/package.json mcp/package.json ai/package.json cli-npm/package.json; do
  sed -i.bak -E "0,/\"version\": \"[^\"]+\"/s//\"version\": \"$v\"/" "$f"
  # The MCP server and the adapters need the SDK of the same release.
  sed -i.bak -E "s/\"@quietrobot\/sandboxes\": \"[^\"]+\"/\"@quietrobot\/sandboxes\": \"^$v\"/" "$f"
  rm -f "$f.bak"
done
# e2e's caret devDependency (its peer range has no caret and stays wide).
sed -i.bak -E "s/(\"@quietrobot\/sandboxes\": )\"\^[^\"]+\"/\1\"^$v\"/" e2e/package.json
rm -f e2e/package.json.bak
sed -i.bak -E "s/export const VERSION = \"[^\"]+\";/export const VERSION = \"$v\";/" mcp/src/server.ts
rm -f mcp/src/server.ts.bak
sed -i.bak -E "s/^export const SDK_VERSION = \"[^\"]+\";/export const SDK_VERSION = \"$v\";/" typescript/src/index.ts
rm -f typescript/src/index.ts.bak
sed -i.bak -E "s/^__version__ = \".*\"/__version__ = \"$v\"/" python/src/quietrobot_sandboxes/__init__.py
rm -f python/src/quietrobot_sandboxes/__init__.py.bak
if [ -f package-lock.json ] && command -v npm >/dev/null 2>&1; then
  npm install --package-lock-only --no-audit --no-fund --ignore-scripts >/dev/null
fi
grep -n '"version"' typescript/package.json mcp/package.json ai/package.json cli-npm/package.json
grep -n '"@quietrobot/sandboxes"' mcp/package.json ai/package.json
grep -n '^export const VERSION' mcp/src/server.ts
grep -n '^export const SDK_VERSION' typescript/src/index.ts
grep -n '^__version__' python/src/quietrobot_sandboxes/__init__.py
