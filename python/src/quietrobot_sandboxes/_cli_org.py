"""Organization governance, wallets, templates, audit, usage, policy, report, and docs CLI commands."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from . import _cli_account
from ._cli_common import _describe_limit, _limit, _print, _rules, _write
from ._cli_account import read_value
from .client import Sandboxes, SandboxesError
from .docs import search_docs


def _wallets_list(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.wallets()
    text = "\n".join(
        f"{w['name']:<16} {w['address']}  chains {', '.join(map(str, w['rules'].get('chains', []))) or 'none (set rules)'}"
        for w in rows
    ) or "no wallets yet (make one on the dashboard's Wallets page, or: qr wallets create NAME)"
    _cli_account._print(a, rows, text)
    return 0


def _wallets_create(qr: Sandboxes, a: argparse.Namespace) -> int:
    rules = json.loads(open(a.rules).read()) if a.rules else None
    out = qr.create_wallet(a.name, rules=rules)
    _cli_account._print(a, out, f"made {out['name']}: {out['address']}\nit signs nothing until its rules are set: qr wallets rules {out['name']} --set rules.json")
    return 0


def _wallets_rules(qr: Sandboxes, a: argparse.Namespace) -> int:
    out = qr.set_wallet_rules(a.name, json.loads(open(a.set).read())) if a.set else qr.wallet(a.name)
    _cli_account._print(a, out["rules"], json.dumps(out["rules"], indent=2))
    return 0


def _wallets_requests(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.wallet_requests(status=a.status, wallet=a.wallet_name)
    text = "\n".join(f"{r['createdAt'][:19]}  {r['status']:<8} {r.get('wallet', ''):<12} {r['summary']}" for r in rows) or "no requests"
    _cli_account._print(a, rows, text)
    return 0


def _wallets_delete(qr: Sandboxes, a: argparse.Namespace) -> int:
    out = qr.delete_wallet(a.name)
    _cli_account._print(a, out, f"deleted {out['name']} and its key")
    return 0


_WALLET_ACTIONS = {
    "list": _wallets_list,
    "ls": _wallets_list,
    "create": _wallets_create,
    "rules": _wallets_rules,
    "requests": _wallets_requests,
    "delete": _wallets_delete,
}


def cmd_wallets(qr: Sandboxes, a: argparse.Namespace) -> int:
    action = a.action or "list"
    handler = _WALLET_ACTIONS.get(action)
    if handler is None:
        raise SystemExit(f"qr wallets: unknown action {action}")
    return handler(qr, a)


def cmd_secrets(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.action == "limits":
        return cmd_secret_limits(qr, a)
    return _cli_account.cmd_secrets(qr, a, _describe_limit)


def _secret_budget_changes(qr: Sandboxes, a: argparse.Namespace) -> Optional[dict]:
    budget: dict = {}
    if a.per_run:
        budget["perRun"] = _limit(a.per_run, "--per-run")
    if a.per_month:
        budget["perMonth"] = _limit(a.per_month, "--per-month")
    if a.usd_per_request is not None:
        raise SystemExit("--usd-per-request: dollar limits were removed, because what a call costs isn't known for most services. Use --per-run or --per-month requests=N")
    if not budget:
        return None
    current = next((s for s in qr.secrets() if s["name"] == a.name), None)
    return {**((current or {}).get("budget") or {}), **budget}


def _secret_spend_changes(a: argparse.Namespace) -> tuple:
    if getattr(a, "clear_spend", False):
        return True, None
    spend_arg = getattr(a, "spend", None)
    if not spend_arg:
        return False, None
    try:
        return True, json.loads(spend_arg)
    except ValueError:
        raise SystemExit('qr: --spend must be JSON, like \'{"provider": "privacy", "autoUnder": 5000, "blockOver": 20000}\'')


def _secret_rule_and_budget_changes(qr: Sandboxes, a: argparse.Namespace) -> dict:
    changes: dict = {}
    if a.clear_rules:
        changes["rules"] = None
    elif a.rule:
        changes["rules"] = _rules(a.rule)
    if a.clear_budget:
        changes["budget"] = None
    else:
        merged_budget = _secret_budget_changes(qr, a)
        if merged_budget is not None:
            changes["budget"] = merged_budget
    return changes


def cmd_secret_limits(qr: Sandboxes, a: argparse.Namespace) -> int:
    changes = _secret_rule_and_budget_changes(qr, a)
    has_spend, spend_val = _secret_spend_changes(a)
    if has_spend:
        changes["spend"] = spend_val
    if not changes:
        raise SystemExit("nothing to change: pass --rule, --per-run, --per-month, --clear-rules, --clear-budget, --spend or --clear-spend")
    _print(a, qr.update_secret(a.name, **changes), f"{a.name}: rules and budget saved")
    return 0


def cmd_spend(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.action == "holds":
        holds = qr.spend_holds(a.status)
        _print(a, holds, "\n".join(f"{h['id']}  {h['status']:<9} {h['summary']}" for h in holds) or "nothing is waiting")
        return 0
    try:
        rules = json.loads(a.rules)
        event = json.loads(a.event) if a.event else None
        call = json.loads(a.call) if a.call else None
    except ValueError:
        raise SystemExit("qr: --rules, --event and --call must be JSON")
    r = qr.test_spend_rules(rules, event=event, call=call)
    _print(a, r, f"{r['action']}: {r['reason']}")
    return 0


def _audit_host(event: Dict[str, Any]) -> str:
    """Where a connection in the audit log was going, such as "  example.com:443"."""
    if not event["action"].startswith("egress."):
        return ""
    to = event.get("detail") or {}
    return f"  {to['host']}:{to.get('port')}" if to.get("host") else ""


def cmd_audit(qr: Sandboxes, a: argparse.Namespace) -> int:
    which = {"action": a.action, "from_time": a.from_time, "to_time": a.to_time}
    if a.all:
        rows = qr.export_audit(sandbox_id=a.id, **which)
    else:
        rows = (qr.get(a.id) if a.id else qr).audit(limit=a.limit, **which)
    text = "\n".join(f"{e['createdAt']}  {e['action']:<22} {e.get('actorLabel') or e['actorKind']}{_audit_host(e)}" for e in rows)
    _print(a, rows, text or "No events.")
    return 0


def _log_line(e: Dict[str, Any]) -> str:
    c = e.get("command")
    where = e["sandbox"].get("name") or e["sandbox"]["id"]
    line = f"{e['at'][:19]}Z  {where:<20} {'FAILED ' if e['failed'] else ''}"
    if not c:
        return line + e["text"]
    said = "\n".join(x.rstrip("\n") for x in (c["stdout"], c["stderr"]) if x)
    ended = "timed out" if c["timedOut"] else f"exit {c['exitCode']}"
    return "\n".join([f"{line}{c['cmd']}  ({ended}, {c['executionId']})", *(f"    {x}" for x in said.splitlines())])


def _item_line(i: Dict[str, Any]) -> str:
    where = i["job"]["repo"] if i["job"] else i["run"]["name"] if i["run"] else i["sandbox"].get("name") or i["sandbox"]["id"]
    ref = i["job"]["id"] if i["job"] else i["run"]["id"] if i["run"] else i["sandbox"]["id"]
    line = f"{i['at'][:19]}Z  {where:<20} {'FAILED ' if i['failed'] else ''}{i['text']}  ({', '.join(x for x in (i['status'], ref) if x)})"
    c = i.get("command")
    said = [c["stdout"], c["stderr"]] if c else [(i.get("output") or {}).get("text", "")]
    log = i.get("log")
    lines = [f"{m['step']}: {m['text']}" for m in log["matches"]] if log else "\n".join(x.rstrip("\n") for x in said if x).splitlines()
    return "\n".join([line, *(f"    {x}" for x in lines)])


def _search_all_logs(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.sandbox:
        raise SystemExit("--sandbox searches one sandbox: leave out --in")
    r = qr.search_all_logs(
        " ".join(a.words) or None, source=a.source, kind=a.kind, failed=a.failed, from_time=a.from_time, to_time=a.to_time,
        before=a.before, limit=a.limit, output_chars=a.output,
    )
    text = "\n".join(_item_line(i) for i in r["items"]) or f"Nothing found since {r['from']}. --from looks further back."
    if r["leftOut"]:
        text += f"\ntook too long and left out: {', '.join(r['leftOut'])}. Search it alone with --in, or a shorter time"
    if r["jobLogs"] and not r["jobLogs"]["saving"]:
        text += "\nGitHub jobs were searched by name only: qr runners save-logs CONNECTION on keeps their logs"
    if r["next"]:
        text += f"\nolder: --before {r['next']}"
    _print(a, r, text)
    return 0


def cmd_search_logs(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.source:
        return _search_all_logs(qr, a)
    if a.before and not a.before.isdigit():
        raise SystemExit("--before must be the number the last answer ended with")
    r = qr.search_logs(
        " ".join(a.words) or None, sandbox_id=a.sandbox, kind=a.kind, failed=a.failed, from_time=a.from_time, to_time=a.to_time,
        before=int(a.before) if a.before else None, limit=a.limit, output_chars=a.output,
    )
    text = "\n".join(_log_line(e) for e in r["entries"]) or f"Nothing found since {r['from']}. --from looks further back."
    if r["next"]:
        text += f"\nolder: --before {r['next']}"
    _print(a, r, text)
    return 0


def _seconds(start: str, end: Optional[str]) -> str:
    from datetime import datetime

    if not end:
        return "running"
    t0, t1 = (datetime.fromisoformat(t.replace("Z", "+00:00")) for t in (start, end))
    return f"{(t1 - t0).total_seconds():.1f} s"


def cmd_trace(qr: Sandboxes, a: argparse.Namespace) -> int:
    t = qr.trace(a.id, before=a.before)
    parents = {s.get("id"): s["parentId"] for s in t["spans"]}

    def depth(s: dict) -> int:
        n, up = 0, s["parentId"]
        while up and n < 8:
            n, up = n + 1, parents.get(up)
        return n

    rows = [
        (s["startedAt"], f"{s['startedAt'][11:19]}  {_seconds(s['startedAt'], s['endedAt']):>10}  {'FAILED' if s['failed'] else 'ok':<6}  "
         f"{'  ' * depth(s)}{(s.get('cmd') or s['name']).splitlines()[0]}")
        for s in t["spans"]
    ] + [(e["at"], f"{e['at'][11:19]}  {'':>10}  {'FAILED' if e['failed'] else '':<6}  {e['text']}") for e in t["events"]]
    head = f"{t['name']} ({t['id']}), started {t['startedAt'][:19]}Z" + (f", the oldest are left out (--before {t['next']} shows them)" if t.get("next") else ", the oldest are left out" if t["cut"] else "")
    if run := t.get("run"):
        minutes = lambda ms: f"{ms / 60_000:.1f} min"
        head += (f"\n{run['status']}: worked {minutes(run['workingMs'])}, waited {minutes(run['waitingMs'])}"
                 f" ({minutes(run['waitingForPersonMs'])} for a person). Quiet Robot charges ${run['costUsd']:.2f}, AI provider usage ${run['aiCostUsd']:.2f}")
    _print(a, t, "\n".join([head, *(line for _, line in sorted(rows, key=lambda r: r[0]))]))
    return 0


def cmd_alerts(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.mute:
        r = qr.mute_alert(a.mute, minutes=a.minutes)
        _print(a, r, f"Muted {r['id']} " + (f"until {r['mutedUntil'][:16]}Z" if r["mutedUntil"] else "for the rest of the run"))
        return 0
    if a.unmute:
        r = qr.unmute_alert(a.unmute)
        _print(a, r, f"Unmuted {r['id']}")
        return 0
    if a.slack:
        slack = {"url": _cli_account.read_value("Paste the address of your Slack incoming webhook (hidden): ")} if a.slack == "on" else None
        r = qr.update_alert_settings({"slack": slack})
        _print(a, r, "Alerts go to Slack. A test message is in the channel" if slack else "Alerts no longer go to Slack")
        return 0
    r = qr.alerts(state=a.state, run=a.run)
    _print(a, r, "\n".join(f"{x['id']}  {x['createdAt'][:16]}Z  {x['runName']} ({x['runId']}): {x['text']}" for x in r["alerts"]) or f"No {a.state} alerts")
    return 0


def cmd_usage(qr: Sandboxes, a: argparse.Namespace) -> int:
    _print(a, qr.usage(a.days))
    return 0


def cmd_ai_usage(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.ai_key_usage(days=a.days, key=a.key)
    money = lambda n: "$0" if not n else (f"${n:.4f}" if n < 0.01 else f"${n:.3f}" if n < 1 else f"${n:.2f}")
    lines = [f"Your AI keys, {r['from']} to {r['to']}: {money(r['total']['usd'])} estimated, {r['total']['requests']} calls"]
    for k in r["keys"]:
        lines.append(f"  {k['key']}  {money(k['total']['usd'])}")
        for s in k["bySource"]:
            tokens = s["tokensIn"] + s["tokensOut"] + s["cacheRead"] + s["cacheWrite"]
            lines.append(f"    {s['label']:<18} {s['requests']:>6} calls  {tokens:>10} tokens  {money(s['usd'])}")
    if not r["keys"]:
        lines.append("  No calls with your AI keys in this window.")
    lines.append("Estimated at list price; your provider's bill is the record.")
    _print(a, r, "\n".join(lines))
    return 0


def cmd_policy(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.policy()
    d = r.get("defaults") or {}
    lines = ["Defaults for new sandboxes:"]
    net = d.get("egressMode", "?")
    if d.get("egressAllow"):
        net += " (" + ", ".join(d["egressAllow"]) + ")"
    lines.append(f"  network      {net}{' locked' if d.get('egressLock') else ''}")
    if d.get("fixedAddress"):
        lines.append(f"  leaves from  {((qr.fixed_address().get('fixedAddress')) or {}).get('ip', '?')} (your fixed address)")
    if d.get("egressDeny"):
        lines.append(f"  always block {', '.join(d['egressDeny'])}")
    lines.append(f"  time limit   {d.get('timeoutSec')} s")
    lines.append(f"  at once      {d.get('maxConcurrent')}")
    cap = d.get("spendCapUsd")
    lines.append(f"  spend cap    {'none' if cap is None else f'${cap}'}")
    rules = [x for x in r.get("approvalRules") or [] if x.get("enabled")]
    if "previewHeld" in r:
        lines.append(f"Preview held commands: {'on' if r['previewHeld'] else 'off'}")
    if "agentTraces" in r:
        lines.append(f"Traces from your agents: {'on' if r['agentTraces'] else 'off'}")
    lines.append(f"Approval rules ({len(rules)} on):")
    for x in rules:
        lines.append(f"  {x.get('pattern')}  {x.get('description') or ''}".rstrip())
    lines.append("Change them on the dashboard's Policies page.")
    _print(a, r, "\n".join(lines))
    return 0


def _built_on(t: dict) -> str:
    return f"FROM quietrobot/{t['base']}" if t.get("base") else f"FROM {t.get('image') or '?'}"


def cmd_templates(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.templates()
    lines = ["Ours:"] + [f"  {t['name']:<18} {t.get('title') or ''}" for t in r.get("official", [])]
    lines += ["Yours:"] + ([f"  {t['name']:<18} {t['status']:<9} {_built_on(t)}" for t in r.get("templates", [])] or ["  none yet (qr template-build NAME Dockerfile)"])
    _print(a, r, "\n".join(lines))
    return 0


def cmd_template_build(qr: Sandboxes, a: argparse.Namespace) -> int:
    if bool(a.dockerfile) == bool(a.image):
        raise SystemExit("Give a Dockerfile, or --image for an image as it is")
    if a.image and (a.files or a.e2b):
        raise SystemExit("--files and --e2b go with a Dockerfile")
    dockerfile = None if a.image else sys.stdin.read() if a.dockerfile == "-" else Path(a.dockerfile).read_text()
    if a.start is None and (a.port or a.ready or a.start_in):
        raise SystemExit("--port, --ready and --start-in go with --start")
    if a.port and a.ready:
        raise SystemExit("Give --port or --ready, not both")
    if a.memory and not a.cpus:
        raise SystemExit("--memory goes with --cpus")
    start = {k: v for k, v in (("cmd", a.start), ("cwd", a.start_in), ("port", a.port), ("readyCmd", a.ready)) if v} or None
    files: Any = a.files
    if a.e2b:
        from .e2b import Template

        folder = a.files or ("." if a.dockerfile == "-" else Path(a.dockerfile).resolve().parent)
        made = Template(file_context_path=folder).from_dockerfile(dockerfile if "\n" in dockerfile else dockerfile + "\n")
        dockerfile, start = Template.to_dockerfile(made), start or made._start_command()
        files = made._files()
    if files:
        files = qr.send_template_files(files)
    size = {"cpus": a.cpus, "memory_mb": a.memory}
    try:
        existing = qr.template(a.name)
    except SandboxesError as err:
        if err.status != 404:
            raise
        existing = None
    if existing:
        # The settings first: a size the API refuses is refused before a build is paid for.
        changes = {k: v for k, v in (("cpus", a.cpus), ("memoryMb", a.memory), ("description", a.description)) if v}
        if changes:
            qr.update_template(a.name, **changes)
        # What isn't given stays as it is, as in the API. --e2b says it all: a Dockerfile without a CMD has no start command.
        qr.rebuild_template(a.name, dockerfile, files=files or (False if a.e2b else None), start=start or (False if a.e2b else None), image=a.image)
        t = qr.wait_for_template(a.name, on_log=_write(sys.stderr)) if not a.no_wait else qr.template(a.name)
    else:
        t = qr.create_template(a.name, dockerfile, a.description, wait=not a.no_wait, on_log=_write(sys.stderr), files=files, start=start, image=a.image, **size)
    for w in t.get("warnings") or []:
        print(f"warning: {w}", file=sys.stderr)
    _print(a, t, f"{t['name']} {t['status']}" + ("" if t["status"] == "ready" else f" (check with: qr template {t['name']})"))
    return 0


def cmd_registries(qr: Sandboxes, a: argparse.Namespace) -> int:
    if a.action == "add":
        password = read_value(f"Password or token for {a.address} (hidden): ", a.stdin)
        r = qr.add_registry(a.address, a.username, password)
        _print(a, r, f"{r['address']} saved. Templates can now start from its private images.")
        return 0
    rows = qr.registries()
    text = "\n".join(f"{r['address']:<40} {r['username']:<24} last used {r.get('lastUsedAt') or 'never'}" for r in rows)
    _print(a, rows, text or "no registry logins yet (qr registries add ADDRESS --username NAME)")
    return 0


def cmd_template(qr: Sandboxes, a: argparse.Namespace) -> int:
    t = qr.template(a.name)
    builds = t.get("builds") or []
    text = f"{t['name']} {t['status']} {_built_on(t)}"
    if t.get("start"):
        text += f"\nstarts: {t['start']['cmd']}"
    if t.get("cpus"):
        text += f"\nsize: {t['cpus']} vCPUs, {t['memoryMb']} MB"
    if builds and a.log:
        text += "\n" + (qr.template_build(builds[0]["id"]).get("log") or "")
    elif builds and builds[0].get("error"):
        text += f"\nlast build failed: {builds[0]['error']}"
    _print(a, t, text)
    return 0


def cmd_template_rm(qr: Sandboxes, a: argparse.Namespace) -> int:
    _print(a, qr.delete_template(a.name), f"{a.name} deleted")
    return 0


def cmd_report(qr: Sandboxes, a: argparse.Namespace) -> int:
    sbx = qr.get(a.id)
    if a.pdf:
        data = sbx.report_pdf()
        with open(a.pdf, "wb") as f:
            f.write(data)
        print(f"wrote {a.pdf} ({len(data)} bytes)")
        return 0
    _print(a, sbx.report())
    return 0


def cmd_docs(qr: Optional[Sandboxes], a: argparse.Namespace) -> int:
    """Search the docs. Needs no key."""
    r = search_docs(" ".join(a.query), product=a.product, limit=a.limit)
    text = "\n\n".join(
        f"{h['title']}{': ' + h['heading'] if h['heading'] else ''}\n  {h['markdown']}\n  {h['snippet']}" for h in r["results"]
    ) or (f"Nothing found. Did you mean: {r['didYouMean']}?" if r.get("didYouMean") else "Nothing found. The index is https://www.quietrobot.ai/docs/llms.txt")
    _print(a, r, text)
    return 0


def limits_args(sl: argparse.ArgumentParser) -> None:
    sl.add_argument("name")
    sl.add_argument(
        "--rule",
        action="append",
        metavar="'METHODS PATHS'",
        help="an allowed call, like 'POST /v1/chat/completions' or 'GET,HEAD /v1/models/*'; * is one path part, ** any number. Once set, other calls are refused (repeatable; replaces the list)",
    )
    sl.add_argument("--clear-rules", action="store_true", help="allow any call to the secret's hosts again")
    sl.add_argument("--per-run", metavar="requests=N", help="limit for one sandbox, or one whole Playground run")
    sl.add_argument("--per-month", metavar="requests=N", help="limit for a calendar month (UTC)")
    sl.add_argument("--usd-per-request", type=float, metavar="X", help=argparse.SUPPRESS)
    sl.add_argument("--clear-budget", action="store_true", help="remove the budget")
    sl.add_argument("--spend", metavar="JSON", help='spending rules for a card key (Privacy.com), in cents: \'{"provider": "privacy", "autoUnder": 5000, "blockOver": 20000, "newMerchants": "ask"}\'')
    sl.add_argument("--clear-spend", action="store_true", help="remove the spending rules")


def add_governance_and_wallet_parsers(sub: Any, add: Any, common: argparse.ArgumentParser) -> None:
    _cli_account.add_secrets_parser(sub, common, cmd_secrets, limits_args)
    limits_args(add("secret-limits", cmd_secret_limits, "set which calls a stored secret may make and how much it may be used"))
    sp = add("spend", cmd_spend, "card keys: see what is waiting for a person, or try spending rules")
    spa = sp.add_subparsers(dest="action", required=True)
    sph = spa.add_parser("holds", parents=[common], help="card actions and charges waiting for a person (a person decides them on the Approvals page)")
    sph.add_argument("--status", choices=["pending", "approved", "denied", "used", "expired"], help="only holds in this state")
    spt = spa.add_parser("test", parents=[common], help="try spending rules on one card action or charge, without saving or sending anything")
    spt.add_argument("--rules", required=True, metavar="JSON", help='spending rules in cents, like {"provider": "privacy", "autoUnder": 5000, "blockOver": 20000}')
    spt.add_argument("--event", metavar="JSON", help='like {"kind": "charge", "amountCents": 4200, "merchant": "Acme"}')
    spt.add_argument("--call", metavar="JSON", help='a call to Privacy\'s API, like {"method": "POST", "path": "/v1/cards", "body": {"type": "SINGLE_USE", "spend_limit": 2500}}')
    _cli_account.add_approvals_parser(sub, common, _cli_account.cmd_approvals)
    wl = sub.add_parser(
        "wallets",
        aliases=["wallet"],
        parents=[common],
        help="wallets whose keys sign for sandboxes but never leave: list, create, rules, requests",
        description="Wallets whose private keys never leave Quiet Robot. A sandbox started with --wallet NAME asks one for each transaction; the rules sign it, hold it for a person, or refuse it.",
    )
    wl.set_defaults(fn=cmd_wallets, action=None)
    wa = wl.add_subparsers(dest="action")
    wa.add_parser("list", aliases=["ls"], parents=[common], help="your wallets with addresses and rules (never keys)")
    wc = wa.add_parser("create", parents=[common], help="make a wallet whose key is generated on our servers (an owner or admin signed in to the dashboard; with a key, use the dashboard)")
    wc.add_argument("name")
    wc.add_argument("--rules", metavar="FILE", help="a JSON file of rules to start with")
    wr = wa.add_parser("rules", parents=[common], help="show a wallet's rules, or replace them from a JSON file")
    wr.add_argument("name")
    wr.add_argument("--set", metavar="FILE", help="replace the rules with this JSON file")
    wq = wa.add_parser("requests", aliases=["requests"], parents=[common], help="what sandboxes asked wallets to sign")
    wq.add_argument("--status", choices=["signed", "held", "approved", "denied", "expired", "refused"])
    wq.add_argument("--wallet", dest="wallet_name")
    wd = wa.add_parser("delete", parents=[common], help="delete a wallet and its key for good")
    wd.add_argument("name")


def add_org_and_template_parsers(add: Any, common: argparse.ArgumentParser) -> None:
    sl = add("search-logs", cmd_search_logs, "search what happened in every sandbox: commands, their output, connections and errors")
    sl.add_argument("words", nargs="*", help="words in a command, its output or a host; leave out for everything")
    sl.add_argument("--in", dest="source", choices=["all", "sandboxes", "runs", "jobs"], help="all: sandboxes, Playground runs and GitHub jobs at once; or only one of them")
    sl.add_argument("--sandbox", metavar="ID", help="only this sandbox, by id or name")
    sl.add_argument("--failed", action="store_true", help="only what failed")
    sl.add_argument("--kind", choices=["activity", "commands", "network", "all"], help="default activity: all but allowed connections")
    sl.add_argument("--from", dest="from_time", metavar="TIME", help="such as 2027-01-15T09:00:00Z (default: the last 24 hours)")
    sl.add_argument("--to", dest="to_time", metavar="TIME", help="up to this time")
    sl.add_argument("--limit", type=int, help="1 to 200 entries, default 50")
    sl.add_argument("--before", metavar="NEXT", help="older entries: what the last answer ended with")
    sl.add_argument("--output", type=int, metavar="CHARS", help="how much of each command's output, up to 16000 characters (default 2000)")
    c = add("trace", cmd_trace, "one sandbox or Playground run laid out in time: its commands, how long each took and what failed")
    c.add_argument("id", help="a sandbox's id or name, or run_...")
    c.add_argument("--before", metavar="TIME", help="only what started before this")
    al = add("alerts", cmd_alerts, "Playground runs that need a look: stuck, failing again and again, or costing far more than usual")
    al.add_argument("--state", choices=["open", "muted", "cleared"], default="open")
    al.add_argument("--run", metavar="RUN", help="only this run's")
    change = al.add_mutually_exclusive_group()
    change.add_argument("--mute", metavar="ALERT", help="mute one, for the rest of its run or for --minutes")
    change.add_argument("--unmute", metavar="ALERT", help="unmute one")
    change.add_argument("--slack", choices=["on", "off"], help="send alerts to a Slack channel (Pro): asks for the address of an incoming webhook, or reads it from stdin")
    al.add_argument("--minutes", type=int, help="with --mute: 15 to 43200")
    au = add("audit", cmd_audit, "show the audit log (for one sandbox, or the organization)")
    au.add_argument("id", nargs="?")
    many = au.add_mutually_exclusive_group()
    many.add_argument("--limit", type=int, help="1 to 1000 events, default 100")
    many.add_argument("--all", action="store_true", help="every event, however many there are (with --json, to keep a copy)")
    au.add_argument("--action", metavar="KIND", help="one kind of event, such as exec.run")
    au.add_argument("--from", dest="from_time", metavar="TIME", help="from this time on, such as 2027-01-15T09:00:00Z")
    au.add_argument("--to", dest="to_time", metavar="TIME", help="before this time")
    add("usage", cmd_usage, "show this month's usage and limits").add_argument("--days", type=int)
    add("policy", cmd_policy, "show your organization's rules: defaults for new sandboxes and the approval rules")
    aiu = add("ai-usage", cmd_ai_usage, "show what your own Claude and OpenAI keys were used for, and the estimated cost")
    aiu.add_argument("--days", type=int, help="1 to 400, default 30")
    aiu.add_argument("--key", help="one key, by its secret name")
    add("templates", cmd_templates, "list our templates and yours")
    tb = add("template-build", cmd_template_build, "build (or rebuild) your own template from a Dockerfile", ["build"])
    tb.add_argument("name")
    tb.add_argument("dockerfile", nargs="?", help="path to the Dockerfile, or - for stdin")
    tb.add_argument("--image", help="instead of a Dockerfile: an image as it is, such as node:24 or a private one (see qr registries)")
    tb.add_argument("--description")
    tb.add_argument("--files", metavar="FOLDER", help="the folder COPY and ADD take from; its .dockerignore is followed")
    tb.add_argument("--start", metavar="COMMAND", help="what every new sandbox runs, such as 'npm start'")
    tb.add_argument("--start-in", metavar="FOLDER", help="the folder --start runs in")
    tb.add_argument("--port", type=int, help="a new sandbox is ready once something listens on this port")
    tb.add_argument("--ready", metavar="COMMAND", help="or once this command exits 0")
    tb.add_argument("--cpus", type=int, help="vCPUs of a sandbox that names no size")
    tb.add_argument("--memory", type=int, metavar="MB", help="memory of a sandbox that names no size; with --cpus")
    tb.add_argument("--e2b", action="store_true", help="the Dockerfile was written for E2B: add its user and home folder, copy from the Dockerfile's folder, and start its CMD")
    tb.add_argument("--no-wait", action="store_true", help="return once the build has started")
    rg = add("registries", cmd_registries, "logins to private registries, so your templates can start from their images")
    acts = rg.add_subparsers(dest="action")
    acts.add_parser("list", parents=[common], help="your saved logins (never passwords)")
    ra = acts.add_parser("add", parents=[common], help="save a login once the registry accepts it; prompts for the password (or reads stdin)")
    ra.add_argument("address", help="a registry or part of one, such as ghcr.io/acme or 123456789012.dkr.ecr.us-east-1.amazonaws.com")
    ra.add_argument("--username", required=True, help="for Amazon ECR, an access key id (its secret key is the password)")
    ra.add_argument("--stdin", action="store_true", help="read the password from stdin even in a terminal")
    tg = add("template", cmd_template, "show one of your templates")
    tg.add_argument("name")
    tg.add_argument("--log", action="store_true", help="print the latest build's log")
    add("template-rm", cmd_template_rm, "delete one of your templates").add_argument("name")
    rp = add("report", cmd_report, "what the agent did in a sandbox, from the audit log")
    rp.add_argument("id")
    rp.add_argument("--pdf", metavar="FILE", help="save it as a PDF")


def add_docs_parser(add: Any) -> None:
    dc = add("docs", cmd_docs, "search the docs (no key needed); each answer links its Markdown page")
    dc.add_argument("query", nargs="+", help="what you want to know, in plain words")
    dc.add_argument("--product", choices=["sandboxes", "runners", "playground", "kip", "sithu", "insights"], help="only this product's docs")
    dc.add_argument("--limit", type=int, default=6, help="how many sections (default 6)")
