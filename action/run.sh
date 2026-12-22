#!/usr/bin/env bash
# The action's one step: turn the inputs into a `qr run` call.
set -uo pipefail
[[ -z "${QR_BASE_URL:-}" ]] && unset QR_BASE_URL

args=(run --timeout "${IN_SESSION:-1800}" --timeout-ms "$(( ${IN_TIMEOUT:-900} * 1000 ))" --meta "source=github-action" --meta "repo=${GITHUB_REPOSITORY:-}")
[[ -n "${GITHUB_RUN_ID:-}" ]] && args+=(--meta "run=${GITHUB_RUN_ID}")
[[ -n "$IN_TEMPLATE" ]] && args+=(--template "$IN_TEMPLATE")
[[ -n "$IN_REGION" ]] && args+=(--region "$IN_REGION")
[[ -n "$IN_CPUS" ]] && args+=(--cpus "$IN_CPUS")
[[ -n "$IN_MEMORY" ]] && args+=(--memory-mb "$IN_MEMORY")
[[ -n "$IN_EGRESS" ]] && args+=(--egress "$IN_EGRESS")
while IFS= read -r rule; do
  rule="$(echo "$rule" | xargs)"
  [[ -n "$rule" ]] && args+=(--allow "$rule")
done < <(echo "$IN_ALLOW" | tr ',' '\n')
while IFS= read -r name; do
  name="$(echo "$name" | xargs)"
  [[ -n "$name" ]] && args+=(--secret "$name")
done < <(echo "$IN_SECRETS" | tr ',' '\n')
while IFS= read -r kv; do
  [[ -n "${kv// }" ]] && args+=(--env "$kv")
done <<< "$IN_ENV"
[[ -n "$IN_UPLOAD" ]] && args+=(--upload "${IN_UPLOAD}:${IN_UPLOAD_TO:-work}")
while IFS= read -r d; do
  d="$(echo "$d" | xargs)"
  [[ -n "$d" ]] && args+=(--download "$d")
done <<< "$IN_DOWNLOAD"
[[ "$IN_KEEP" == "true" ]] && args+=(--keep)
[[ "${IN_INCLUDE_SECRETS:-}" == "true" ]] && args+=(--include-secrets)

cmd="$IN_RUN"
if [[ -n "$IN_SETUP" ]]; then
  cmd="set -e
$IN_SETUP
set +e
$IN_RUN"
fi
[[ -z "$IN_UPLOAD" ]] && cmd="mkdir -p ~/${IN_UPLOAD_TO:-work} && cd ~/${IN_UPLOAD_TO:-work} && $cmd"

qr "${args[@]}" -- bash -c "$cmd"
code=$?
echo "exit-code=$code" >> "$GITHUB_OUTPUT"
exit $code
