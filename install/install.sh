#!/bin/sh
# Installs qr, the Quiet Robot command line, on Linux and macOS:
#
#   curl -fsSL https://quietrobot.ai/install.sh | sh
#
# It downloads the standalone qr for this computer from the latest GitHub
# release of Quiet-Robot/sandboxes-sdk, checks it against the release's
# SHA256SUMS.txt, and puts it in ~/.local/bin (no sudo). Nothing else is
# installed and no Python is needed.
#
# Settings (environment variables):
#   QR_VERSION=0.3.0          a version instead of the latest
#   QR_INSTALL_DIR=/somewhere where to put qr (default ~/.local/bin)
#   QR_NO_MODIFY_PATH=1       don't add the folder to your shell's PATH
set -eu

REPO="Quiet-Robot/sandboxes-sdk"
DIR="${QR_INSTALL_DIR:-$HOME/.local/bin}"

say() { printf '%s\n' "$*" >&2; }
fail() { say "qr install: $*"; exit 1; }

need() { command -v "$1" >/dev/null 2>&1; }

download() { # url file
  if need curl; then
    curl -fsSL --retry 3 -o "$2" "$1"
  elif need wget; then
    wget -q -O "$2" "$1"
  else
    fail "needs curl or wget"
  fi
}

sha256() {
  if need sha256sum; then sha256sum "$1" | cut -d' ' -f1
  elif need shasum; then shasum -a 256 "$1" | cut -d' ' -f1
  elif need openssl; then openssl dgst -sha256 "$1" | sed 's/^.* //'
  else fail "needs sha256sum, shasum or openssl to check the download"
  fi
}

# Everything below runs inside main, called on the last line, so a download cut short
# leaves a script that does nothing.
main() {
os=$(uname -s)
arch=$(uname -m)
case "$os" in
  Linux) os=linux ;;
  Darwin) os=macos ;;
  MINGW* | MSYS* | CYGWIN*) fail "on Windows, run this in PowerShell instead: irm https://quietrobot.ai/install.ps1 | iex" ;;
  *) fail "no qr build for $os yet. Use: pipx install quietrobot-sandboxes" ;;
esac
case "$arch" in
  x86_64 | amd64) arch=x64 ;;
  aarch64 | arm64) arch=arm64 ;;
  *) fail "no qr build for $arch yet. Use: pipx install quietrobot-sandboxes" ;;
esac
# A shell running under Rosetta on Apple silicon says x86_64: take the native build.
if [ "$os" = macos ] && [ "$arch" = x64 ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null || true)" = 1 ]; then
  arch=arm64
fi
if [ "$os" = linux ] && { [ -f /etc/alpine-release ] || ldd --version 2>&1 | grep -qi musl; }; then
  fail "qr's Linux build needs glibc; on Alpine and other musl systems use: pipx install quietrobot-sandboxes"
fi

asset="qr-$os-$arch"
if [ -n "${QR_VERSION:-}" ]; then
  base="https://github.com/$REPO/releases/download/v${QR_VERSION#v}"
else
  base="https://github.com/$REPO/releases/latest/download"
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT INT TERM

say "Downloading $asset${QR_VERSION:+ $QR_VERSION}…"
download "$base/$asset" "$tmp/qr" || fail "couldn't download $base/$asset"
download "$base/SHA256SUMS.txt" "$tmp/SHA256SUMS.txt" || fail "couldn't download the release's SHA256SUMS.txt"

want=$(awk -v f="$asset" '$2 == f || $2 == "*" f { print $1 }' "$tmp/SHA256SUMS.txt")
[ -n "$want" ] || fail "$asset isn't listed in SHA256SUMS.txt"
got=$(sha256 "$tmp/qr")
[ "$want" = "$got" ] || fail "checksum mismatch for $asset (expected $want, got $got). Nothing was installed."

mkdir -p "$DIR"
chmod 755 "$tmp/qr"
mv -f "$tmp/qr" "$DIR/qr"
version=$("$DIR/qr" --version 2>/dev/null || true)
say "Installed $version at $DIR/qr"

case ":$PATH:" in
  *":$DIR:"*) ;;
  *)
    line="export PATH=\"$DIR:\$PATH\""
    if [ "${QR_NO_MODIFY_PATH:-}" = 1 ]; then
      say "Add qr to your PATH:  $line"
    else
      case "${SHELL:-}" in
        */zsh) rc="$HOME/.zshrc" ;;
        */bash) if [ "$os" = macos ]; then rc="$HOME/.bash_profile"; else rc="$HOME/.bashrc"; fi ;;
        */fish) rc="" ;;
        *) rc="$HOME/.profile" ;;
      esac
      if [ -z "$rc" ]; then
        say "Add qr to your PATH:  fish_add_path $DIR"
      elif ! grep -qs "$DIR" "$rc"; then
        printf '\n# qr (Quiet Robot)\n%s\n' "$line" >>"$rc"
        say "Added $DIR to your PATH in $rc. Open a new terminal, or run:  $line"
      fi
    fi
    ;;
esac

say ""
say "Next:  qr login      (signs in with your browser)"
say "Then:  qr run -- echo hello"
}

main "$@"
