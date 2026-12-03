#!/usr/bin/env bash
# The first five minutes, as a new user has them: install each package from
# the files a release would publish, into empty folders, then run the
# QUICKSTART.md examples word for word against the live API. Needs QR_API_KEY.
#   bash tests/fresh-install.sh
set -uo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
work=$(mktemp -d)
fail=0
ok()   { echo "ok   $1"; }
bad()  { echo "FAIL $1"; fail=1; }

echo "--- pack"
(cd "$root" && npm install --no-audit --no-fund >/dev/null && npm run build >/dev/null) || { echo "FAIL build"; exit 1; }
mkdir -p "$work/packs"
for d in typescript mcp ai; do (cd "$root/$d" && npm pack --pack-destination "$work/packs" >/dev/null 2>&1); done
python3 -m pip install --quiet build >/dev/null 2>&1
python3 -m build "$root/python" --outdir "$work/py" >/dev/null 2>&1 || { echo "FAIL python build"; exit 1; }

echo "--- npm install @quietrobot/sandboxes"
mkdir "$work/ts" && cd "$work/ts" && npm init -y >/dev/null && npm pkg set type=module >/dev/null
npm install --no-audit --no-fund "$work"/packs/quietrobot-sandboxes-0*.tgz >/dev/null 2>&1 || bad "npm install"
# The TypeScript block from QUICKSTART.md step 3, as is.
awk '/^\*\*TypeScript:\*\*/{f=1;next} f&&/^```ts/{c=1;next} c&&/^```/{exit} c{print}' "$root/QUICKSTART.md" > quickstart.mjs
out=$(timeout 180 node quickstart.mjs 2>&1); code=$?
echo "$out" | tail -4
[[ $code == 0 && "$out" == *Linux* && "$out" == *42* ]] && ok "TypeScript quickstart" || bad "TypeScript quickstart (exit $code)"

echo "--- pip install quietrobot-sandboxes"
python3 -m venv "$work/venv" && "$work/venv/bin/pip" install --quiet "$work"/py/*.whl || bad "pip install"
awk '/^\*\*Python:\*\*/{f=1;next} f&&/^```python/{c=1;next} c&&/^```/{exit} c{print}' "$root/QUICKSTART.md" > "$work/quickstart.py"
out=$(cd "$work" && timeout 180 "$work/venv/bin/python" -I quickstart.py 2>&1); code=$?
echo "$out" | tail -4
[[ $code == 0 && "$out" == *Linux* && "$out" == *42* ]] && ok "Python quickstart" || bad "Python quickstart (exit $code)"

echo "--- qr run"
out=$(timeout 180 "$work/venv/bin/qr" run -- python3 -c "print(6 * 7)" 2>&1); code=$?
echo "$out" | tail -3
[[ $code == 0 && "$out" == *42* ]] && ok "qr run" || bad "qr run (exit $code)"
out=$(QR_API_KEY= "$work/venv/bin/qr" ls 2>&1); code=$?
[[ $code != 0 && "$out" == *QR_API_KEY* && "$out" == *quietrobot.ai* ]] && ok "qr without a key says where to get one" || bad "qr without a key: $out"

echo "--- npx @quietrobot/sandboxes-mcp"
mkdir "$work/mcp" && cd "$work/mcp" && npm init -y >/dev/null
npm install --no-audit --no-fund "$work"/packs/*.tgz >/dev/null 2>&1 || bad "npm install mcp"
node "$root/tests/mcp-handshake.mjs" node_modules/.bin/quietrobot-sandboxes-mcp && ok "MCP handshake from the installed package" || bad "MCP handshake"

echo
[[ $fail == 0 ]] && echo "all fresh-install checks passed" || echo "some fresh-install checks FAILED"
exit $fail
