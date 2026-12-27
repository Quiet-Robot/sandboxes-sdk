"""Shared formatting, option parsing, and parser helpers for the `qr` CLI."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from typing import Any, Callable, List, Optional

from .client import Sandbox, Sandboxes


def _print(args: argparse.Namespace, data: Any, text: Optional[str] = None) -> None:
    if args.json or text is None:
        print(json.dumps(data, indent=2))
    else:
        print(text)


def _row(s: dict) -> str:
    return f"{s['id']:<28} {s['status']:<9} {s['cpus']}x{s['memoryMb'] // 1024}GB  {s.get('region') or '-':<5} {s.get('name') or ''}"


def _usd(v: Any) -> str:
    return "-" if v is None else f"${v:.4f}"


def _kv(pairs: Optional[List[str]], flag: str) -> Optional[dict]:
    if not pairs:
        return None
    out = {}
    for p in pairs:
        if "=" not in p:
            raise SystemExit(f"{flag} expects KEY=VALUE, got {p!r}")
        k, v = p.split("=", 1)
        out[k] = v
    return out


def _limit(text: str, flag: str) -> dict:
    """requests=200 -> {"requests": 200}"""
    out: dict = {}
    for part in text.split(","):
        k, _, v = part.strip().partition("=")
        try:
            if k == "requests":
                out["requests"] = int(v)
            elif k == "usd":
                raise SystemExit(f"{flag}: dollar limits were removed, because what a call costs isn't known for most services. Use requests=N")
            else:
                raise ValueError
        except ValueError:
            raise SystemExit(f"{flag} expects requests=N, got {text!r}")
    return out


def _secret_budgets(pairs: Optional[List[str]]) -> Optional[dict]:
    if not pairs:
        return None
    out = {}
    for p in pairs:
        name, sep, rest = p.partition(":")
        if not sep:
            raise SystemExit(f"--secret-budget expects NAME:requests=N, got {p!r}")
        out[name] = _limit(rest, "--secret-budget")
    return out


def _rules(lines: List[str]) -> List[dict]:
    """'POST,GET /v1/chat/completions /v1/models/*' -> {"methods": [...], "paths": [...]}"""
    out = []
    for line in lines:
        words = line.split()
        if len(words) < 2:
            raise SystemExit(f"--rule expects methods then paths, like 'POST /v1/chat/completions', got {line!r}")
        out.append({"methods": words[0].split(","), "paths": words[1:]})
    return out


def _describe_limit(lim: Optional[dict]) -> str:
    if not lim:
        return ""
    parts = []
    if lim.get("requests") is not None:
        parts.append(f"{lim['requests']} calls")
    if lim.get("usd") is not None:
        parts.append(f"${lim['usd']:g}")
    return " / ".join(parts)


def _pending(e: dict) -> None:
    reason = (e.get("approval") or {}).get("reason") or "a policy rule"
    print(f"Waiting for approval ({reason}). Approve it in the dashboard.", file=sys.stderr)


def _command(parts: List[str]) -> str:
    """One argument is a shell string as typed; several are joined with quoting kept."""
    return parts[0] if len(parts) == 1 else shlex.join(parts)


def _write(stream: Any) -> Callable[[str], None]:
    def w(d: str) -> None:
        stream.write(d)
        stream.flush()

    return w


def _browser(a: argparse.Namespace) -> Optional[dict]:
    """--chrome or --light and --timezone/--locale/--screen/--proxy/--signed, as the create option browser.
    Left out, browser-agent starts as Chrome and browser light (the server decides)."""
    b = {k: v for k, v in (("timezone", a.browser_timezone), ("locale", a.browser_locale), ("screen", a.browser_screen), ("proxy", a.browser_proxy), ("signed", a.browser_signed or None), ("residential", a.browser_residential)) if v}
    if getattr(a, "browser_no_raw_cdp", False):
        b["rawCdp"] = False
    if getattr(a, "light", False):
        return {"mode": "light", **b}
    if a.chrome or b:
        return {"mode": "chrome", **b}
    return None


def _build_egress_option(a: argparse.Namespace) -> Optional[dict]:
    # Only what was asked for: everything left out comes from the organization's
    # default network (the dashboard's Policies page). --allow alone means allowlist.
    egress: dict = {}
    if a.egress or a.allow:
        egress["mode"] = a.egress or "allowlist"
    if a.allow:
        egress["allow"] = a.allow
    if a.deny:
        egress["deny"] = a.deny
    if a.lock is not None:
        egress["lock"] = a.lock
    if a.fixed_address is not None:
        egress["fixedAddress"] = a.fixed_address
    return egress or None


def _private_network(a: argparse.Namespace) -> Optional[dict]:
    if not a.private_network:
        if a.private_host or a.private_port:
            raise SystemExit("--private-host and --private-port need --private-network NAME")
        return None
    network: dict = {"name": a.private_network, "ports": a.private_port or []}
    if a.private_host:
        network["host"] = a.private_host
    return network


def _create_options(a: argparse.Namespace) -> dict:
    key = getattr(a, "idempotency_key", None)
    return dict(
        **({"idempotency_key": key} if key else {}),
        name=a.name,
        template=a.template,
        cpu_class=a.cpu_class,
        cpus=a.cpus,
        memory_mb=a.memory_mb,
        disk_gb=getattr(a, "disk_gb", None),
        timeout_sec=a.timeout,
        region=a.region,
        snapshot_id=a.snapshot,
        egress=_build_egress_option(a),
        env=_kv(a.env, "--env"),
        metadata=_kv(a.meta, "--meta"),
        secrets=a.secret,
        secret_budgets=_secret_budgets(a.secret_budget),
        channels=a.channel,
        wallets=getattr(a, "wallet", None),
        private_network=_private_network(a),
        ephemeral=a.ephemeral or None,
        mode=getattr(a, "mode", None),
        auto_pause_sec=a.auto_pause,
        keep_machine_sec=getattr(a, "keep_machine", None),
        browser_login=a.login,
        browser=_browser(a),
    )


def _create(qr: Sandboxes, a: argparse.Namespace) -> Sandbox:
    return qr.create(**_create_options(a))


def make_adder(sub: Any, common: argparse.ArgumentParser) -> Callable[..., argparse.ArgumentParser]:
    def add(name: str, fn: Any, help: str, aliases: Any = ()) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help, aliases=list(aliases), parents=[common])
        sp.set_defaults(fn=fn)
        return sp

    return add


def keep_machine_time(text: str) -> Optional[int]:
    """'12h', '30d' or plain seconds as seconds; 'forever' is 0 (until it is deleted), 'default' None."""
    t = text.strip().lower()
    if t == "forever":
        return 0
    if t == "default":
        return None
    n, unit = (t[:-1], t[-1]) if t[-1:] in ("h", "d") else (t, "")
    if not (n.isascii() and n.isdigit()) or int(n) == 0:
        raise argparse.ArgumentTypeError(f"{text!r} isn't a time: use 12h, 30d, a number of seconds, forever or default")
    return int(n) * {"h": 3600, "d": 86400, "": 1}[unit]


def create_args(c: argparse.ArgumentParser) -> None:
    c.add_argument("--name")
    c.add_argument("--template")
    c.add_argument("--cpu-class", choices=["eco", "standard", "performance"])
    c.add_argument("--cpus", type=int, choices=[1, 2, 4, 8, 16])
    c.add_argument("--memory-mb", type=int, help="memory in MB, a multiple of 256 from 1024 (default 2048)")
    c.add_argument("--disk-gb", type=int, choices=[8, 16, 32], help="root disk in GB (default 8); a bigger disk starts slower")
    c.add_argument("--timeout", type=int, help="session length in seconds; 0 for no time limit (plans with a card)")
    c.add_argument("--region", help="na-east (the default: Quebec or Virginia), us-virginia, eu-frankfurt or us-sanjose (available on request); one place named is always where it runs")
    c.add_argument("--snapshot", help="start from this snapshot id; for a disk snapshot (dsk_...) leave out --template and --region")
    c.add_argument("--egress", choices=["deny", "allowlist", "open"])
    c.add_argument("--allow", action="append", metavar="RULE", help="allowed domain, IP or CIDR range, optional :port (repeatable)")
    c.add_argument("--deny", action="append", metavar="RULE", help="blocked domain, IP or CIDR range (repeatable)")
    c.add_argument("--lock", action="store_true", default=None, help="the network rules can never be widened later")
    c.add_argument("--no-lock", dest="lock", action="store_false", help="not locked, even if your default network is")
    c.add_argument("--fixed-address", action="store_true", default=None, help="leave from your organization's fixed outbound address (qr policy shows it)")
    c.add_argument("--no-fixed-address", dest="fixed_address", action="store_false", help="don't, even if your default network does")
    c.add_argument("--env", action="append", metavar="KEY=VALUE")
    c.add_argument("--meta", action="append", metavar="KEY=VALUE")
    c.add_argument("--secret", action="append", metavar="NAME", help="a stored secret the sandbox may use (repeatable)")
    c.add_argument("--wallet", action="append", metavar="NAME", help="a wallet the sandbox may ask to sign transactions, at $QR_WALLET_URL; its key never enters the sandbox (repeatable)")
    c.add_argument(
        "--channel",
        action="append",
        metavar="NAME",
        help='a channel programs in the sandbox may use at $QR_CHANNELS_URL with no key, or "*" for all (repeatable)',
    )
    c.add_argument("--private-network", metavar="NAME", help="join this private network: your other sandboxes in it and this one can connect to each other")
    c.add_argument("--private-host", metavar="NAME", help="what the others there call it: db is reached at db.internal")
    c.add_argument("--private-port", action="append", type=int, metavar="PORT", help="a port the others may reach (repeatable); none unless given")
    c.add_argument(
        "--secret-budget",
        action="append",
        metavar="NAME:requests=N",
        help="a tighter limit on a secret for this sandbox's run; can only lower the secret's own budget (repeatable)",
    )
    c.add_argument(
        "--ephemeral",
        action="store_true",
        help="delete it when it stops (sandboxes are saved by default: files kept, kept until you delete it on a paid plan, deleted after 7 days unused on Free)",
    )
    c.add_argument(
        "--mode",
        choices=["ephemeral", "persistent"],
        help="ephemeral: deleted when it stops, nothing stored. persistent: files kept through pauses and host loss (the same as the defaults above, in words). Switch later with qr persist / qr release",
    )
    # Saved is the default now; the old flag still works and changes nothing.
    c.add_argument("--durable", action="store_true", help=argparse.SUPPRESS)
    c.add_argument("--auto-pause", type=int, metavar="SECONDS", help="pause after this many idle seconds")
    c.add_argument(
        "--keep-machine",
        type=keep_machine_time,
        metavar="TIME",
        help="how long a pause keeps the whole machine (memory, running programs, everything on its disk) before only the files: 12h, 30d, or forever for until you delete it. Default: a day on a paid plan, an hour on Free. Change it later with qr keep-machine",
    )
    c.add_argument(
        "--chrome",
        action="store_true",
        help="run the Quiet Robot Agent Browser as a normal Chrome, with the time zone, language and screen of the region it runs in (the default for browser-agent)",
    )
    c.add_argument("--light", action="store_true", help="run the Quiet Robot Agent Browser as the small headless build: fastest to start (the default for browser)")
    c.add_argument("--timezone", dest="browser_timezone", metavar="TZ", help="with --chrome: a time zone, like Europe/Berlin")
    c.add_argument("--locale", dest="browser_locale", metavar="LANG", help="with --chrome: a language, like de-DE")
    c.add_argument("--screen", dest="browser_screen", metavar="WxH", help="with --chrome: a screen size, like 1920x1080")
    c.add_argument("--proxy", dest="browser_proxy", metavar="NAME", help="send the browser's traffic through one of your browser proxies (see qr proxies)")
    c.add_argument("--residential", dest="browser_residential", metavar="COUNTRY", help=argparse.SUPPRESS)
    c.add_argument("--no-raw-cdp", dest="browser_no_raw_cdp", action="store_true", help="close the browser's DevTools port, so it is driven only with qr browser-look and browser-act. Raw DevTools access (Playwright, Puppeteer, browser-use) can reveal passwords, secrets and card details on the page")
    c.add_argument("--signed", dest="browser_signed", action="store_true", help="sign the browser's https requests with Quiet Robot's agent identity, so sites that check can tell it's a known agent")
    c.add_argument(
        "--login",
        metavar="NAME",
        help="a saved login: the Quiet Robot Agent Browser starts signed in (template browser-agent or browser; see qr logins)",
    )
