#!/usr/bin/env bash
# A release starts from a pushed tag. Fail unless that tag's commit is on main, so a tag put on some other
# branch (or a pull request's ref) can't publish. Run in a checkout with full history (fetch-depth: 0).
set -euo pipefail

case "${GITHUB_REF:-}" in
  refs/tags/*) ;;
  *) echo "Not a tag run; nothing to check."; exit 0 ;;
esac

sha="${GITHUB_SHA:?GITHUB_SHA is not set}"
git fetch --quiet --no-tags origin main:refs/remotes/origin/main
if git merge-base --is-ancestor "$sha" refs/remotes/origin/main; then
  echo "${GITHUB_REF_NAME:-the tag} is on main."
else
  echo "::error::${GITHUB_REF_NAME:-The tag} points at a commit that is not on main. Releases are made from main only."
  exit 1
fi
