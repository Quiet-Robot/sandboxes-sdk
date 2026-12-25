"""Agent Browser CLI commands: logins, proxies, page actions, purchases, CAPTCHAs, identity, and budgets."""

from __future__ import annotations

import argparse
import base64
import sys
from typing import Any, Dict

from ._cli_common import _print
from .client import Sandboxes


def _vault_fields_label(r: dict) -> str:
    v = r.get("vault") or {}
    pairs = (("username", v.get("username")), ("password", v.get("hasPassword")), ("two-step key", v.get("hasTwoStep")))
    return ", ".join(name for name, present in pairs if present) or "empty"


def _sync_login_from_1password(qr: Sandboxes, a: argparse.Namespace, from_1p: str, op_vault: Any) -> int:
    from . import _onepassword

    # Validate CLI args before any network call, then verify the saved
    # login exists before invoking `op` (so typos don't trigger Touch ID).
    clean_item = _onepassword.validate_op_arg(from_1p, "1Password item")
    clean_vault = _onepassword.validate_op_arg(op_vault, "1Password vault") if op_vault is not None else None
    qr.get_browser_login(a.name)
    try:
        creds = _onepassword.read_op_login(clean_item, clean_vault, allow_ambiguous_username=a.username is not None)
    except RuntimeError as err:
        print(f"qr: {err}", file=sys.stderr)
        return 1
    username = a.username if a.username is not None else (creds["username"] or "")
    r = qr.set_browser_login_credentials(
        a.name,
        username=username,
        password=creds["password"] or "",
        totp_secret=creds["totp_secret"] or "",
    )
    _print(a, r, f"{a.name} vault (synced snapshot from 1Password): {_vault_fields_label(r)}. Agents use it with: qr fill SANDBOX {a.name}")
    return 0


def _prompt_login_vault(qr: Sandboxes, a: argparse.Namespace) -> int:
    import getpass

    # Asked for, never taken as arguments, so they stay out of shell history.
    pw = getpass.getpass("Password (Enter keeps the saved one): ")
    key = getpass.getpass("Two-step setup key (Enter keeps the saved one): ")
    r = qr.set_browser_login_credentials(a.name, username=a.username, password=pw or None, totp_secret=key or None)
    _print(a, r, f"{a.name} vault: {_vault_fields_label(r)}. Agents use it with: qr fill SANDBOX {a.name}")
    return 0


def _validate_login_vault_args(a: argparse.Namespace) -> tuple:
    from_1p = getattr(a, "from_1password", None)
    op_vault = getattr(a, "vault", None)
    if op_vault is not None and from_1p is None:
        raise ValueError("--vault can only be used with --from-1password")
    if a.clear and from_1p is not None:
        raise ValueError("--clear cannot be combined with --from-1password")
    return from_1p, op_vault


def _logins_vault(qr: Sandboxes, a: argparse.Namespace) -> int:
    from_1p, op_vault = _validate_login_vault_args(a)
    if a.clear:
        _print(a, qr.clear_browser_login_credentials(a.name), f"removed the password and two-step key from {a.name}")
        return 0
    if from_1p is not None:
        return _sync_login_from_1password(qr, a, from_1p, op_vault)
    return _prompt_login_vault(qr, a)


def _login_vault_tag(row: dict) -> str:
    v = row.get("vault") or {}
    return "password" if v.get("hasPassword") or v.get("hasTwoStep") else ""


def _logins_list(qr: Sandboxes, a: argparse.Namespace) -> int:
    rows = qr.browser_logins()
    text = "\n".join(
        f"{row['name']:<20} {'signed in' if row.get('signedIn') else 'not signed in yet':<18} {_login_vault_tag(row):<9} {', '.join(row.get('sites') or [])}"
        for row in rows
    )
    _print(a, rows, text or "No saved logins. Add one on the dashboard's Saved logins page, or: qr logins add NAME SITE")
    return 0


def cmd_logins(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Saved logins for the Quiet Robot Agent Browser. People sign in on the dashboard's Saved logins page."""
    if a.action == "add":
        r = qr.create_browser_login(a.name, a.sites)
        _print(a, r, f"added {r['name']}: sign in on the dashboard's Saved logins page, then qr create --template browser-agent --login {r['name']}")
        return 0
    if a.action == "rm":
        _print(a, qr.delete_browser_login(a.name), f"deleted {a.name}")
        return 0
    if a.action == "vault":
        return _logins_vault(qr, a)
    return _logins_list(qr, a)


def cmd_proxies(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Browser proxies: ways out for the Quiet Robot Agent Browser's traffic."""
    if a.action == "add":
        import getpass

        # Asked for, so the password stays out of shell history.
        url = a.url or getpass.getpass("Proxy address (http://user:pass@host:port): ")
        r = qr.put_browser_proxy(a.name, url, a.country)
        _print(a, r, f"saved {r['name']} ({r['host']}): qr create --template browser-agent --proxy {r['name']}")
    elif a.action == "rm":
        _print(a, qr.delete_browser_proxy(a.name), f"deleted {a.name}")
    else:
        rows = qr.browser_proxies()
        text = "\n".join(f"{p['name']:<20} {p['host']:<32} {p.get('country') or ''}" for p in rows)
        _print(a, rows, text or "No browser proxies. Add one: qr proxies add NAME --country de")
    return 0


def cmd_fill(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Types a saved login's password and two-step code into a sandbox's browser."""
    r = qr.get(a.id).fill_login(a.login, submit=not a.no_submit)
    _print(a, r, f"typed {', '.join(r.get('filled') or []) or 'nothing'} on {r.get('host')}" + (" and pressed Enter" if r.get("submitted") else ""))
    return 0


def cmd_fill_card(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Types a Privacy card into the checkout page in a sandbox's browser; the number is never shown."""
    r = qr.get(a.id).fill_card(a.secret, a.card, sites=a.site or None, submit=a.submit)
    _print(a, r, f"typed {', '.join(r.get('filled') or []) or 'nothing'} (card ending {r.get('last4')}) on {r.get('host')}")
    return 0


def cmd_browser_look(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Prints a sandbox browser's open page as text (numbered lines to act on)."""
    r = qr.get(a.id).browser_look(max_chars=a.max_chars, all=a.all, screenshot=bool(a.screenshot))
    shot = r.get("screenshot")
    if a.screenshot and shot:
        with open(a.screenshot, "wb") as f:
            f.write(base64.b64decode(shot["data"]))
        # The picture is in the file: --json says where.
        r = {**r, "screenshot": {**{k: v for k, v in shot.items() if k != "data"}, "path": a.screenshot}}
    _print(a, r, r.get("snapshot", ""))
    if a.screenshot and not shot:
        print(f"no screenshot: {r.get('screenshotError') or 'the sandbox sent none'}", file=sys.stderr)
        return 1
    return 0


def _parse_single_action_arg(key: str, rest: list, convert: Any = None) -> Dict[str, Any]:
    if len(rest) != 1:
        raise ValueError
    return {key: convert(rest[0]) if convert else rest[0]}


def _parse_indexed_text_arg(key: str, rest: list) -> Dict[str, Any]:
    if len(rest) < 2:
        raise ValueError
    return {"id": _element_id(rest[0]), key: " ".join(rest[1:])}


def _parse_no_args(rest: list) -> Dict[str, Any]:
    if rest:
        raise ValueError
    return {}


def _element_id(v: str) -> int:
    return int(v.strip("[]"))


def _parse_drag_action(rest: list) -> Dict[str, Any]:
    if len(rest) != 2:
        raise ValueError
    return {"id": _element_id(rest[0]), "to": _element_id(rest[1])}


def _parse_dialog_action(rest: list) -> Dict[str, Any]:
    if rest == ["dismiss"]:
        return {"accept": False}
    if rest[:1] != ["accept"]:
        raise ValueError
    return {"accept": True, **({"text": " ".join(rest[1:])} if len(rest) > 1 else {})}


_BROWSER_ACTION_PARSERS = {
    "go": lambda rest: _parse_single_action_arg("url", rest),
    "back": _parse_no_args,
    "click": lambda rest: _parse_single_action_arg("id", rest, _element_id),
    "type": lambda rest: _parse_indexed_text_arg("text", rest),
    "press": lambda rest: _parse_single_action_arg("key", rest),
    "select": lambda rest: _parse_indexed_text_arg("option", rest),
    "scroll": lambda rest: _parse_single_action_arg("direction", rest),
    "wait": lambda rest: _parse_single_action_arg("ms", rest, int),
    "upload": lambda rest: _parse_indexed_text_arg("path", rest),
    "save": _parse_no_args,
    "hover": lambda rest: _parse_single_action_arg("id", rest, _element_id),
    "double_click": lambda rest: _parse_single_action_arg("id", rest, _element_id),
    "right_click": lambda rest: _parse_single_action_arg("id", rest, _element_id),
    "drag": _parse_drag_action,
    "dialog": _parse_dialog_action,
}


def cmd_browser_act(qr: Sandboxes, a: argparse.Namespace) -> int:
    """One action on a sandbox browser's open page; prints the result and the new page."""
    act, rest = a.action[0].replace("-", "_"), a.action[1:]
    parse_fn = _BROWSER_ACTION_PARSERS.get(act)
    try:
        if parse_fn is None:
            raise ValueError
        args = parse_fn(rest)
    except ValueError:
        print("usage: qr browser-act SANDBOX go URL | back | click ID | type ID TEXT | press KEY (Enter, Control+a) | select ID OPTION | scroll up|down | wait MS | upload ID PATH | save | hover ID | double-click ID | right-click ID | drag ID ID | dialog accept [TEXT] | dialog dismiss", file=sys.stderr)
        return 2
    r = qr.get(a.id).browser_act(act, **args)
    _print(a, r, f"{r.get('result')}\n\n{r.get('snapshot', '')}")
    return 1 if r.get("refused") else 0


def cmd_ask_help(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Asks a person to solve a CAPTCHA or sign-in step in a sandbox's browser, and waits."""
    r = qr.get(a.id).ask_for_help(a.reason, message=a.message, url=a.url, wait_sec=0 if a.no_wait else a.wait)
    st = r.get("status")
    text = {
        "open": f"asked ({r['id']}): waiting for a person. Check with: qr ask-help {a.id} --no-wait",
        "done": f"done by {r.get('finishedBy')}" + (f": {r['note']}" if r.get("note") else ""),
    }.get(st, f"{st}: nobody helped")
    _print(a, r, text)
    return 0 if st in ("open", "done") else 1


def _cents(text: str) -> int:
    """19.99 or $19.99 -> 1999."""
    t = text.strip().lstrip("$").replace(",", "")
    try:
        return int(round(float(t) * 100))
    except ValueError:
        raise SystemExit(f"{text!r} isn't an amount. Use dollars, such as 19.99")


def cmd_buy(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Says what the browser agent is about to buy and waits for the budget or a person to answer."""
    items = []
    for it in a.item:
        name, sep, price = it.rpartition(":")
        if sep and price.strip().lstrip("$").replace(",", "").replace(".", "", 1).isdigit():
            items.append({"name": name, "quantity": 1, "priceCents": _cents(price)})
        else:
            items.append({"name": it, "quantity": 1})
    shot = None
    if a.screenshot:
        import base64

        with open(a.screenshot, "rb") as f:
            shot = base64.b64encode(f.read()).decode()
    r = qr.get(a.id).request_purchase(a.url, items, _cents(a.total), currency=a.currency, merchant=a.merchant, note=a.note, screenshot=shot, wait_sec=0 if a.no_wait else a.wait)
    st = r.get("status")
    text = {
        "approved": f"approved ({r['id']}): {r['reason']} Check out, then: qr receipt {a.id} {r['id']} --total AMOUNT",
        "pending": f"asked ({r['id']}): waiting for a person to approve it on the Approvals page. Check with: qr buy {a.id} --no-wait ...",
    }.get(st, f"{st}: don't buy. {r.get('reason') or ''}")
    _print(a, r, text)
    return 0 if st in ("approved", "pending") else 1


def cmd_receipt(qr: Sandboxes, a: argparse.Namespace) -> int:
    """After checkout: the order number, the total charged and the card's last four digits."""
    r = qr.get(a.id).purchase_receipt(a.purchase, _cents(a.total), currency=a.currency, order_id=a.order_id, last4=a.last4, confirmation_url=a.confirmation_url, note=a.note)
    _print(a, r, "recorded" + (f". WARNING: {r['mismatch']}" if r.get("mismatch") else ""))
    return 1 if r.get("mismatch") else 0


def _has_budget_updates(a: argparse.Namespace) -> bool:
    return any((a.limit is not None, a.auto_under is not None, bool(a.merchant), a.other is not None))


def _format_budget_line(b: dict) -> str:
    lim = "no limit" if b.get("limitCents") is None else f"limit ${b['limitCents'] / 100:.2f}"
    auto = "every purchase asks" if b.get("autoUnderCents") is None else f"no approval under ${b['autoUnderCents'] / 100:.2f}"
    sites = ", ".join(b.get("merchants") or []) or "any site"
    return f"{lim}; {auto}; sites: {sites} (others: {b.get('otherMerchants')}); spent ${b.get('spentCents', 0) / 100:.2f}"


def cmd_budget(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Shows or sets what a sandbox's browser may buy."""
    sbx = qr.get(a.id)
    if _has_budget_updates(a):
        b = sbx.set_browser_budget(
            limit_cents=_cents(a.limit) if a.limit is not None else None,
            auto_under_cents=_cents(a.auto_under) if a.auto_under is not None else None,
            merchants=a.merchant,
            other_merchants=a.other or "ask",
        )
    else:
        b = sbx.browser_budget()
    _print(a, b, _format_budget_line(b))
    return 0


def _has_captcha_args(a: argparse.Namespace) -> bool:
    return all((a.kind, a.site_key, a.url))


def cmd_captcha(qr: Sandboxes, a: argparse.Namespace) -> int:
    """With a sandbox: asks your own CAPTCHA-solving account to solve one and prints the token. Without: shows the setting."""
    if not a.id:
        r = qr.captcha_solver()
        text = ("on" if r["enabled"] else "off") + (f", {r['provider']} {r['keyHint']}, {r['maxPerSession']} per sandbox" if r["configured"] else ", no account set. An owner or admin sets one under CAPTCHA solving on the dashboard")
        _print(a, r, text)
        return 0
    if not _has_captcha_args(a):
        raise SystemExit("qr captcha SANDBOX needs --kind, --site-key and --url")
    r = qr.get(a.id).solve_captcha(a.kind, a.site_key, a.url, wait_sec=a.wait)
    ok = r.get("status") == "solved"
    _print(a, r, r.get("token") if ok else f"{r.get('status')}: {r.get('reason') or 'not solved'}. Ask a person instead: qr ask-help {a.id}")
    return 0 if ok else 1


def cmd_identity(qr: Sandboxes, a: argparse.Namespace) -> int:
    """Shows what the browser presents against where its traffic leaves, and what disagrees."""
    r = qr.get(a.id).browser_identity()
    if not r.get("configured"):
        _print(a, r, r["notes"][0])
        return 0
    p, l = r["presents"], r["leaves"]
    exit_ = {"region": f"the {l['region']} region", "residential": f"residential {l['country']}", "your_proxy": "your proxy"}[l["via"]]
    lines = [
        f"presents: {p['mode']} Chrome, {p['timezone']}, {p['locale']}, {p['screen']}" + (", signed" if p["signed"] else ""),
        f"leaves from: {exit_}" + (f" (expects {r['expected']['timezone']}, {r['expected']['locale']})" if r.get("expected") else ""),
        "consistent" if r["consistent"] else "NOT consistent",
    ] + [f"- {n}" for n in r["notes"]]
    _print(a, r, "\n".join(lines))
    return 0 if r["consistent"] else 1


def add_login_and_proxy_parsers(add: Any, common: argparse.ArgumentParser) -> None:
    lg = add("logins", cmd_logins, "saved logins for the Quiet Robot Agent Browser: list, add, rm, vault")
    lga = lg.add_subparsers(dest="action")
    lgadd = lga.add_parser("add", help="add an empty saved login, then sign in on the dashboard", parents=[common])
    lgadd.add_argument("name")
    lgadd.add_argument("sites", nargs="+", metavar="SITE", help="websites it is for, like app.acme.com")
    lgrm = lga.add_parser("rm", help="delete a saved login", parents=[common])
    lgrm.add_argument("name")
    lgv = lga.add_parser("vault", help="set the password and two-step key agents can have typed in (asked for, never shown)", parents=[common])
    lgv.add_argument("name")
    lgv.add_argument("--username", help="the username or email to type")
    lgv.add_argument("--from-1password", metavar="ITEM", help="read username, password and two-step key from a 1Password item (uses op)")
    lgv.add_argument("--vault", metavar="VAULT", help="with --from-1password: the 1Password vault name or id")
    lgv.add_argument("--clear", action="store_true", help="remove the password and two-step key")

    px = add("proxies", cmd_proxies, "browser proxies for the Quiet Robot Agent Browser: list, add, rm")
    pxa = px.add_subparsers(dest="action")
    pxadd = pxa.add_parser("add", help="add or replace a proxy (asks for its address)", parents=[common])
    pxadd.add_argument("name")
    pxadd.add_argument("--url", help="http://user:pass@host:port (left out: asked for, so it stays out of shell history)")
    pxadd.add_argument("--country", help="where its traffic leaves, like de: sets the browser's time zone and language")
    pxrm = pxa.add_parser("rm", help="delete a proxy", parents=[common])
    pxrm.add_argument("name")


def add_browser_action_parsers(add: Any) -> None:
    fl = add("fill", cmd_fill, "type a saved login's password and two-step code into a sandbox's browser")
    fl.add_argument("id", help="the sandbox")
    fl.add_argument("login", help="the saved login")
    fl.add_argument("--no-submit", action="store_true", help="don't press Enter after the last field")

    bl = add("browser-look", cmd_browser_look, "print a sandbox browser's open page as text (numbered lines to act on; password and card fields show dots)")
    bl.add_argument("id", help="the sandbox")
    bl.add_argument("--max-chars", type=int, help="size of the snapshot (default 3000)")
    bl.add_argument("--all", action="store_true", help="mark nothing as new")
    bl.add_argument("--screenshot", metavar="FILE", help="also save a picture (JPEG) of what is on the screen to FILE, with password and card fields blacked out")

    ba = add("browser-act", cmd_browser_act, "do one thing on a sandbox browser's page: go, back, click, type, press, select, scroll, wait, dialog, hover, double-click, right-click, drag, upload, save")
    ba.add_argument("id", help="the sandbox")
    ba.add_argument("action", nargs="+", help="go URL | back | click ID | type ID TEXT | press KEY (Enter, Control+a) | select ID OPTION | scroll up|down | wait MS | upload ID PATH | save | hover ID | double-click ID | right-click ID | drag ID ID | dialog accept [TEXT] | dialog dismiss")

    fc = add("fill-card", cmd_fill_card, "type a Privacy card into the checkout page in a sandbox's browser (the number is never shown)")
    fc.add_argument("id", help="the sandbox whose browser has the checkout page open")
    fc.add_argument("secret", help="the saved Privacy key")
    fc.add_argument("card", help="the card's token")
    fc.add_argument("--site", action="append", help="only type into a page on this host (repeatable)")
    fc.add_argument("--submit", action="store_true", help="press Enter after the last field")

    ah = add("ask-help", cmd_ask_help, "ask a person to solve a CAPTCHA or sign-in step in a sandbox's browser, and wait")
    ah.add_argument("id", help="the sandbox")
    ah.add_argument("--reason", choices=["captcha", "sign_in", "code", "other"], default="captcha")
    ah.add_argument("--message", help="a short note for the person")
    ah.add_argument("--url", help="the page it's stuck on")
    ah.add_argument("--wait", type=float, default=1800, help="seconds to wait for the person (default 1800)")
    ah.add_argument("--no-wait", action="store_true", help="ask and return at once")

    by = add("buy", cmd_buy, "say what the browser agent is about to buy and wait for the budget or a person to approve it")
    by.add_argument("id", help="the sandbox")
    by.add_argument("--url", required=True, help="the checkout page")
    by.add_argument("--total", required=True, help="the total in dollars, such as 19.99")
    by.add_argument("--item", action="append", default=[], required=True, metavar="NAME[:PRICE]", help='something in the cart; repeat for more, such as --item "USB cable:8.99"')
    by.add_argument("--currency", default="USD")
    by.add_argument("--merchant", help="the shop's name")
    by.add_argument("--note", help="why it is buying this")
    by.add_argument("--screenshot", metavar="FILE", help="a PNG, JPEG or WebP of the checkout page")
    by.add_argument("--wait", type=float, default=1800, help="seconds to wait for a person (default 1800)")
    by.add_argument("--no-wait", action="store_true", help="ask and return at once")

    rc = add("receipt", cmd_receipt, "record what was bought after checkout")
    rc.add_argument("id", help="the sandbox")
    rc.add_argument("purchase", help="the purchase id qr buy printed")
    rc.add_argument("--total", required=True, help="what was charged, in dollars")
    rc.add_argument("--currency", default="USD")
    rc.add_argument("--order-id")
    rc.add_argument("--last4", help="the last four digits of the card, nothing more")
    rc.add_argument("--confirmation-url")
    rc.add_argument("--note")

    cp = add("captcha", cmd_captcha, "solve a CAPTCHA with your own solving account, or show whether it is on")
    cp.add_argument("id", nargs="?", help="the sandbox (leave out to show the setting)")
    cp.add_argument("--kind", choices=["recaptcha_v2", "hcaptcha", "turnstile"])
    cp.add_argument("--site-key", help="the page's public site key")
    cp.add_argument("--url", help="the page that shows the CAPTCHA")
    cp.add_argument("--wait", type=float, default=180, help="seconds to wait for the answer")

    idn = add("identity", cmd_identity, "show what the browser presents against where its traffic leaves")
    idn.add_argument("id", help="the sandbox")

    bd = add("budget", cmd_budget, "show or set what a sandbox's browser may buy")
    bd.add_argument("id", help="the sandbox")
    bd.add_argument("--limit", help="the most it may spend in all, in dollars")
    bd.add_argument("--auto-under", help="purchases at or under this need no approval, in dollars")
    bd.add_argument("--merchant", action="append", help="a site it may buy from (repeat for more)")
    bd.add_argument("--other", choices=["ask", "block"], help="what any other site gets (default ask)")
