#!/bin/bash
# Installs the coding agents, T3 Code and Tailscale, in the original and again in each fork.
#
#   tools.sh AGENT...        claude, codex (default: what the original has)
#
# The template has the agents and T3 Code already. What it lacks is installed here, outside the home folder: a fork
# copies the home folder, and more than a gigabyte of programs in it would take longer to copy than to install. The
# versions installed here are written down in the home folder, so every fork gets the original's.
set -euo pipefail
dir=/var/tmp/ten-agents
bin="$HOME/.local/bin"
export PATH="$bin:$PATH"
state="$HOME/.ten-agents"
versions="$state/versions.json"
mkdir -p "$state" "$bin"
[ -s "$versions" ] || echo '{}' > "$versions"
[ ! -e "$dir/ready" ] || exit 0
mkdir -p "$dir"
npm_config_cache=$(mktemp -d)
export npm_config_cache
trap 'rm -rf "$npm_config_cache"' EXIT

pinned() { jq -r --arg p "$1" '.[$p] // "latest"' "$versions"; }

# in_template NAME: the template's own copy is there. A link left from before it came with one would hide it.
in_template() { [ -d "/opt/coding-agents/$1" ] && rm -f "$bin/$1"; }

# add COMMAND PACKAGE: each in a folder of its own, so they can install side by side.
add() {
  in_template "$1" && return
  npm install -g --prefix "$dir/$1" --no-fund --no-audit --loglevel=error "$2@$(pinned "$2")" >/dev/null
  ln -sfn "$dir/$1/bin/$1" "$bin/$1"
}

add_t3() {
  in_template t3 && return
  add t3 t3
  mkdir -p "$dir/t3-runtime" "$HOME/.t3"
  # T3 Code downloads the rest of itself here the first time it runs.
  ln -sfn "$dir/t3-runtime" "$HOME/.t3/runtime"
  t3 --version >/dev/null
}

add_tailscale() {
  local arch site tgz tmp
  case "$(uname -m)" in x86_64) arch=amd64 ;; aarch64) arch=arm64 ;; *) echo "No Tailscale build for $(uname -m)" >&2; return 1 ;; esac
  site=https://pkgs.tailscale.com/stable
  tgz=$(pinned tailscale)
  [ "$tgz" != latest ] || tgz=$(curl -fsSL "$site/?mode=json" | jq -er --arg a "$arch" '.Tarballs[$a]')
  tmp=$(mktemp -d)
  curl -fsSL "$site/$tgz" -o "$tmp/$tgz"
  echo "$(curl -fsSL "$site/$tgz.sha256")  $tmp/$tgz" | sha256sum -c --quiet -
  tar -xzf "$tmp/$tgz" -C "$tmp" --strip-components=1
  mkdir -p "$dir/tailscale"
  install -m 755 "$tmp/tailscale" "$tmp/tailscaled" "$dir/tailscale/"
  ln -sfn "$dir/tailscale/tailscale" "$dir/tailscale/tailscaled" "$bin/"
  rm -rf "$tmp"
  echo "$tgz" > "$dir/tailscale/version"
}

[ $# -gt 0 ] || read -ra agents < <(jq -r '.agents // [] | join(" ")' "$versions")
[ $# -eq 0 ] || agents=("$@")
jobs=()
for a in "${agents[@]}"; do
  case "$a" in
    claude) add claude @anthropic-ai/claude-code & ;;
    codex) add codex @openai/codex & ;;
    *) echo "Unknown agent $a. Choose claude or codex." >&2; exit 2 ;;
  esac
  jobs+=($!)
done
add_t3 & jobs+=($!)
add_tailscale & jobs+=($!)
for j in "${jobs[@]}"; do wait "$j"; done

installed() { [ ! -d "$dir/$1" ] || jq -r .version "$dir/$1/lib/node_modules/$2/package.json"; }
jq -n --arg claude "$(installed claude @anthropic-ai/claude-code)" --arg codex "$(installed codex @openai/codex)" \
  --arg t3 "$(installed t3 t3)" --arg tailscale "$(cat "$dir/tailscale/version")" --args \
  '{agents: $ARGS.positional, "@anthropic-ai/claude-code": $claude, "@openai/codex": $codex, t3: $t3, tailscale: $tailscale}
   | with_entries(select(.value != ""))' "${agents[@]}" > "$dir/versions.json"
cp "$dir/versions.json" "$versions"
touch "$dir/ready"
