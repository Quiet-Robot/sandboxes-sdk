#!/usr/bin/env python3
"""Prints the qr command reference as Markdown, from the CLI's own parser, so
the docs list every command and option exactly as `qr --help` does.

    python3 scripts/cli-reference.py > ../quietrobot/content/docs/sandboxes/cli-reference.md
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python", "src"))
from quietrobot_sandboxes import cli  # noqa: E402

COMMON = {"-h", "--json", "--api-key", "--base-url"}

# The order of the reference, by subject. A command missing here fails the script.
GROUPS = [
    ("Sign in", ["login", "logout", "whoami"]),
    ("Sandboxes", ["create", "ls", "get", "pause", "resume", "timeout", "fork", "clone", "resize", "rewind", "persist", "release", "keep-machine", "rm"]),
    ("Commands and code", ["run", "exec", "shell", "ssh", "ssh-access", "logs", "kill", "code", "undo"]),
    ("Files", ["cp", "cat", "put", "files", "file-link"]),
    ("Ports and links", ["ports", "expose", "link", "unexpose", "domains", "token", "editor", "t3", "screens", "try"]),
    ("Private networks", ["private-networks", "private-network"]),
    ("Agent Browser", ["browser-look", "browser-act", "logins", "proxies", "fill", "fill-card", "ask-help", "buy", "receipt", "budget", "identity", "captcha"]),
    ("Snapshots and volumes", ["snapshot", "snapshots", "start-snapshot", "volumes"]),
    ("Keys (secrets)", ["secrets", "secret-limits", "spend"]),
    ("Approvals", ["approvals"]),
    ("Channels", ["channels"]),
    ("Wallets", ["wallets"]),
    ("GitHub runners", ["runners"]),
    ("Flows and runs", ["flows", "agents", "recipes", "graph"]),
    ("Templates", ["templates", "template-build", "template", "template-rm", "registries"]),
    ("Spending", ["spend-cap"]),
    ("Looking around", ["docs", "metrics", "search-logs", "trace", "alerts", "audit", "report", "usage", "ai-usage", "policy"]),
    ("Support", ["support"]),
]


def subparsers(p: argparse.ArgumentParser):
    for a in p._actions:
        if isinstance(a, argparse._SubParsersAction):
            return a
    return None


OPTION_HELP = {
    "--template": "start from this template (qr templates lists them)",
    "--cpu-class": "Eco or Performance CPUs (standard is the old name for eco)",
    "--cpus": "how many vCPUs",
    "--memory-mb": "memory in MB",
    "--region": "where it runs",
    "--egress": "outbound network: deny (nothing), allowlist (only what --allow names) or open (the internet; private networks stay blocked)",
    "--env": "an environment variable for it (repeatable)",
    "--meta": "a label to find it by later (repeatable)",
    "--status": "only sandboxes in this state",
    "--count": "how many copies (default 1)",
    "--snapshot": "the snapshot to use (default: the latest)",
    "--cwd": "the folder to run in (relative paths start in /home/sandbox)",
    "--timeout-ms": "the command's time limit, in milliseconds",
    "--follow": "keep printing until it ends",
    "--signal": "the signal to send (default TERM)",
    "--yes": "don't ask first",
    "--description": "a line saying what the template is for",
    "--hours": "how many hours back",
    "--limit": "how many to show",
    "--days": "the last N days instead of this month",
}


def default_help(cmd: str, dest: str) -> str:
    """Words for an argument the parser leaves undescribed."""
    if dest == "id":
        if cmd.startswith("qr flows"):
            return "the flow id (flw_…)"
        if cmd.startswith("qr run"):
            return "the run id (run_…)"
        return "the sandbox id (sbx_…)"
    if dest == "execution":
        return "the execution id (exe_…), as qr exec --background prints it"
    if dest == "name":
        if "secret" in cmd:
            return "the secret's name, like OPENAI_API_KEY"
        if "template" in cmd or "build" in cmd:
            return "the template's name"
        return "a name"
    return {
        "cmd": "the command to run, after --",
        "path": "a path in the sandbox (relative paths start in /home/sandbox)",
        "local": "a local file, or - for stdin",
        "src": "where to copy from: a local path, or sbx_…:path",
        "dst": "where to copy to: a local path, or sbx_…:path",
        "port": "the port the server listens on in the sandbox",
        "seconds": "seconds from now",
        "file": "a file, or - for stdin",
        "dollars": "a dollar amount, or none to remove the cap",
        "dockerfile": "path to the Dockerfile, or - for stdin",
        "action": "what to do",
    }.get(dest, "")


def option_rows(p: argparse.ArgumentParser, cmd: str = ""):
    rows = []
    for a in p._actions:
        if isinstance(a, (argparse._SubParsersAction, argparse._HelpAction)) or a.help == argparse.SUPPRESS:
            continue
        if a.option_strings and set(a.option_strings) & COMMON:
            continue
        if a.option_strings:
            name = ", ".join(f"`{o}`" for o in a.option_strings)
            if a.nargs != 0:
                meta = a.metavar or (a.dest.upper())
                if a.choices:
                    meta = "{" + ",".join(str(c) for c in a.choices) + "}"
                name += f" `{meta}`"
        else:
            name = f"`{a.metavar or a.dest}`"
            if a.choices:
                name += " (" + ", ".join(f"`{c}`" for c in a.choices) + ")"
        h = a.help or next((OPTION_HELP[o] for o in a.option_strings if o in OPTION_HELP), "") or default_help(cmd, a.dest)
        rows.append((name, h[:1].upper() + h[1:].replace("|", "\\|") if h else ""))
    return rows


def usage(p: argparse.ArgumentParser) -> str:
    u = p.format_usage().replace("usage: ", "").strip()
    u = " ".join(u.split())
    for common in ("[-h] ", "[--json] ", "[--api-key API_KEY] ", "[--base-url BASE_URL] "):
        u = u.replace(common, "")
        if u.endswith(" " + common.strip()):
            u = u[: -len(common.strip()) - 1]
    return u


def section(level: str, title: str, help_text: str, p: argparse.ArgumentParser, aliases) -> list:
    out = [f"{level} {title}", ""]
    if help_text:
        out += [help_text[0].upper() + help_text[1:] + ("" if help_text.endswith(".") else "."), ""]
    if aliases:
        out += ["Also: " + ", ".join(f"`{x}`" for x in aliases) + ".", ""]
    out += ["```", usage(p), "```", ""]
    rows = option_rows(p, title)
    if rows:
        out += ["| Argument | What it does |", "| --- | --- |"] + [f"| {n} | {h} |" for n, h in rows] + [""]
    return out


def main() -> None:
    root = cli.parser()
    sp = subparsers(root)
    helps = {c.dest: c.help for c in sp._choices_actions}
    seen = {}
    aliases = {}
    for name, p in sp.choices.items():
        if id(p) in seen:
            aliases.setdefault(seen[id(p)], []).append(name)
        else:
            seen[id(p)] = name
    names = [n for n in seen.values()]
    listed = [n for _, cmds in GROUPS for n in cmds]
    missing = [n for n in names if n not in listed]
    if missing:
        sys.exit(f"cli-reference.py: add these commands to GROUPS: {', '.join(missing)}")

    out = [
        "---",
        "title: qr command reference",
        "description: Every qr command and option, generated from the command line's own help.",
        "---",
        "",
        "Every command takes `--json` (machine-readable output), `--api-key` and `--base-url`, after the command name. "
        "`qr <command> --help` lists the same options. For installing, signing in and common tasks, see "
        "[qr command line](/docs/sandboxes/cli).",
        "",
        "Exit codes: the command's own exit code for `qr exec` and `qr run`; otherwise 0 when it worked, 1 for an API "
        "error or a refusal (a key the service turned down, a denied command), 2 for a usage error, and 3 from "
        "`qr secrets test` when the key's service can't be checked automatically.",
        "",
    ]
    for title, cmds in GROUPS:
        out += [f"## {title}", ""]
        for name in cmds:
            p = sp.choices[name]
            inner = subparsers(p)
            out += section("###", f"qr {name}", helps.get(name) or "", p, aliases.get(name))
            if inner:
                ihelp = {c.dest: c.help for c in inner._choices_actions}
                iseen = {}
                ialias = {}
                for iname, ip in inner.choices.items():
                    if id(ip) in iseen:
                        ialias.setdefault(iseen[id(ip)], []).append(iname)
                    else:
                        iseen[id(ip)] = iname
                for iname in iseen.values():
                    out += section("####", f"qr {name} {iname}", ihelp.get(iname) or "", inner.choices[iname], ialias.get(iname))
    # `qr run start|list|show|cancel` runs graphs; it has its own parser.
    rp = cli.run_parser()
    rsub = subparsers(rp)
    out += ["## Runs of a graph or flow", "", "`qr run` followed by one of these words works with runs instead of starting a sandbox.", ""]
    rhelp = {c.dest: c.help for c in rsub._choices_actions}
    rseen = {}
    for iname, ip in rsub.choices.items():
        if id(ip) not in rseen:
            rseen[id(ip)] = iname
            out += section("###", f"qr run {iname}", rhelp.get(iname) or "", ip, None)
    print("\n".join(out).rstrip() + "\n")


if __name__ == "__main__":
    main()
