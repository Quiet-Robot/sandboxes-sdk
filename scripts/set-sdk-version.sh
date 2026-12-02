#!/usr/bin/env bash
# Set one version for the TypeScript SDK, the MCP server, the adapters, the
# Python SDK and the qr CLI.
#
#   scripts/set-sdk-version.sh 0.2.0
set -euo pipefail
v="${1:-}"
if [[ ! "$v" =~ ^[0-9]+\.[0-9]+\.[0-9]+([-.]?(a|b|rc|alpha|beta)\.?[0-9]+)?$ ]]; then
  echo "usage: $0 X.Y.Z   (optionally X.Y.Z-rc.1)" >&2
  exit 1
fi
cd "$(dirname "$0")/.."
sed -i.bak -E "0,/\"version\": \"[^\"]+\"/s//\"version\": \"$v\"/" typescript/package.json
sed -i.bak -E "s/^__version__ = \".*\"/__version__ = \"$v\"/" python/src/quietrobot_sandboxes/__init__.py
for d in mcp ai; do
  sed -i.bak -E "0,/\"version\": \"[^\"]+\"/s//\"version\": \"$v\"/" $d/package.json
  # They need the SDK of the same release.
  sed -i.bak -E "s|\"@quietrobot/sandboxes\": \"[^\"]+\"|\"@quietrobot/sandboxes\": \"^$v\"|" $d/package.json
done
sed -i.bak -E "s/^export const VERSION = \".*\";/export const VERSION = \"$v\";/" mcp/src/server.ts
rm -f typescript/package.json.bak python/src/quietrobot_sandboxes/__init__.py.bak mcp/package.json.bak ai/package.json.bak mcp/src/server.ts.bak
grep -n '"version"' typescript/package.json mcp/package.json ai/package.json
grep -n '^__version__' python/src/quietrobot_sandboxes/__init__.py
