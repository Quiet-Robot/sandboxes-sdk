#!/bin/bash
# Runs in each fork: installs the tools the original has, starts T3 Code, joins your tailnet when there is a key, and
# prints one line of JSON.
#
#   agent.sh NAME            the name T3 Code and Tailscale show
#
# TS_AUTHKEY (optional) is a Tailscale auth key. WEB_URL (optional) is the address of a private Quiet Robot link to use
# when there is no key. T3 Code listens on this sandbox's own address only: people reach it through one of those two.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
name=$1
key=${TS_AUTHKEY:-}
unset TS_AUTHKEY # nothing started below may see it
bash "$HOME/.ten-agents/tools.sh" >&2
port=3773
state="$HOME/.ten-agents"
sock="$state/tailscaled.sock"
mkdir -p "$state"
chmod 700 "$state"

up() { curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$port/"; }
if ! up; then
  # Its own data folder, made new here. A copied one would give every fork the same identity and sign-in keys.
  rm -rf "$state/t3"
  cd "$HOME/project"
  # Before the server starts: a running one doesn't let these change its data.
  t3 environment name "$name" --base-dir "$state/t3" >/dev/null
  t3 project add "$HOME/project" --base-dir "$state/t3" >/dev/null
  setsid nohup t3 serve --host 127.0.0.1 --port "$port" --base-dir "$state/t3" </dev/null >"$state/t3.log" 2>&1 &
  for _ in $(seq 120); do up && break; sleep 0.5; done
  up || { echo "T3 Code didn't start:" >&2; tail -20 "$state/t3.log" >&2; exit 1; }
fi

base=${WEB_URL:-}
if [ -n "$key" ]; then
  if ! tailscale --socket="$sock" status >/dev/null 2>&1; then
    # Userspace networking needs no root and no network device. Its identity stays in memory, so no copy can take it.
    setsid nohup tailscaled --tun=userspace-networking --state=mem: --socket="$sock" \
      </dev/null >"$state/tailscaled.log" 2>&1 &
    for _ in $(seq 40); do [ -S "$sock" ] && break; sleep 0.25; done
    file=$(mktemp) # mode 600, gone as soon as Tailscale has read it
    trap 'rm -f "$file"' EXIT
    printf %s "$key" > "$file"
    tailscale --socket="$sock" up --auth-key="file:$file" --hostname="$name" --accept-dns=false --timeout=60s >&2
    rm -f "$file"
  fi
  host=$(tailscale --socket="$sock" status --json | jq -er '.Self.DNSName | rtrimstr(".")')
  base="http://$host:$port"
fi
[ -n "$base" ] || { echo "Give TS_AUTHKEY or WEB_URL" >&2; exit 2; }
t3 auth pairing create --base-dir "$state/t3" --base-url "$base" --ttl 1h --label "$name" --json |
  jq -c --arg name "$name" --arg base "$base" '{name: $name, address: $base, pair: .pairUrl}'
