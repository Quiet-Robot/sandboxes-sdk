# Releasing

One tag releases everything at one version:

| What | Where | Package |
| --- | --- | --- |
| TypeScript SDK | npm | `@quietrobot/sandboxes` |
| MCP server | npm | `@quietrobot/sandboxes-mcp` |
| Agent framework tools | npm | `@quietrobot/sandboxes-ai` |
| Python SDK and the `qr` CLI | PyPI | `quietrobot-sandboxes` |
| Standalone `qr` binaries (Linux x64/arm64, macOS arm64/x64, Windows x64) | GitHub release | `qr-<platform>`, with `SHA256SUMS.txt` and the Homebrew formula `qr.rb` |
| `qr` from npm (downloads the matching binary on first run) | npm | `@quietrobot/cli` |
| One-command install | quietrobot.ai | `install.sh` and `install.ps1`, copied from `install/` here; they always fetch the latest release |
| GitHub Action | this repository | `Quiet-Robot/sandboxes-sdk/action@v0`: the `v0` tag moves to each full release |

The workflow is `.github/workflows/release.yml`. Every pull request runs the
same builds in `check.yml`, so a release does not find a broken build.

A release refuses to start unless every package carries the tag's version and
the SDKs' default address answers `/api/v1/openapi.json`. To change that
address, run `scripts/set-sdk-base-url.sh https://new-address` and merge it
before tagging.

Four packages have their own version, tag and workflow instead, each at the
end of this file: the LangGraph package (`langgraph-v*`), the Claude Managed
Agents package (`managed-agents-v*`), the n8n nodes (`n8n-v*`) and the e2e
browser provider (`e2e-v*`).

## One-time setup

0. **Make this repository public** first: npm provenance, the standalone
   binaries' download links and `uses: Quiet-Robot/sandboxes-sdk/action@v0`
   all need it.
1. **npm**: the `@quietrobot` organization owns the four packages (`@quietrobot/cli` is new in 0.3.0: its first publish needs `NPM_TOKEN` too, then its own trusted publisher). npm only
   lets a package use trusted publishing once it exists, so the first publish
   uses a granular access token (read and write on `@quietrobot`, "bypass
   two-factor authentication" on, 7-day expiry) saved as the Actions secret
   `NPM_TOKEN`. Then, on each package's settings page, add a trusted publisher
   (GitHub Actions, organization `Quiet-Robot`, repository `sandboxes-sdk`,
   workflow `release.yml`, environment `npm`) and delete the secret and the
   token.
2. **PyPI**: add a trusted publisher (a pending one before the first release)
   for project `quietrobot-sandboxes`, owner `Quiet-Robot`, repository
   `sandboxes-sdk`, workflow `release.yml`, environment `pypi`. No token is
   needed.
3. **Environments**: under Settings → Environments, `npm` and `pypi` have a
   required reviewer and only allow tags matching `v*`, so each publish waits
   for a maintainer's approval.

## Every release

1. Set the version everywhere with `scripts/set-sdk-version.sh 0.2.0` and add the
   release's notes to `CHANGELOG.md`, in the repository this one is exported
   from. Once that is merged there, its export opens a pull request here:
   fast-forward `main` to it, with no squash and no merge commit.
2. Optional dry run: Actions → "Release" → Run workflow. It builds and tests
   everything and publishes nothing.
3. Tag `main` and push the tag:
   ```sh
   git checkout main && git pull
   git tag v0.2.0 && git push origin v0.2.0
   ```
4. Approve the `npm` and `pypi` deployments. The GitHub release with the
   binaries is created after both publishes succeed.

A version with a suffix, such as `0.2.0-rc.1`, goes to npm under the `next`
tag (so `npm install` still gets the last full release) and is marked as a
pre-release on GitHub. PyPI treats it as a pre-release on its own.

A published version can't be replaced on either registry. To fix a bad
release, publish the next version. A release that failed halfway can be
re-run: packages already at that version are skipped.

The Linux binaries are built in Debian 11 (glibc 2.31), so they run on Ubuntu
20.04+, Debian 11+ and RHEL 9+. Alpine (musl) users use `pipx`.

When `install/install.sh` or `install/install.ps1` change, copy them to the
site's `public/` folder so quietrobot.ai serves the new
version.

## Check a release

```sh
npm view @quietrobot/sandboxes version
npm view @quietrobot/sandboxes-mcp version
npm view @quietrobot/sandboxes-ai version
pip index versions quietrobot-sandboxes
```

Before tagging, `QR_API_KEY=... bash tests/fresh-install.sh` installs every
package from the files a release would publish into empty folders and runs
QUICKSTART.md word for word against the live API.

## Not done yet

* **Homebrew, automatically**: each release attaches `qr.rb`. Once a public
  `Quiet-Robot/homebrew-tap` repository exists, copy `qr.rb` to its
  `Formula/qr.rb` after each release (`brew install quiet-robot/tap/qr`). A
  later step can push it from the workflow with a token that can write to the tap.
* **macOS signing**: the macOS binaries are not signed, so macOS asks before
  running them the first time.
* **Windows signing**: the same for Windows SmartScreen.

## The LangGraph package

`langgraph-quietrobot` (`langgraph/`) has its own version and its own
workflow, `.github/workflows/release-langgraph.yml`, started by a tag
`langgraph-v<version>`.

Once, before its first release:

1. **PyPI**: add a pending trusted publisher for project
   `langgraph-quietrobot`, owner `Quiet-Robot`, repository `sandboxes-sdk`,
   workflow `release-langgraph.yml`, environment `pypi`.
2. **Environment**: if Settings → Environments → `pypi` limits which tags
   may deploy, allow `langgraph-v*` as well as `v*`. With no restriction,
   nothing to do.

Each release: set `__version__` in `langgraph/src/langgraph_quietrobot/__init__.py`,
merge, push the tag `langgraph-v<version>` on `main`, then approve the `pypi`
deployment. The workflow refuses a tag that doesn't match the version.

## The Claude Managed Agents package

`managed-agents-quietrobot` (`managed-agents/`) has its own version and its own
workflow, `.github/workflows/release-managed-agents.yml`, started by a tag
`managed-agents-v<version>`.

Once, before its first release:

1. **PyPI**: add a pending trusted publisher for project
   `managed-agents-quietrobot`, owner `Quiet-Robot`, repository `sandboxes-sdk`,
   workflow `release-managed-agents.yml`, environment `pypi`.
2. **Environment**: if Settings → Environments → `pypi` limits which tags
   may deploy, allow `managed-agents-v*` as well. With no restriction,
   nothing to do.

Each release: set `__version__` in
`managed-agents/src/managed_agents_quietrobot/__init__.py`, merge, push the tag
`managed-agents-v<version>` on `main`, then approve the `pypi` deployment. The
workflow refuses a tag that doesn't match the version.

## The n8n nodes

`n8n-nodes-quietrobot` (`n8n/`) has its own version and its own workflow,
`.github/workflows/release-n8n.yml`, started by a tag `n8n-v<version>`. n8n
only verifies community nodes published from GitHub Actions with a provenance
statement, so never publish it from a computer.

Once, before its first release:

1. **npm**: the first publish needs `NPM_TOKEN` (an automation token that can
   publish new packages), as for the other npm packages. After it, on the
   package's settings page add a trusted publisher (owner `Quiet-Robot`,
   repository `sandboxes-sdk`, workflow `release-n8n.yml`, environment `npm`)
   and the token is no longer used by this workflow.
2. **Environment**: if Settings → Environments → `npm` limits which tags may
   deploy, allow `n8n-v*` as well as `v*`.

Each release: set `version` in `n8n/package.json` and add it to
`n8n/CHANGELOG.md`, merge, push the tag `n8n-v<version>` on `main`, then
approve the `npm` deployment. The workflow refuses a tag that doesn't match
the version.

After the first release, submit it for n8n verification in the
[n8n Creator Portal](https://creators.n8n.io). Check first:

```bash
npx @n8n/scan-community-package n8n-nodes-quietrobot
```

## The e2e browser provider

`@quietrobot/e2e` (`e2e/`) has its own version and its own workflow,
`.github/workflows/release-e2e.yml`, started by a tag `e2e-v<version>`. It
publishes the tarball its check job built and tested, with a provenance
statement.

Once, before its first release:

1. **npm**: the first publish needs `NPM_TOKEN` (an automation token that can
   publish new packages under `@quietrobot`), as for the other npm packages.
   `release-e2e.yml` reads `NPM_TOKEN` only when `@quietrobot/e2e` is not yet
   on npm. After the first publish, on the package's settings page add a
   trusted publisher (owner `Quiet-Robot`, repository `sandboxes-sdk`, workflow
   `release-e2e.yml`, environment `npm`) and delete the `NPM_TOKEN` secret and
   the token.
2. **Environment**: if Settings → Environments → `npm` limits which tags may
   deploy, allow `e2e-v*` as well as `v*`.

Each release: set `version` in `e2e/package.json`, merge, push the tag
`e2e-v<version>` on `main`, then approve the `npm` deployment. The workflow
refuses a tag that doesn't match the version. A version with a suffix, such as
`0.2.0-rc.1`, goes to npm under the `next` tag.
