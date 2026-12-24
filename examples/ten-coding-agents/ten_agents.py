"""Ten coding agents from one sandbox.

Keeps one sandbox as the original, with T3 Code, Claude Code and Codex set up, and
forks it for each agent. Every fork is a computer of its own, open in T3 Code on your
laptop and your phone. Delete the forks when the work is done; the original stays.

    pip install quietrobot-sandboxes
    qr login                                 # or export QR_API_KEY=...
    python ten_agents.py start 10            # sets up the original the first time
    python ten_agents.py list
    python ten_agents.py stop                # deletes the forks, keeps the original

With a Tailscale auth key in TS_AUTHKEY, each fork joins your tailnet. Without one, each
gets a private link. See README.md for the keys and for what a fork copies.
"""

import argparse
import concurrent.futures as cf
import json
import os
import secrets
import sys
import time

from quietrobot_sandboxes import Sandboxes, SandboxesError

HERE = os.path.dirname(os.path.abspath(__file__))
ORIGINAL = "ten-agents"
TAG = {"demo": "ten-coding-agents"}
PORT = 3773
KEYS = {"claude": "ANTHROPIC_API_KEY", "codex": "OPENAI_API_KEY"}
TIMEOUT = 600  # seconds for one call: a fork answers once every copy has its files, which takes longer the more you keep in it
ENDED = ("stopped", "error")


def note(text):
    """Progress goes to stderr, so stdout holds only the agents (and stays valid JSON with --json)."""
    print(text, file=sys.stderr, flush=True)


def last_lines(e):
    said = (e.get("stderr") or e.get("stdout") or "").strip().splitlines()[-8:]
    return "\n  ".join(said) or f"exit code {e.get('exitCode')}"


def run(sbx, cmd, **options):
    """Runs a command in a sandbox and returns what it printed; a failure ends in an exception with its last lines."""
    e = sbx.exec(cmd, **options)
    if e.get("exitCode") != 0:
        raise RuntimeError(f"{sbx.info['name']}: {last_lines(e)}")
    return e.get("stdout") or ""


def ours(qr):
    """(the original or None, the forks): only sandboxes this script made, by their metadata."""
    alive = [s for s in qr.list(metadata=TAG, limit=500) if s["status"] not in ENDED]
    original = next((s for s in alive if s.get("name") == ORIGINAL), None)
    return original, [s for s in alive if s.get("name") != ORIGINAL]


def agent_list(text):
    """An argparse type: "claude,codex" as a list."""
    agents = text.split(",")
    if not set(agents) <= set(KEYS):
        raise argparse.ArgumentTypeError(f"choose from {','.join(KEYS)}")
    return agents


def saved_keys(qr, agents):
    """The secrets these agents use, out of the ones you have saved."""
    saved = {s["name"] for s in qr.secrets()}
    wanted = {KEYS[x] for x in agents}
    for name in sorted(wanted - saved):
        note(f"No secret named {name}, so its agent starts signed out: sign in on each fork from T3 Code, or save the key first (README.md).")
    return sorted(wanted & saved)


def install(sbx, agents, repo):
    for f in ("setup.sh", "tools.sh", "agent.sh"):
        with open(os.path.join(HERE, f), encoding="utf-8") as src:
            sbx.files.write(f".ten-agents/{f}", src.read())
    run(sbx, "bash ~/.ten-agents/setup.sh " + " ".join(agents), env={"REPO": repo} if repo else None,
        timeout_ms=900_000, on_stdout=lambda text: note("  " + text.rstrip().replace("\n", "\n  ")))


def setup(qr, a):
    original, _ = ours(qr)
    if original:
        note(f"The original is already there: {original['id']}. Delete it first to start over: python ten_agents.py delete")
        sbx = qr.get(original["id"])
        run(sbx, "bash ~/.ten-agents/tools.sh", timeout_ms=900_000)  # they aren't in the home folder, so a long pause drops them
        return sbx
    keys = saved_keys(qr, a.agents)
    note("Setting up the original (once)…")
    t0 = time.time()
    sbx = qr.create(
        name=ORIGINAL,
        template="coding-agent",
        cpus=a.cpus,
        memory_mb=a.memory_mb,
        mode="persistent",
        timeout_sec=3600,
        secrets=keys or None,
        metadata=TAG,
    )
    try:
        install(sbx, a.agents, a.repo)
    except BaseException:
        sbx.destroy()  # half set up is worse than not there: the next run would fork it
        raise
    note(f"  ready in {time.time() - t0:.0f} s")
    return sbx


def open_agent(sbx, hours, key):
    """Starts T3 Code in one fork and returns how to reach it."""
    name = sbx.info["name"]
    sbx.release(confirm=True)  # a fork is kept like its original unless you say otherwise: this one ends with its hours
    if key:
        # Sent for this one command only: its value isn't kept, and agent.sh drops it before it starts anything.
        env, link = {"TS_AUTHKEY": key}, None
    else:
        shared = sbx.ports.expose(PORT, "private", expires_in=int(hours * 3600))
        env, link = {"WEB_URL": shared["url"]}, shared["shareUrl"]
    said = run(sbx, f"bash ~/.ten-agents/agent.sh {name}", env=env, timeout_ms=600_000)
    return dict(json.loads(said.strip().splitlines()[-1]), id=sbx.id, link=link)


def between(kind, low, high):
    """An argparse type: a number from low to high."""
    def number(text):
        n = kind(text)
        if not low <= n <= high:
            raise argparse.ArgumentTypeError(f"{text} isn't from {low} to {high}")
        return n
    return number


def fork(source, a, pause):
    """Forks the original, and pauses it again when it only ran to be copied. Returns (the forks, all of them started)."""
    note(f"Forking it into {a.count}…")
    t0 = time.time()
    # A few letters for this batch, so agents started later never share a name with these.
    batch = "".join(secrets.choice("bcdfghjkmnpqrstvwxz") for _ in range(3))
    try:
        made = source.fork(a.count, name=f"agent-{batch}", timeout_sec=int(a.hours * 3600))
    finally:
        if pause:
            pause_again(source)
    errors = made.get("errors") or []
    for e in errors:
        note(f"  one didn't start: {e.get('code')} {e.get('message')}")
    note(f"  {len(made['sandboxes'])} running in {time.time() - t0:.1f} s")
    return made["sandboxes"], not errors


def pause_again(source):
    try:
        source.pause()
    except SandboxesError as e:
        note(f"  the original is still running: {e}")


def open_all(forks, hours, key):
    """Opens every fork at once. Returns (the agents, all of them opened): one that fails doesn't stop the rest."""
    agents = []
    with cf.ThreadPoolExecutor(10) as pool:
        for job in [pool.submit(open_agent, s, hours, key) for s in forks]:
            try:
                agents.append(job.result())
            except (RuntimeError, SandboxesError, ValueError) as e:
                note(f"  {e}")
    return agents, len(agents) == len(forks)


def show_links(agents, key):
    if key:
        print("\nOn a device in your tailnet, add each one to T3 Code with its pairing link (good for an hour, once):")
    else:
        print("\nOpen the private link first, which signs in that browser, then the pairing link (good for an hour, once):")
    for x in agents:
        links = [x["pair"]] if key else [x["link"], x["pair"]]
        print(f"  {x['name']:<14} " + f"\n  {'':<14} ".join(links))


def start(qr, a):
    key = os.environ.get("TS_AUTHKEY", "").strip()
    original, _ = ours(qr)
    source = qr.get(original["id"]) if original else setup(qr, a)
    # One you left running yourself stays running.
    forks, all_started = fork(source, a, pause=not original or original["status"] == "paused")
    agents, all_open = open_all(forks, a.hours, key)
    if a.json:
        print(json.dumps(agents))
    else:
        show_links(agents, key)
    note(f"\nThe forks are deleted after {a.hours:g} hours, or now with: python ten_agents.py stop\nPush work you want to keep before then.")
    return int(not (all_started and all_open))


def label(s):
    return s.get("name") or ""


def show(qr, a):
    original, forks = ours(qr)
    print(f"original  {original['id']}  {original['status']}" if original else "No original yet: python ten_agents.py setup")
    for s in sorted(forks, key=label):
        print(f"fork      {s['id']}  {s['status']:<8} {label(s)}")


def leave(qr, sandbox_id):
    """Takes a fork off the tailnet now, instead of when Tailscale notices it is gone. A fork without Tailscale: nothing."""
    try:
        qr.get(sandbox_id).exec("PATH=~/.local/bin:$PATH; s=~/.ten-agents/tailscaled.sock; [ ! -S $s ] || tailscale --socket=$s logout", timeout_ms=20_000)
    except SandboxesError:
        pass  # it is deleted next, whatever this said


def named(forks, names):
    """The forks with these names; all of them when no name is given."""
    by_name = {label(s): s for s in forks}
    unknown = set(names) - set(by_name)
    if unknown:
        raise SystemExit(f"No fork named {', '.join(sorted(unknown))}. See: python ten_agents.py list")
    return [by_name[n] for n in names] or forks


def stop(qr, a):
    forks = named(ours(qr)[1], a.names)
    if not forks:
        print("No forks are running.")
        return 0
    with cf.ThreadPoolExecutor(10) as pool:
        list(pool.map(lambda s: leave(qr, s["id"]), [s for s in forks if s["status"] == "running"]))
    r = qr.destroy_many([s["id"] for s in forks])
    print(f"Deleted {len(r['destroyed'])} forks. The original is still there.")
    for f in r["failed"]:
        note(f"  {f['id']} wasn't deleted: {f['message']}")
    return 1 if r["failed"] else 0


def delete(qr, a):
    original, forks = ours(qr)
    if not a.yes and input(f"Delete the original and {len(forks)} forks, with their files? [y/N] ").strip().lower() != "y":
        return 1
    a.names = []
    code = stop(qr, a)
    if original:
        qr.get(original["id"]).destroy()
        print("Deleted the original.")
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, about in (("setup", "make the original, then stop to let you change it"), ("start", "fork the original into agents")):
        p = sub.add_parser(name, help=about)
        p.add_argument("--agents", type=agent_list, default="claude,codex", help="which to install, when the original is made (default claude,codex)")
        p.add_argument("--repo", help="a git address to clone into ~/project, when the original is made")
        p.add_argument("--cpus", type=int, default=2, help="vCPUs for the original and each fork (default 2)")
        p.add_argument("--memory-mb", type=int, default=4096, help="memory for the original and each fork (default 4096)")
        if name == "start":
            p.add_argument("count", type=between(int, 1, 10), nargs="?", default=10, help="how many, 1 to 10 (default 10)")
            p.add_argument("--hours", type=between(float, 0.25, 168), default=8, help="delete the forks after this long (default 8)")
            p.add_argument("--json", action="store_true", help="print the agents as JSON, for a script or another agent")
    sub.add_parser("list", help="the original and the forks")
    p = sub.add_parser("stop", help="delete the forks and keep the original")
    p.add_argument("names", nargs="*", help="only these (default: all)")
    p = sub.add_parser("delete", help="delete the original too")
    p.add_argument("--yes", action="store_true", help="don't ask")
    a = ap.parse_args(argv)
    try:
        return {"setup": setup, "start": start, "list": show, "stop": stop, "delete": delete}[a.cmd](Sandboxes(timeout=TIMEOUT), a)
    except (RuntimeError, SandboxesError) as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    code = main()
    sys.exit(code if isinstance(code, int) else 0)
