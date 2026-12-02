#!/usr/bin/env bash
# MCP server, adapters and the GitHub Action's script, against the live API.
set -uo pipefail
cd "$(dirname "$0")/.."
fail=0
node tests/extra.mjs || fail=1

echo "--- action/run.sh"
python3 -m pip install --quiet ./python
work=$(mktemp -d)
mkdir -p "$work/proj" && printf 'import sys\nprint("tests pass")\nopen("result.txt","w").write("ok")\n' > "$work/proj/t.py"
export GITHUB_OUTPUT="$work/out" IN_RUN="python3 t.py" IN_SETUP="echo setting up" IN_UPLOAD="$work/proj" IN_UPLOAD_TO="work" \
  IN_DOWNLOAD="work/result.txt:$work/result.txt" IN_EGRESS="" IN_ALLOW="" IN_SECRETS="" IN_ENV="A=1" IN_TEMPLATE="" IN_REGION="" \
  IN_CPUS="" IN_MEMORY="" IN_TIMEOUT="120" IN_SESSION="300" IN_KEEP="false" QR_BASE_URL=""
out=$(bash action/run.sh 2>&1); code=$?
echo "$out" | tail -5
if [[ $code == 0 && "$out" == *"tests pass"* && "$(cat "$work/result.txt" 2>/dev/null)" == ok && "$(cat "$GITHUB_OUTPUT")" == "exit-code=0" ]]; then
  echo "ok   action run.sh"
else
  echo "FAIL action run.sh (exit $code)"; fail=1
fi
export IN_RUN="exit 3" IN_SETUP="" IN_DOWNLOAD=""
bash action/run.sh >/dev/null 2>&1; code=$?
if [[ $code == 3 ]]; then echo "ok   action passes the exit code"; else echo "FAIL action exit code ($code)"; fail=1; fi
exit $fail
