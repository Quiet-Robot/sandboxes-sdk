#!/bin/bash
# Runs once, in the original sandbox: installs the tools, points each agent at its saved key, and gets your project.
# What it writes goes in the home folder, because that is what a fork copies.
#
#   setup.sh AGENT...        claude, codex
#
# REPO (optional) is a git address to clone into ~/project.
set -euo pipefail

echo "Installing T3 Code, Tailscale and the coding agents"
bash "$HOME/.ten-agents/tools.sh" "$@"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# A key saved as a Quiet Robot secret stays outside the sandbox. The agents get a stand-in for it, and send their calls
# through the sandbox's own gateway, which adds the real key on the way out.
if [ -n "${ANTHROPIC_API_KEY:-}" ]; then
  mkdir -p "$HOME/.claude"
  [ -s "$HOME/.claude/settings.json" ] || echo '{}' > "$HOME/.claude/settings.json"
  jq --arg u "$QR_GATEWAY_URL/api.anthropic.com" '.env.ANTHROPIC_BASE_URL = $u' "$HOME/.claude/settings.json" > "$tmp/settings"
  cat "$tmp/settings" > "$HOME/.claude/settings.json"
fi
if [ -n "${OPENAI_API_KEY:-}" ] && [ ! -e "$HOME/.codex/config.toml" ]; then
  mkdir -p "$HOME/.codex"
  cat > "$HOME/.codex/config.toml" <<EOF
model_provider = "openai-key"

[model_providers.openai-key]
name = "OpenAI"
base_url = "$QR_GATEWAY_URL/api.openai.com/v1"
env_key = "OPENAI_API_KEY"
wire_api = "responses"
EOF
fi

if [ -n "${REPO:-}" ] && [ ! -e "$HOME/project" ]; then git clone -- "$REPO" "$HOME/project"; fi
mkdir -p "$HOME/project"
echo "Ready"
