"""`qr`: command-line tool for Quiet Robot Sandboxes.

    qr login                              # sign in with your browser (or: export QR_API_KEY=qr_live_...)
    qr create --egress allowlist --allow pypi.org
    qr exec sbx_123 "python3 -c 'print(42)'"
    qr ls
    qr shell sbx_123                      # an interactive terminal
    qr cp ./src sbx_123:app               # copy a file or folder in (or out)
    qr expose sbx_123 3000                # a preview URL for a web server
    qr link sbx_123 3000 --expires 1h     # a private link that stops working in an hour
    qr run --upload . -- npm test         # start, upload, run, clean up
    qr graph simulate fix.json            # what a graph will cost before it runs
    qr run start fix.json --wait          # run a graph, print its steps as they happen
    qr flows create --recipe fix-until-pass   # save a flow from a recipe (qr recipes list)
    qr flows run flw_123 --wait           # run a saved flow
    qr flows export flw_123 -o flow.json  # the flow as JSON; edit it, then:
    qr flows validate flow.json           # check it (plan limits, Policies) without running
    qr flows export flw_123 -o flow.yaml  # the same flow as YAML; create, update and validate take it back
    qr flows rules-test rules.json --tool create_refund --args '{"amount": 750}'   # what the action rules do with a call
    qr flows draft "every Monday, summarize last week's issues and ask me before posting"
    qr flows memory flw_123               # what its agents remember between runs, and changes waiting
    qr agents                             # your flows with an agent step; qr agents library: ready-made ones
    qr agents use research-assistant      # copy one from the Library into your flows
    qr secrets roll OPENAI_API_KEY        # paste the new key; it's tested, then swapped in
    qr approvals                          # commands waiting for a person
    qr rm sbx_123

Add --json to any command for machine-readable output.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from . import (
    __version__,
    _cli_account,
    _cli_browser,
    _cli_channels_runners,
    _cli_common,
    _cli_flows,
    _cli_org,
    _cli_runs,
    _cli_sandboxes,
    _cli_workspace,
)
from ._cli_channels_runners import cmd_channels
from ._cli_common import _browser, make_adder
from ._cli_org import cmd_docs
from ._cli_runs import RUN_ACTIONS, cmd_graph_run, run_parser
from ._cli_workspace import cmd_run, download, upload
from .client import Sandboxes, SandboxesError

_STDIN: Optional[str] = None


def parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print JSON")
    common.add_argument("--api-key", help="defaults to $QR_API_KEY")
    common.add_argument("--base-url", help="defaults to $QR_BASE_URL or the hosted service")

    p = argparse.ArgumentParser(prog="qr", description="Quiet Robot Sandboxes. Options such as --json go after the command.")
    p.add_argument("--version", action="version", version=f"qr {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    add = make_adder(sub, common)

    _cli_sandboxes.add_create_ls_get_parsers(add)
    _cli_workspace.add_exec_and_run_parsers(add, cmd_run)
    _cli_runs.add_graph_parser(add)
    _cli_flows.add_flows_and_agents_parsers(sub, common)
    _cli_workspace.add_interactive_and_port_parsers(add)
    _cli_sandboxes.add_copy_and_size_parsers(add)
    _cli_browser.add_login_and_proxy_parsers(add, common)
    _cli_channels_runners.add_support_parser(add, common)
    _cli_browser.add_browser_action_parsers(add)
    _cli_channels_runners.add_channels_parser(sub, common)
    _cli_channels_runners.add_runners_parser(sub, common)
    _cli_org.add_governance_and_wallet_parsers(sub, add, common)
    _cli_account.add_account_parsers(sub, common)
    _cli_sandboxes.add_lifecycle_and_snapshot_parsers(add)
    _cli_workspace.add_editor_and_file_parsers(add)
    _cli_org.add_org_and_template_parsers(add)
    _cli_sandboxes.add_undo_and_learn_parsers(add)
    _cli_org.add_docs_parser(add)
    _cli_sandboxes.add_spend_cap_parser(add)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    a = parser().parse_args(argv)
    if a.command == "run" and a.cmd and a.cmd[0] in RUN_ACTIONS:
        outer = a
        a = run_parser().parse_args(a.cmd)
        a.fn = cmd_graph_run
        a.json = a.json or outer.json
        a.api_key = a.api_key or outer.api_key
        a.base_url = a.base_url or outer.base_url
    elif a.command in ("exec", "run"):
        if a.cmd and a.cmd[0] == "--":
            a.cmd = a.cmd[1:]
        if not a.cmd:
            print(f"qr {a.command}: give a command to run", file=sys.stderr)
            return 2
    try:
        if getattr(a, "account", None):
            return a.account(a)
        # Inside a sandbox started with channels: no key, the sandbox's own address.
        if getattr(a, "fn", None) is cmd_docs:
            return a.fn(None, a)
        if getattr(a, "fn", None) is cmd_channels and os.environ.get("QR_CHANNELS_URL") and not (a.api_key or os.environ.get("QR_API_KEY")):
            return a.fn(None, a)
        qr = Sandboxes(api_key=a.api_key, base_url=a.base_url)
        return a.fn(qr, a)
    except ValueError as err:
        print(f"qr: {err}", file=sys.stderr)
        return 2
    except SandboxesError as err:
        hint = f" (retry in {err.retry_after} s)" if err.retry_after else ""
        print(f"qr: {err.message} [{err.status} {err.code}]{hint}", file=sys.stderr)
        return 1


__all__ = [
    "RUN_ACTIONS",
    "Sandboxes",
    "_STDIN",
    "_browser",
    "cmd_run",
    "download",
    "main",
    "parser",
    "run_parser",
    "upload",
]

if __name__ == "__main__":
    sys.exit(main())
