#!/usr/bin/env bash
# Set one version for the TypeScript SDK, the Python SDK and the qr CLI.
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
rm -f typescript/package.json.bak python/src/quietrobot_sandboxes/__init__.py.bak
grep -n '"version"' typescript/package.json
grep -n '^__version__' python/src/quietrobot_sandboxes/__init__.py
