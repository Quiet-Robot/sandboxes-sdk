"""AI Trading Floor: ten traders, ten browsers, one leaderboard.

Starts one Quiet Robot Agent Browser sandbox per trader. Each trades a $10,000
play-money crypto wallet against live prices in its own style, and draws its
desk in its browser, so you can watch every one of them live. This script keeps
a leaderboard in your terminal and in leaderboard.html, then cleans up.

    pip install quietrobot-sandboxes
    qr login                                 # or export QR_API_KEY=...
    python trading_floor.py                  # ten traders, 30 minutes
    python trading_floor.py --minutes 10 --traders 6
    python trading_floor.py --claude         # two of the ten are Claude (needs the
                                             # ANTHROPIC_API_KEY secret, see README)

Play money only. No exchange account, no exchange key and nothing here is
trading advice.
"""

import argparse
import concurrent.futures as cf
import html
import os
import sys
import time
import webbrowser

from quietrobot_sandboxes import Sandboxes

HERE = os.path.dirname(os.path.abspath(__file__))
ROSTER = [
    ("Momo", "momentum"),
    ("Dart Monkey", "monkey"),
    ("Diamond Hands", "hodl"),
    ("The Contrarian", "contrarian"),
    ("Rubber Band", "mean-revert"),
    ("Breakout Bot", "breakout"),
    ("Trend Rider", "trend"),
    ("Slow and Steady", "dca"),
    ("Scalper", "scalper"),
    ("Full Send", "degen"),
]
CLAUDE = [("Claude (charts)", "claude-charts"), ("Claude (news)", "claude-news")]
MARKET = ["api.exchange.coinbase.com", "www.coindesk.com"]
TAG = {"demo": "ai-trading-floor"}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--traders", type=int, default=10, help="how many, 2 to 12 (12 with --claude)")
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--tick", type=float, default=20, help="seconds between decisions")
    ap.add_argument("--claude", action="store_true", help="make two of the traders Claude")
    ap.add_argument("--no-open", action="store_true", help="don't open the leaderboard in your browser")
    ap.add_argument("--screenshots", metavar="DIR", help="save each trader's final desk as a PNG in DIR")
    ap.add_argument("--detach", action="store_true", help="start the traders and exit; they keep trading on their own")
    ap.add_argument("--report", action="store_true", help="the leaderboard of detached traders (with --cleanup, then delete them)")
    ap.add_argument("--cleanup", action="store_true", help="delete every trader this script started")
    a = ap.parse_args()

    if a.report or a.cleanup:
        return report(a)
    roster = (CLAUDE + ROSTER)[: a.traders] if a.claude else ROSTER[: a.traders]
    qr = Sandboxes()
    trader_py = open(os.path.join(HERE, "trader.py")).read()

    print(f"Starting {len(roster)} browsers…")
    t0 = time.time()
    made = qr.create_many(
        len(roster),
        name="trader",
        template="browser-agent",
        browser={"mode": "light"},  # the desk is drawn locally, so the fastest browser will do
        egress={"mode": "allowlist", "allow": MARKET + (["api.anthropic.com"] if a.claude else [])},
        secrets=["ANTHROPIC_API_KEY"] if a.claude else None,
        metadata=TAG,
        timeout_sec=int(a.minutes * 60) + 900,
        ephemeral=True,
    )
    for f in made["failed"]:
        print(f"  one didn't start: {f.get('code')} {f.get('message')}")
    sandboxes = made["sandboxes"]
    print(f"  {len(sandboxes)} running in {time.time() - t0:.1f} s")

    def launch(pair):
        sbx, (name, style) = pair
        sbx.files.write("trader.py", trader_py)
        sbx.exec("qr-live start >/dev/null 2>&1 || true")
        sbx.spawn(
            "python3 trader.py > trader.log 2>&1",
            env={"TRADER_NAME": name, "TRADER_STYLE": style, "MINUTES": str(a.minutes), "TICK": str(a.tick)},
        )
        port = sbx.ports.expose(9300, "private", expires_in=int(a.minutes * 60) + 900)
        return {"sbx": sbx, "name": name, "style": style, "live": port.get("shareUrl") or port.get("url")}

    try:
        with cf.ThreadPoolExecutor(10) as pool:
            traders = list(pool.map(launch, zip(sandboxes, roster)))
        print("\nWatch them trade (private links):")
        for t in traders:
            print(f"  {t['name']:<16} {t['live']}")
        if a.detach:
            print(f"\nThey trade for {a.minutes:g} minutes on their own. See the leaderboard any time with:\n  python trading_floor.py --report\nand delete them at the end with --report --cleanup.")
            return
        board = os.path.join(os.getcwd(), "leaderboard.html")
        end = time.time() + a.minutes * 60
        opened = False
        while True:
            with cf.ThreadPoolExecutor(10) as pool:
                states = list(pool.map(read_wallet, traders))
            rows = sorted((s for s in states if s), key=lambda s: -s["value"])
            show(rows, end)
            write_board(board, rows, end)
            if not opened and not a.no_open:
                webbrowser.open("file://" + board)
                opened = True
            if time.time() > end and all(s and s.get("done") for s in states):
                break
            if time.time() > end + 120:
                break
            time.sleep(max(5, a.tick))
        print(f"\nWinner: {rows[0]['name']} ({rows[0]['about']}) at {rows[0]['pnl']:+.2%}" if rows else "\nNo results.")
        print(f"Leaderboard saved to {board}")
        if a.screenshots:
            os.makedirs(a.screenshots, exist_ok=True)
            with cf.ThreadPoolExecutor(10) as pool:
                for path in pool.map(lambda t: screenshot(t, a.screenshots), traders):
                    print(f"  {path}")
    except KeyboardInterrupt:
        print("\nStopping…")
        a.detach = False
    finally:
        if not a.detach:
            r = qr.destroy_many(metadata=TAG)
            print(f"Cleaned up {len(r['destroyed'])} sandboxes.")


def report(a):
    """The leaderboard of traders started with --detach, read from their sandboxes."""
    qr = Sandboxes()
    mine = [s for s in qr.list() if (s.get("metadata") or {}).get("demo") == TAG["demo"] and s.get("status") not in ("stopped", "destroyed")]
    traders = []
    for info in mine:
        sbx = qr.get(info["id"])
        try:
            live = next((p.get("shareUrl") or p.get("url") for p in sbx.ports.list() if p["port"] == 9300), "")
        except Exception:
            live = ""
        traders.append({"sbx": sbx, "name": info.get("name", info["id"]), "live": live or ""})
    with cf.ThreadPoolExecutor(10) as pool:
        rows = sorted((s for s in pool.map(read_wallet, traders) if s), key=lambda s: -s["value"])
    if rows:
        end = max(s["updated"] for s in rows) if all(s.get("done") for s in rows) else time.time()
        show(rows, end)
        write_board(os.path.join(os.getcwd(), "leaderboard.html"), rows, end)
    else:
        print("No traders running.")
    if a.screenshots and traders:
        os.makedirs(a.screenshots, exist_ok=True)
        with cf.ThreadPoolExecutor(10) as pool:
            for path in pool.map(lambda t: screenshot(t, a.screenshots), traders):
                print(f"  {path}")
    if a.cleanup:
        r = qr.destroy_many(metadata=TAG)
        print(f"Cleaned up {len(r['destroyed'])} sandboxes.")


SHOT = """
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
    page = [x for x in b.contexts[0].pages if "Trading Floor" in x.title()][-1]
    page.screenshot(path="desk.png")
"""


def screenshot(t, folder):
    """The trader's desk, as its live view shows it, saved as a PNG."""
    try:
        t["sbx"].files.write("shot.py", SHOT)
        t["sbx"].exec("python3 shot.py", timeout_ms=60_000)
        path = os.path.join(folder, t["name"].lower().replace(" ", "-").replace("(", "").replace(")", "") + ".png")
        with open(path, "wb") as f:
            f.write(t["sbx"].files.read("desk.png"))
        return path
    except Exception as e:
        return f"{t['name']}: no screenshot ({e})"


def read_wallet(t):
    import json

    try:
        s = json.loads(t["sbx"].files.read_text("wallet.json"))
        return {**s, "live": t["live"]}
    except Exception:
        return None


def show(rows, end):
    left = max(0, int(end - time.time()))
    when = f"{left // 60}:{left % 60:02d} left" if left else ("final" if all(s.get("done") for s in rows) else "trading")
    print(f"\n{'':2}{'Trader':<17}{'Style':<36}{'Wallet':>12}{'P&L':>9}{'Trades':>8}   {when}")
    for i, s in enumerate(rows, 1):
        print(f"{i:>2} {s['name']:<16} {s['about']:<35} ${s['value']:>10,.2f} {s['pnl']:>+8.2%} {s['trades']:>7}")
    sys.stdout.flush()


def write_board(path, rows, end):
    left = max(0, int(end - time.time()))
    body = "".join(
        f"<tr><td class=n>{i}</td><td><b>{html.escape(s['name'])}</b><br><span>{html.escape(s['about'])}</span></td>"
        f"<td class=v>${s['value']:,.2f}</td><td class='v {'up' if s['pnl'] >= 0 else 'down'}'>{s['pnl']:+.2%}</td>"
        f"<td class=v>{s['trades']}</td><td><span>{html.escape((s.get('last') or {}).get('why', 'Watching…'))}</span></td>"
        f"<td><a href='{html.escape(s['live'])}' target=_blank>Watch live</a></td></tr>"
        for i, s in enumerate(rows, 1)
    )
    with open(path, "w") as f:
        f.write(f"""<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=10><title>AI Trading Floor</title>
<style>body{{margin:0;background:#0b0f0d;color:#e8efe9;font:16px/1.4 system-ui,sans-serif;padding:32px 40px}}
h1{{margin:0 0 4px}} p{{color:#9fb3a8;margin:0 0 20px}} table{{border-collapse:collapse;width:100%}}
td{{padding:12px 16px 12px 0;border-top:1px solid #1d2622;vertical-align:top}} span{{color:#9fb3a8;font-size:14px}}
.n{{font:700 22px ui-monospace,monospace;color:#9fb3a8}} .v{{font:600 18px ui-monospace,monospace;white-space:nowrap}}
.up{{color:#3ddc97}} .down{{color:#ff6b6b}} a{{color:#3ddc97}}</style>
<h1>AI Trading Floor</h1><p>{len(rows)} traders · $10,000 of play money each · live crypto prices · {'final' if left == 0 else f'{left // 60}:{left % 60:02d} left'}</p>
<table>{body}</table>""")


if __name__ == "__main__":
    main()
