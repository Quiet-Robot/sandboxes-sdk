"""Cross-chain price-gap scanner. Play money by default; reads real prices.

For each token on your watchlist it finds the same-named token on several
chains (DexScreener's public API), compares the cheapest and the dearest pool
that both hold enough liquidity, takes every cost out of the gap, and asks the
wallet to book the ones that still pay. Nothing here is trading advice, and a
visible gap on a small token often isn't real: see the README.

    python3 scanner.py --once              # one scan, print the table
    python3 scanner.py --minutes 30        # keep scanning and book paper trades
"""

import argparse
import importlib
import json
import time
import urllib.parse
import urllib.request

from wallet import PaperWallet

API = "https://api.dexscreener.com/latest/dex/search?q="
# Rough one-way costs, in US dollars, of a swap on each chain. Edit to taste.
GAS = {"ethereum": 6.0, "base": 0.05, "arbitrum": 0.15, "optimism": 0.1, "polygon": 0.03,
       "bsc": 0.1, "avalanche": 0.2, "solana": 0.02}
DEFAULTS = dict(
    tokens="PEPE,MOG,BRETT,TOSHI,DEGEN,FLOKI,BONK,WIF",
    chains="ethereum,base,arbitrum,bsc,solana,polygon,optimism,avalanche",
    min_liquidity=50_000,   # a pool thinner than this is skipped
    min_volume=10_000,      # 24 h volume, so the pool is alive
    trade_usd=500,          # size of each paper trade
    fee_pct=0.30,           # DEX fee per swap, each side
    bridge_pct=0.10,        # bridge fee
    bridge_usd=1.5,         # plus a flat bridge cost
    decay_pct=50,           # share of the gap assumed gone by the time a bridge lands
    min_net_pct=0.5,        # book only if this much is left after every cost
    max_gap_pct=5,          # a bigger gap is far more likely a different token than a bargain
)


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "quietrobot-arb-recipe"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def pools(symbol, s):
    """Pools for a token symbol, grouped by chain: the deepest one per chain."""
    best = {}
    for p in get(API + urllib.parse.quote(symbol)).get("pairs") or []:
        b, chain = p.get("baseToken") or {}, p.get("chainId")
        if (b.get("symbol") or "").upper() != symbol.upper() or chain not in s["chains"]:
            continue
        liq, vol = (p.get("liquidity") or {}).get("usd") or 0, (p.get("volume") or {}).get("h24") or 0
        if liq < s["min_liquidity"] or vol < s["min_volume"] or not p.get("priceUsd"):
            continue
        if chain not in best or liq > best[chain]["liq"]:
            best[chain] = {"chain": chain, "price": float(p["priceUsd"]), "liq": liq, "vol": vol,
                           "name": b.get("name", ""), "addr": b.get("address", ""), "dex": p.get("dexId", ""),
                           "url": p.get("url", "")}
    return list(best.values())


def evaluate(symbol, ps, s):
    """The best buy/sell pair for this token with every cost taken out, or None."""
    out = None
    for lo in ps:
        for hi in ps:
            if hi["price"] <= lo["price"] or lo["chain"] == hi["chain"]:
                continue
            gap = hi["price"] / lo["price"] - 1
            if gap * 100 > s["max_gap_pct"]:
                continue
            usd = s["trade_usd"]
            slip = usd / lo["liq"] * 100 + usd / hi["liq"] * 100   # constant-product rule of thumb
            costs_pct = 2 * s["fee_pct"] + s["bridge_pct"] + slip
            net_pct = gap * 100 * (1 - s["decay_pct"] / 100) - costs_pct
            fixed = GAS.get(lo["chain"], 1) + GAS.get(hi["chain"], 1) + s["bridge_usd"]
            net_usd = usd * net_pct / 100 - fixed
            row = {"token": symbol, "buy_chain": lo["chain"], "sell_chain": hi["chain"], "usd": usd,
                   "buy_price": lo["price"], "sell_price": hi["price"], "gap_pct": gap * 100,
                   "net_pct": net_usd / usd * 100, "net_usd": net_usd,
                   "same_address": lo["addr"].lower() == hi["addr"].lower(),
                   "names_match": lo["name"].lower() == hi["name"].lower(),
                   "min_liq": min(lo["liq"], hi["liq"]), "buy_url": lo["url"], "sell_url": hi["url"]}
            if out is None or row["net_usd"] > out["net_usd"]:
                out = row
    return out


def scan(s):
    rows = []
    for sym in s["tokens"]:
        try:
            r = evaluate(sym, pools(sym, s), s)
        except Exception as e:  # one bad lookup shouldn't stop the scan
            print(f"{sym}: {e}")
            continue
        if r:
            rows.append(r)
        time.sleep(0.4)  # the API is public: stay polite
    return sorted(rows, key=lambda r: -r["net_usd"])


def show(rows, s):
    print(f"\n{'Token':<8}{'Buy on':<11}{'Sell on':<11}{'Gap':>8}{'Net':>9}{'Net $':>9}{'Min pool':>12}  Checks")
    for r in rows:
        checks = "same contract" if r["same_address"] else ("UNVERIFIED (names match, contracts differ)" if r["names_match"] else "NAMES DIFFER")
        print(f"{r['token']:<8}{r['buy_chain']:<11}{r['sell_chain']:<11}{r['gap_pct']:>7.2f}%{r['net_pct']:>8.2f}%{r['net_usd']:>9.2f}{r['min_liq']:>12,.0f}  {checks}")
    if not rows:
        print("No gaps between pools that pass the liquidity and volume filters.")


def load_wallet(spec):
    """'paper' or 'module:Class' for your own wallet (see README)."""
    if spec == "paper":
        return PaperWallet()
    mod, cls = spec.split(":")
    return getattr(importlib.import_module(mod), cls)()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for k, v in DEFAULTS.items():
        ap.add_argument("--" + k.replace("_", "-"), type=type(v), default=v)
    ap.add_argument("--wallet", default="paper", help="'paper' or module:Class (your own)")
    ap.add_argument("--allow-unverified", action="store_true", help="also book gaps where the contracts differ (bridged tokens; check them yourself first)")
    ap.add_argument("--once", action="store_true", help="scan once, print, book nothing")
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--tick", type=float, default=60, help="seconds between scans")
    a = ap.parse_args()
    s = {k: getattr(a, k) for k in DEFAULTS}
    s["tokens"] = [t.strip().upper() for t in s["tokens"].split(",") if t.strip()]
    s["chains"] = {c.strip().lower() for c in s["chains"].split(",") if c.strip()}
    if a.once:
        show(scan(s), s)
        return
    wallet = load_wallet(a.wallet)
    end = time.time() + a.minutes * 60
    booked = set()
    while time.time() < end:
        rows = scan(s)
        show(rows, s)
        for r in rows:
            key = (r["token"], r["buy_chain"], r["sell_chain"])
            if key in booked or r["net_pct"] < s["min_net_pct"] or not (r["same_address"] or (a.allow_unverified and r["names_match"])):
                continue
            ok, why = wallet.check(r)
            print(f"  {'BOOK' if ok else 'REFUSED'} {r['token']} {r['buy_chain']}->{r['sell_chain']}: {why}")
            if ok:
                wallet.execute(r)
                booked.add(key)
        rep = wallet.report()
        print(f"Wallet ${rep['value']:,.2f} ({rep['pnl']:+.2%}), {rep['trades']} trades")
        json.dump({**rep, "updated": time.time(), "name": "Arb scanner", "about": "cross-chain gaps"}, open("report.json", "w"))
        time.sleep(a.tick)


if __name__ == "__main__":
    main()
