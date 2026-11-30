#!/usr/bin/env bash
# Change the address both SDKs (and the qr CLI) talk to when QR_BASE_URL is
# not set. Run it when the hosted service moves, then cut a release.
#
#   scripts/set-sdk-base-url.sh https://sandboxes.quietrobot.ai
set -euo pipefail
url="${1:-}"
if [[ ! "$url" =~ ^https://[a-z0-9.-]+(/[A-Za-z0-9._/-]*)?$ ]]; then
  echo "usage: $0 https://host[/path]   (https only, no trailing /api/v1)" >&2
  exit 1
fi
url="${url%/}"
cd "$(dirname "$0")/.."
sed -i.bak -E "s#^export const DEFAULT_BASE_URL = \".*\";#export const DEFAULT_BASE_URL = \"$url\";#" typescript/src/index.ts
sed -i.bak -E "s#^DEFAULT_BASE_URL = \".*\"#DEFAULT_BASE_URL = \"$url\"#" python/src/quietrobot_sandboxes/client.py
rm -f typescript/src/index.ts.bak python/src/quietrobot_sandboxes/client.py.bak
grep -n '^export const DEFAULT_BASE_URL' typescript/src/index.ts
grep -n '^DEFAULT_BASE_URL' python/src/quietrobot_sandboxes/client.py
