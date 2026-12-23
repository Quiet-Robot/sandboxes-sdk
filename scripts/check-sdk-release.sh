#!/usr/bin/env bash
# Checks run before any SDK or CLI release (and on every pull request that
# touches typescript/ or python/):
#   * every package (TypeScript SDK, MCP server, adapters, Python) carries the
#     same version, and the MCP server and adapters ask for that SDK version,
#   * a release tag, if given, is v<that version>,
#   * both SDKs default to the same address.
# With --require-live it also requires that address to answer, so a release
# can never ship a default that points nowhere.
#
#   scripts/check-sdk-release.sh [--require-live] [tag]
set -euo pipefail
cd "$(dirname "$0")/.."
live=0
if [[ "${1:-}" == "--require-live" ]]; then live=1; shift; fi
tag="${1:-}"

ts_version=$(sed -nE 's/^  "version": "([^"]+)".*/\1/p' typescript/package.json | head -1)
py_version=$(sed -nE 's/^__version__ = "([^"]+)"/\1/p' python/src/quietrobot_sandboxes/__init__.py)
mcp_version=$(sed -nE 's/^  "version": "([^"]+)".*/\1/p' mcp/package.json | head -1)
ai_version=$(sed -nE 's/^  "version": "([^"]+)".*/\1/p' ai/package.json | head -1)
cli_version=$(sed -nE 's/^  "version": "([^"]+)".*/\1/p' cli-npm/package.json | head -1)
mcp_const=$(sed -nE 's/^export const VERSION = "([^"]+)";/\1/p' mcp/src/server.ts)
sdk_const=$(sed -nE 's/^export const SDK_VERSION = "([^"]+)";/\1/p' typescript/src/index.ts)
mcp_dep=$(sed -nE 's/.*"@quietrobot\/sandboxes": "([^"]+)".*/\1/p' mcp/package.json)
ai_dep=$(sed -nE 's/.*"@quietrobot\/sandboxes": "([^"]+)".*/\1/p' ai/package.json)
# e2e keeps a wide peer range; only its caret devDependency has to follow the workspace SDK, or npm stops linking it.
e2e_dep=$(sed -nE 's/.*"@quietrobot\/sandboxes": "(\^[^"]+)".*/\1/p' e2e/package.json)
ts_url=$(sed -nE 's/^export const DEFAULT_BASE_URL = "([^"]+)";/\1/p' typescript/src/index.ts)
py_url=$(sed -nE 's/^DEFAULT_BASE_URL = "([^"]+)"/\1/p' python/src/quietrobot_sandboxes/client.py)

fail=0
if [[ -z "$ts_version" || "$ts_version" != "$py_version" ]]; then
  echo "::error::Versions differ: typescript/package.json has '$ts_version', the Python package has '$py_version'. Run scripts/set-sdk-version.sh."
  fail=1
fi
for pair in "mcp/package.json:$mcp_version" "ai/package.json:$ai_version" "cli-npm/package.json:$cli_version" "mcp/src/server.ts VERSION:$mcp_const" "typescript/src/index.ts SDK_VERSION:$sdk_const"; do
  if [[ "${pair##*:}" != "$ts_version" ]]; then
    echo "::error::${pair%:*} has '${pair##*:}', the SDK has '$ts_version'. Run scripts/set-sdk-version.sh."
    fail=1
  fi
done
for pair in "mcp:$mcp_dep" "ai:$ai_dep" "e2e:$e2e_dep"; do
  if [[ "${pair#*:}" != "^$ts_version" ]]; then
    echo "::error::${pair%%:*}/package.json asks for @quietrobot/sandboxes '${pair#*:}', expected '^$ts_version'. Run scripts/set-sdk-version.sh."
    fail=1
  fi
done
if [[ -n "$tag" && "$tag" != "v$ts_version" ]]; then
  echo "::error::Tag '$tag' does not match the package version; expected v$ts_version."
  fail=1
fi
if [[ -z "$ts_url" || "$ts_url" != "$py_url" ]]; then
  echo "::error::Default addresses differ: TypeScript '$ts_url', Python '$py_url'. Run scripts/set-sdk-base-url.sh."
  fail=1
fi
[[ $fail == 0 ]] || exit 1

echo "version=$ts_version"
echo "base_url=$ts_url"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  { echo "version=$ts_version"; echo "base_url=$ts_url"; } >> "$GITHUB_OUTPUT"
fi

if curl -fsS -o /dev/null --max-time 15 "$ts_url/api/v1/openapi.json"; then
  echo "$ts_url answers."
elif [[ $live == 1 ]]; then
  echo "::error::$ts_url/api/v1/openapi.json does not answer. The SDKs would ship pointing at an address that doesn't work. Point the domain at the service first, or change it with scripts/set-sdk-base-url.sh."
  exit 1
else
  echo "::warning::$ts_url does not answer yet. Releases are blocked until it does."
fi
