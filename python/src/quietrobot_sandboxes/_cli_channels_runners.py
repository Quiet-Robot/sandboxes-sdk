"""Channels, GitHub Actions runners, and support request CLI commands."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Optional

from ._cli_common import _print, _usd
from .client import Channels, Sandboxes


def _msg_line(m: dict) -> str:
    body = m.get("body")
    text = body if isinstance(body, str) else json.dumps(body)
    who = (m.get("from") or {}).get("label") or ""
    return f"{m['seq']:>6}  {who:<28} {text}"


def cmd_channels(qr: Optional[Sandboxes], a: argparse.Namespace) -> int:
    """Channels: from your machine with an API key, or inside a sandbox started
    with --channel (through $QR_CHANNELS_URL, no key)."""
    ch = qr.channels if qr is not None else Channels.in_sandbox()
    if a.action in ("list", "ls"):
        rows = ch.list()
        text = "\n".join(f"{c['name']:<32} last {c['lastSeq']:<7} kept {c['messages']:<7} waiting {c['waiting']}" for c in rows)
        _print(a, rows, text or "No channels yet. qr channels send <name> <message> makes one.")
    elif a.action == "send":
        raw = sys.stdin.read() if a.body == "-" else a.body
        try:
            body = json.loads(raw) if a.as_json else raw
        except ValueError:
            print("qr channels send: --json-body was given but the message isn't JSON", file=sys.stderr)
            return 2
        m = ch.send(a.name, body)
        _print(a, m, f"sent #{m['seq']} to {a.name}")
    elif a.action == "read":
        after: Any = a.after
        while True:
            r = ch.read(a.name, after=after, limit=a.limit, wait=25 if a.follow else a.wait)
            if a.json:
                for m in r["messages"]:
                    print(json.dumps(m), flush=True)
            else:
                for m in r["messages"]:
                    print(_msg_line(m), flush=True)
                if not r["messages"] and not a.follow:
                    print("No messages." if after in (0, "0") else f"No messages after #{after}.")
            after = r["next"]
            if not a.follow:
                break
    elif a.action == "take":
        m = ch.take(a.name, lease_sec=a.lease, wait=a.wait)
        if m is None:
            _print(a, None, "Nothing to take.")
            return 3
        _print(a, m, _msg_line(m) + (f"\n(ack it within {a.lease} s: qr channels ack {a.name} {m['seq']})" if a.lease else ""))
    elif a.action == "ack":
        _print(a, ch.ack(a.name, a.seq), f"acked #{a.seq}")
    elif a.action == "delete":
        _print(a, ch.delete(a.name), f"deleted {a.name} and its messages")
    return 0


def cmd_runners(qr: Sandboxes, a: argparse.Namespace) -> int:
    """GitHub Actions runners: connections, recent jobs with their cost, savings, and the app install link."""
    gr = qr.github_runners
    if a.action in ("list", "ls"):
        rows = gr.list()
        text = "\n".join(
            f"{p['id']:<24} {p['name']:<24} {p.get('source', 'token'):<6} {p['cpus']} vCPU {p['cpuClass']:<12} "
            f"{'on' if p['enabled'] else 'off':<4} forks {p.get('forkPullRequests', 'block')}"
            for p in rows
        )
        _print(a, rows, text or "No GitHub connections. qr runners app prints the link that installs the GitHub App.")
    elif a.action == "jobs":
        rows = gr.jobs(limit=a.limit, repo=a.repo, status=a.status)
        text = "\n".join(
            f"{j['repo']:<28} {(j.get('jobName') or str(j['githubJobId']))[:28]:<28} {j['status']:<9} {j['cpus']} vCPU "
            f"cost {_usd(j.get('costUsd')):<9} github {_usd(j.get('githubUsd'))}"
            for j in rows
        )
        _print(a, rows, text or "No jobs yet. Put runs-on: quietrobot in a workflow.")
    elif a.action == "job":
        r = gr.job(a.job)
        j = r["job"]
        steps = "\n".join(f"  {(st.get('conclusion') or '-'):<10} {st.get('name', '')}  {st['seconds']} s" if st.get("seconds") is not None else f"  {(st.get('conclusion') or '-'):<10} {st.get('name', '')}" for st in j.get("steps") or [])
        head = (
            f"{j['repo']}  {j.get('workflow') or ''} {j.get('jobName') or ''}  [{j['status']}{'/' + j['conclusion'] if j.get('conclusion') else ''}]\n"
            f"waited {j.get('waitSec')} s, billed {j.get('billedSec')} s, cost {_usd(j.get('costUsd'))}, GitHub-hosted {_usd(j.get('githubUsd'))}"
            + (f"\n{j['failure']['message']}" if j.get("failure") else "")
            + (f"\n{j['githubUrl']}" if j.get("githubUrl") else "")
        )
        if a.log:
            lg = gr.job_log(a.job, sections=True)
            body = "\n".join(f"\n== {sec['name']}{' (failed)' if sec['failed'] else ''}\n" + "\n".join(ln["t"] for ln in sec["lines"]) for sec in lg["sections"])
            _print(a, {**r, "log": lg}, head + ("\n" + steps if steps else "") + "\n" + body)
        else:
            _print(a, r, head + ("\n" + steps if steps else ""))
    elif a.action == "rerun":
        r = gr.rerun_job(a.job, debug=a.debug)
        _print(a, r, f"Started again. The new job shows up in `qr runners jobs` in a few seconds. {r['runUrl']}")
    elif a.action == "savings":
        s = gr.summary(days=a.days)
        pct = f" ({s['savedPct']}% less)" if s.get("savedPct") is not None else ""
        wait = f"{s['medianStartSec']} s" if s.get("medianStartSec") is not None else "-"
        _print(
            a,
            s,
            f"Last {s['days']} days: {s['jobs']} jobs, {s['minutes']} sandbox minutes, {_usd(s['costUsd'])}.\n"
            f"GitHub-hosted runners would have charged {_usd(s['githubUsd'])} for the same jobs: saved {_usd(s['savedUsd'])}{pct}.\n"
            f"Median wait to start: {wait}.",
        )
    elif a.action == "setup":
        r = gr.setup(size=a.size)
        todo = r["checklist"]["current"]
        lines = [f"{'x' if i['done'] else ' '} {i['title']}: {i['detail']}" for i in r["checklist"]["items"]]
        text = "\n".join(lines) + f"\n\nNext: {todo or 'all done'}. Credit: {r['credit']['message']}\nruns-on: {r['runsOn']}"
        if a.agent:
            text = r["agentInstructions"]
        _print(a, r, text)
    elif a.action == "cache":
        if a.purge:
            if not a.repo:
                raise SystemExit("--purge needs --repo owner/name")
            _print(a, (r := gr.purge_cache(a.connection, a.repo)), f"Removed {r['deleted']} caches of {r['repository']} ({r['freedBytes'] / 1e6:.1f} MB).")
        else:
            c = gr.cache(a.connection, repository=a.repo)
            text = "\n".join(f"{r['repository']:<36} {r['sizeBytes'] / 1e6:>9.1f} MB  {r['entries']} entries" for r in c["repositories"])
            head = f"{'on' if c['enabled'] else 'off'}: {c['totalBytes'] / 1e6:.1f} MB; limit {c['limitBytes'] / 1e9:.0f} GB per repository, {c['orgLimitBytes'] / 1e9:.0f} GB in all; unused {c['unusedDays']} days are removed"
            _print(a, c, head + ("\n" + text if text else ""))
    elif a.action == "app":
        r = gr.app()
        if not r.get("available"):
            _print(a, r, "The GitHub App isn't offered yet. Connect with a token on the dashboard's GitHub runners page.")
        else:
            inst = ", ".join(i["account"] for i in r.get("installations", [])) or "none yet"
            _print(a, r, f"Install the GitHub App (opens GitHub in your browser): {r['installUrl']}\nConnected: {inst}")
    return 0


def cmd_support(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Support requests: ask a person at Quiet Robot for help, and read our answers."""
    if a.action == "new":
        message = a.message if a.message != "-" else sys.stdin.read()
        r = qr.contact_support(message, subject=a.subject, topic=a.topic, sandbox_id=a.sandbox)
        _print(a, r, f"#{r['number']} {r['id']}: {r['message']}")
    elif a.action == "show":
        r = qr.support_request(a.id)
        lines = [f"#{r['number']} {r['subject']} ({r['status']})", ""]
        for m in r["messages"]:
            who = "You" if m["from"] == "you" else "Quiet Robot" + (f" ({m['authorName']})" if m.get("authorName") else "")
            lines += [f"{m['createdAt']}  {who}", m["body"], ""]
        _print(a, r, "\n".join(lines).rstrip())
    elif a.action == "reply":
        message = a.message if a.message != "-" else sys.stdin.read()
        _print(a, qr.reply_to_support(a.id, message), "sent")
    else:
        rows = qr.support_requests()
        text = "\n".join(f"#{r['number']:<5} {r['status']:<8} {r['lastMessageAt'][:16].replace('T', ' ')}  {r['id']}  {r['subject']}" for r in rows)
        _print(a, rows, text or 'No support requests. Ask with: qr support new "what you need"')
    return 0


def add_support_parser(add: Any, common: argparse.ArgumentParser) -> None:
    sp = add("support", cmd_support, "ask Quiet Robot for help and read our answers: list, new, show, reply")
    spa = sp.add_subparsers(dest="action")
    spn = spa.add_parser("new", help="open a support request; we answer by email", parents=[common])
    spn.add_argument("message", help="what you need help with (or - for stdin)")
    spn.add_argument("--subject", help="a short title (default: the topic or the message's first line)")
    spn.add_argument("--topic", help="what it's about", choices=["Something isn't working", "Billing", "Account access", "My account is frozen", "Feature request", "Other"])
    spn.add_argument("--sandbox", help="the sandbox it's about")
    spa.add_parser("show", help="a request and its conversation", parents=[common]).add_argument("id", help="the request's id, from qr support")
    spr = spa.add_parser("reply", help="add to a request (a closed one opens again)", parents=[common])
    spr.add_argument("id", help="the request's id, from qr support")
    spr.add_argument("message", help="your reply (or - for stdin)")


def add_channels_parser(sub: Any, common: argparse.ArgumentParser) -> None:
    chp = sub.add_parser(
        "channels",
        aliases=["channel"],
        help="messages between sandboxes: list, send, read (-f follows), take, ack, delete. Works inside a sandbox started with --channel, with no key",
    )
    chp.set_defaults(fn=cmd_channels)
    cha = chp.add_subparsers(dest="action", required=True)
    cha.add_parser("list", aliases=["ls"], parents=[common], help="channels you can use, with counts")
    cs = cha.add_parser("send", parents=[common], help="send a message (text, or JSON with --json-body; - reads stdin)")
    cs.add_argument("name")
    cs.add_argument("body")
    cs.add_argument("--json-body", dest="as_json", action="store_true", help="the message is JSON (an object, list or number), not text")
    cr = cha.add_parser("read", parents=[common], help="messages after a number, oldest first")
    cr.add_argument("name")
    cr.add_argument("--after", default=0, help='a message number, or "latest" for only new ones (default 0: the oldest kept)')
    cr.add_argument("--limit", type=int)
    cr.add_argument("--wait", type=int, help="seconds to wait for a message (up to 25)")
    cr.add_argument("-f", "--follow", action="store_true", help="keep printing new messages")
    ct = cha.add_parser("take", parents=[common], help="take the next message nobody has (exit 3 when none)")
    ct.add_argument("name")
    ct.add_argument("--lease", type=int, metavar="SECONDS", help="give it back unless acked in time")
    ct.add_argument("--wait", type=int, help="seconds to wait for one (up to 25)")
    ck = cha.add_parser("ack", parents=[common], help="mark a message you took with a lease as done")
    ck.add_argument("name")
    ck.add_argument("seq", type=int)
    cha.add_parser("delete", parents=[common], help="delete a channel and its messages").add_argument("name")


def add_runners_parser(sub: Any, common: argparse.ArgumentParser) -> None:
    rup = sub.add_parser("runners", aliases=["runner"], help="GitHub Actions runners: list connections, jobs with cost, savings vs GitHub-hosted, app (the install link)")
    rup.set_defaults(fn=cmd_runners)
    rua = rup.add_subparsers(dest="action", required=True)
    rua.add_parser("list", aliases=["ls"], parents=[common], help="connected GitHub accounts and repositories")
    rj = rua.add_parser("jobs", parents=[common], help="recent jobs, newest first, with cost and GitHub's price for the same")
    rj.add_argument("--limit", type=int, help="how many jobs (up to 200)")
    rj.add_argument("--repo", help="only one repository, owner/name")
    rj.add_argument("--status", help="only one status, such as done, failed or skipped")
    rjob = rua.add_parser("job", parents=[common], help="one job: status, steps, cost; --log adds GitHub's log split into steps")
    rjob.add_argument("job", help="the job's id (qr runners jobs --json)")
    rjob.add_argument("--log", action="store_true", help="also read GitHub's log of the job")
    rre = rua.add_parser("rerun", parents=[common], help="re-run a finished job on GitHub, like its Re-run button")
    rre.add_argument("job", help="the job's id")
    rre.add_argument("--debug", action="store_true", help="turn on GitHub's debug logging for the new run")
    rua.add_parser("savings", parents=[common], help="spend, GitHub-hosted price for the same jobs, and the median wait").add_argument("--days", type=int)
    rsu = rua.add_parser("setup", parents=[common], help="the guided setup: next step, machines with prices, credit check, the runs-on label")
    rsu.add_argument("--size", help="a size id like eco-2 or performance-4")
    rsu.add_argument("--agent", action="store_true", help="print the instructions to paste into a coding agent")
    rc = rua.add_parser("cache", parents=[common], help="what a connection's Actions cache holds; --purge --repo clears one repository")
    rc.add_argument("connection", help="the connection's id (qr runners list)")
    rc.add_argument("--repo", help="one repository, owner/name")
    rc.add_argument("--purge", action="store_true", help="remove every cache of --repo (cannot be undone)")
    rua.add_parser("app", parents=[common], help="the link that installs the GitHub App, and what's connected")
