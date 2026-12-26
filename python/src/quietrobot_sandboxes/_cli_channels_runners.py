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


def _channels_list(ch: Any, a: argparse.Namespace) -> int:
    rows = ch.list()
    text = "\n".join(f"{c['name']:<32} last {c['lastSeq']:<7} kept {c['messages']:<7} waiting {c['waiting']}" for c in rows)
    _print(a, rows, text or "No channels yet. qr channels send <name> <message> makes one.")
    return 0


def _channels_send(ch: Any, a: argparse.Namespace) -> int:
    raw = sys.stdin.read() if a.body == "-" else a.body
    try:
        body = json.loads(raw) if a.as_json else raw
    except ValueError:
        print("qr channels send: --json-body was given but the message isn't JSON", file=sys.stderr)
        return 2
    m = ch.send(a.name, body)
    _print(a, m, f"sent #{m['seq']} to {a.name}")
    return 0


def _print_channel_messages(a: argparse.Namespace, messages: list, after: Any) -> None:
    if a.json:
        for m in messages:
            print(json.dumps(m), flush=True)
        return
    for m in messages:
        print(_msg_line(m), flush=True)
    if not messages and not a.follow:
        print("No messages." if after in (0, "0") else f"No messages after #{after}.")


def _channels_read(ch: Any, a: argparse.Namespace) -> int:
    after: Any = a.after
    while True:
        r = ch.read(a.name, after=after, limit=a.limit, wait=25 if a.follow else a.wait)
        _print_channel_messages(a, r["messages"], after)
        after = r["next"]
        if not a.follow:
            return 0


def _channels_take(ch: Any, a: argparse.Namespace) -> int:
    m = ch.take(a.name, lease_sec=a.lease, wait=a.wait)
    if m is None:
        _print(a, None, "Nothing to take.")
        return 3
    suffix = f"\n(ack it within {a.lease} s: qr channels ack {a.name} {m['seq']})" if a.lease else ""
    _print(a, m, _msg_line(m) + suffix)
    return 0


def _channels_ack(ch: Any, a: argparse.Namespace) -> int:
    _print(a, ch.ack(a.name, a.seq), f"acked #{a.seq}")
    return 0


def _channels_delete(ch: Any, a: argparse.Namespace) -> int:
    _print(a, ch.delete(a.name), f"deleted {a.name} and its messages")
    return 0


_CHANNEL_ACTIONS = {
    "list": _channels_list,
    "ls": _channels_list,
    "send": _channels_send,
    "read": _channels_read,
    "take": _channels_take,
    "ack": _channels_ack,
    "delete": _channels_delete,
}


def cmd_channels(qr: Optional[Sandboxes], a: argparse.Namespace) -> int:
    """Channels: from your machine with an API key, or inside a sandbox started
    with --channel (through $QR_CHANNELS_URL, no key)."""
    ch = qr.channels if qr is not None else Channels.in_sandbox()
    handler = _CHANNEL_ACTIONS.get(a.action)
    return handler(ch, a) if handler else 0


def _runners_list(gr: Any, a: argparse.Namespace) -> int:
    rows = gr.list()
    text = "\n".join(
        f"{p['id']:<24} {p['name']:<24} {p.get('source', 'token'):<6} {p['cpus']} vCPU {p['cpuClass']:<12} "
        f"{'on' if p['enabled'] else 'off':<4} forks {p.get('forkPullRequests', 'block')}"
        for p in rows
    )
    _print(a, rows, text or "No GitHub connections. qr runners app prints the link that installs the GitHub App.")
    return 0


def _runners_jobs(gr: Any, a: argparse.Namespace) -> int:
    rows = gr.jobs(limit=a.limit, repo=a.repo, status=a.status, q=a.find, failed=a.failed or None, before=a.before)
    text = "\n".join(
        f"{j['repo']:<28} {(j.get('jobName') or str(j['githubJobId']))[:28]:<28} {j['status']:<9} {j['cpus']} vCPU "
        f"cost {_usd(j.get('costUsd')):<9} github {_usd(j.get('githubUsd'))}"
        for j in rows
    )
    _print(a, rows, text or "No jobs yet. Put runs-on: quietrobot in a workflow.")
    return 0


def _format_runner_job_head(j: dict) -> str:
    conclusion = "/" + j["conclusion"] if j.get("conclusion") else ""
    failure = f"\n{j['failure']['message']}" if j.get("failure") else ""
    url = f"\n{j['githubUrl']}" if j.get("githubUrl") else ""
    return (
        f"{j['repo']}  {j.get('workflow') or ''} {j.get('jobName') or ''}  [{j['status']}{conclusion}]\n"
        f"waited {j.get('waitSec')} s, billed {j.get('billedSec')} s, cost {_usd(j.get('costUsd'))}, GitHub-hosted {_usd(j.get('githubUsd'))}"
        f"{failure}{url}"
    )


def _format_runner_job_steps(j: dict) -> str:
    lines = []
    for st in j.get("steps") or []:
        base = f"  {(st.get('conclusion') or '-'):<10} {st.get('name', '')}"
        lines.append(f"{base}  {st['seconds']} s" if st.get("seconds") is not None else base)
    return "\n".join(lines)


def _runners_job(gr: Any, a: argparse.Namespace) -> int:
    r = gr.job(a.job)
    j = r["job"]
    steps = _format_runner_job_steps(j)
    summary = _format_runner_job_head(j) + ("\n" + steps if steps else "")
    if a.log:
        lg = gr.job_log(a.job, sections=True)
        body = "\n".join(f"\n== {sec['name']}{' (failed)' if sec['failed'] else ''}\n" + "\n".join(ln["t"] for ln in sec["lines"]) for sec in lg["sections"])
        _print(a, {**r, "log": lg}, summary + "\n" + body)
    else:
        _print(a, r, summary)
    return 0


def _format_log_hit(h: dict) -> str:
    j = h["job"]
    more = h["count"] - len(h["matches"])
    lines = [f"{j['endedAt'][:19]}Z  {j['repo']}  {j.get('workflow') or ''} / {j.get('name') or ''}  [{j.get('conclusion') or '-'}]  {j['id']}"]
    lines += [f"    {m['step']}: {m['text'].strip()}" for m in h["matches"]]
    return "\n".join(lines + ([f"    and {more} more line{'s' if more > 1 else ''}"] if more else []))


def _runners_search_logs(gr: Any, a: argparse.Namespace) -> int:
    r = gr.search_logs(
        " ".join(a.words), repo=a.repo, workflow=a.workflow, job=a.job, failed=a.failed, from_time=a.from_time, to_time=a.to_time,
        before=a.before, limit=a.limit, matches=a.matches,
    )
    none = f"Nothing found since {r['from']}. --from looks further back."
    if not r["saving"]:
        none = "No connection saves its job logs. Turn it on with: qr runners save-logs CONNECTION on"
    text = "\n".join(_format_log_hit(h) for h in r["jobs"]) or none
    if r["noPermission"]:
        text += f"\n{r['noPermission']} jobs' logs couldn't be read: the connection needs the Actions: Read-only permission on GitHub"
    if r["next"]:
        text += f"\nolder: --before {r['next']}"
    _print(a, r, text)
    return 0


def _runners_save_logs(gr: Any, a: argparse.Namespace) -> int:
    r = gr.update(a.connection, saveLogs=a.on == "on")
    _print(a, r, "Finished jobs' logs are saved from now on, and those of the last two days." if a.on == "on" else "Job logs are no longer saved, and the saved copies are deleted.")
    return 0


def _runners_rerun(gr: Any, a: argparse.Namespace) -> int:
    r = gr.rerun_job(a.job, debug=a.debug)
    _print(a, r, f"Started again. The new job shows up in `qr runners jobs` in a few seconds. {r['runUrl']}")
    return 0


def _runners_savings(gr: Any, a: argparse.Namespace) -> int:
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
    return 0


def _runners_setup(gr: Any, a: argparse.Namespace) -> int:
    r = gr.setup(size=a.size)
    todo = r["checklist"]["current"]
    lines = [f"{'x' if i['done'] else ' '} {i['title']}: {i['detail']}" for i in r["checklist"]["items"]]
    text = "\n".join(lines) + f"\n\nNext: {todo or 'all done'}. Credit: {r['credit']['message']}\nruns-on: {r['runsOn']}"
    _print(a, r, r["agentInstructions"] if a.agent else text)
    return 0


def _hit_rate(name: str, n: dict[str, Any]) -> str:
    asked = n["hits"] + n["misses"]
    return f"{name}: {n['hits']} of {asked} ({100 * n['hitRate']:.0f}%)" if asked else f"{name}: none yet"


def _runners_cache(gr: Any, a: argparse.Namespace) -> int:
    if a.purge:
        if not a.repo:
            raise SystemExit("--purge needs --repo owner/name")
        r = gr.purge_cache(a.connection, a.repo)
        _print(a, r, f"Removed {r['deleted']} caches of {r['repository']} ({r['freedBytes'] / 1e6:.1f} MB).")
        return 0
    c = gr.cache(a.connection, repository=a.repo)
    text = "\n".join(f"{r['repository']:<36} {r['sizeBytes'] / 1e6:>9.1f} MB  {r['entries']} entries" for r in c["repositories"])
    head = f"{'on' if c['enabled'] else 'off'}: {c['totalBytes'] / 1e6:.1f} MB; limit {c['limitBytes'] / 1e9:.0f} GB per repository, {c['orgLimitBytes'] / 1e9:.0f} GB in all; unused {c['unusedDays']} days are removed"
    use = c.get("use")
    if use:
        head += f"\nhits in the last {use['days']} days: {_hit_rate('Docker builds', use['docker'])}; {_hit_rate('Actions caches', use['actions'])}"
    _print(a, c, head + ("\n" + text if text else ""))
    return 0


def _runners_app(gr: Any, a: argparse.Namespace) -> int:
    r = gr.app()
    if not r.get("available"):
        _print(a, r, "The GitHub App isn't offered yet. Connect with a token on the dashboard's GitHub runners page.")
        return 0
    inst = ", ".join(i["account"] for i in r.get("installations", [])) or "none yet"
    _print(a, r, f"Install the GitHub App (opens GitHub in your browser): {r['installUrl']}\nConnected: {inst}")
    return 0


_RUNNER_ACTIONS = {
    "list": _runners_list,
    "ls": _runners_list,
    "jobs": _runners_jobs,
    "job": _runners_job,
    "search-logs": _runners_search_logs,
    "save-logs": _runners_save_logs,
    "rerun": _runners_rerun,
    "savings": _runners_savings,
    "setup": _runners_setup,
    "cache": _runners_cache,
    "app": _runners_app,
}


def cmd_runners(qr: Sandboxes, a: argparse.Namespace) -> int:
    """GitHub Actions runners: connections, recent jobs with their cost, savings, and the app install link."""
    handler = _RUNNER_ACTIONS.get(a.action)
    return handler(qr.github_runners, a) if handler else 0


def _support_author(m: dict) -> str:
    if m["from"] == "you":
        return "You"
    return "Quiet Robot" + (f" ({m['authorName']})" if m.get("authorName") else "")


def _support_show(qr: Sandboxes, a: argparse.Namespace) -> int:
    r = qr.support_request(a.id)
    lines = [f"#{r['number']} {r['subject']} ({r['status']})", ""]
    for m in r["messages"]:
        lines += [f"{m['createdAt']}  {_support_author(m)}", m["body"], ""]
    _print(a, r, "\n".join(lines).rstrip())
    return 0


def _support_new(qr: Sandboxes, a: argparse.Namespace) -> int:
    message = a.message if a.message != "-" else sys.stdin.read()
    r = qr.contact_support(message, subject=a.subject, topic=a.topic, sandbox_id=a.sandbox)
    _print(a, r, f"#{r['number']} {r['id']}: {r['message']}")
    return 0


def _support_reply(qr: Sandboxes, a: argparse.Namespace) -> int:
    message = a.message if a.message != "-" else sys.stdin.read()
    _print(a, qr.reply_to_support(a.id, message), "sent")
    return 0


def _support_list(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.support_requests()
    text = "\n".join(f"#{r['number']:<5} {r['status']:<8} {r['lastMessageAt'][:16].replace('T', ' ')}  {r['id']}  {r['subject']}" for r in rows)
    _print(a, rows, text or 'No support requests. Ask with: qr support new "what you need"')
    return 0


_SUPPORT_ACTIONS = {
    "new": _support_new,
    "show": _support_show,
    "reply": _support_reply,
}


def cmd_support(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Support requests: ask a person at Quiet Robot for help, and read our answers."""
    return _SUPPORT_ACTIONS.get(a.action, _support_list)(qr, a)


def add_support_parser(add: Any, common: argparse.ArgumentParser) -> None:
    sp = add("support", cmd_support, "ask Quiet Robot for help and read our answers: list, new, show, reply")
    spa = sp.add_subparsers(dest="action")
    spn = spa.add_parser("new", help="open a support request; we answer by email", parents=[common])
    spn.add_argument("message", help="what you need help with (or - for stdin)")
    spn.add_argument("--subject", help="a short title (default: the topic or the message's first line)")
    spn.add_argument("--topic", help="what it's about", choices=["Something isn't working", "Billing", "A region or higher limits", "Account access", "My account is frozen", "Feature request", "Other"])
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
    rj.add_argument("--find", metavar="WORDS", help="only jobs with these words in the name of the job, its workflow or its repository")
    rj.add_argument("--failed", action="store_true", help="only jobs that failed: a step did, or no runner could be started")
    rj.add_argument("--before", metavar="JOB", help="only jobs older than this one, to go further back")
    rjob = rua.add_parser("job", parents=[common], help="one job: status, steps, cost; --log adds GitHub's log split into steps")
    rjob.add_argument("job", help="the job's id (qr runners jobs --json)")
    rjob.add_argument("--log", action="store_true", help="also read GitHub's log of the job")
    rsl = rua.add_parser("search-logs", parents=[common], help="find words in the logs of finished jobs, across every repository")
    rsl.add_argument("words", nargs="+", help="words in one line of a log, such as ECONNREFUSED")
    rsl.add_argument("--repo", help="only one repository, owner/name")
    rsl.add_argument("--workflow", help="only one workflow, by its name")
    rsl.add_argument("--job", help="only jobs with this name")
    rsl.add_argument("--failed", action="store_true", help="only jobs that failed")
    rsl.add_argument("--from", dest="from_time", metavar="TIME", help="such as 2027-01-15T09:00:00Z (default: the last 7 days)")
    rsl.add_argument("--to", dest="to_time", metavar="TIME", help="up to this time")
    rsl.add_argument("--limit", type=int, help="1 to 100 jobs, default 20")
    rsl.add_argument("--matches", type=int, help="lines to show for each job, 1 to 20 (default 5)")
    rsl.add_argument("--before", metavar="ID", help="older jobs: the id the last answer ended with")
    rsv = rua.add_parser("save-logs", parents=[common], help="keep finished jobs' logs to search, or stop and delete them")
    rsv.add_argument("connection", help="the connection's id (qr runners list)")
    rsv.add_argument("on", choices=["on", "off"])
    rre = rua.add_parser("rerun", parents=[common], help="re-run a finished job on GitHub, like its Re-run button")
    rre.add_argument("job", help="the job's id")
    rre.add_argument("--debug", action="store_true", help="turn on GitHub's debug logging for the new run")
    rua.add_parser("savings", parents=[common], help="spend, GitHub-hosted price for the same jobs, and the median wait").add_argument("--days", type=int)
    rsu = rua.add_parser("setup", parents=[common], help="the guided setup: next step, machines with prices, credit check, the runs-on label")
    rsu.add_argument("--size", help="a size id like eco-2, performance-4 or ultra-4")
    rsu.add_argument("--agent", action="store_true", help="print the instructions to paste into a coding agent")
    rc = rua.add_parser("cache", parents=[common], help="what a connection's Actions cache holds; --purge --repo clears one repository")
    rc.add_argument("connection", help="the connection's id (qr runners list)")
    rc.add_argument("--repo", help="one repository, owner/name")
    rc.add_argument("--purge", action="store_true", help="remove every cache of --repo (cannot be undone)")
    rua.add_parser("app", parents=[common], help="the link that installs the GitHub App, and what's connected")
