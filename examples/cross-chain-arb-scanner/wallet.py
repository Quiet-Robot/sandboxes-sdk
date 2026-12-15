"""The wallet interface the scanner talks to, and the default play-money wallet.

Bring your own wallet logic by writing a class with these four methods and
passing its name with --wallet (see README, "Your own wallet"). The scanner
never touches a private key: it only asks the wallet to check and book a trade.
A wallet that signs real transactions should keep its key outside the sandbox
(a signer behind an HTTPS endpoint, reached through the secrets gateway) and
refuse anything outside its own limits.
"""

import json
import pathlib
import time


class Wallet:
    """What the scanner needs from a wallet. Subclass it and override all four."""

    name = "wallet"

    def balance_usd(self) -> float:
        """Cash available to trade, in US dollars."""
        raise NotImplementedError

    def check(self, trade: dict) -> tuple[bool, str]:
        """Allow or refuse a trade before it is booked: (ok, reason).

        `trade` has: token, buy_chain, sell_chain, usd, net_pct, net_usd.
        Put your own limits here (allowed chains, caps, an approval step).
        """
        raise NotImplementedError

    def execute(self, trade: dict) -> dict:
        """Place the trade and return a record of it. Paper wallets just book it."""
        raise NotImplementedError

    def report(self) -> dict:
        """Summary for the page and the leaderboard: value, start, trades."""
        raise NotImplementedError


class PaperWallet(Wallet):
    """Play money kept in a JSON file. Nothing real is bought or sold."""

    name = "paper"

    def __init__(self, path="wallet.json", start=10_000.0, max_trade=500.0, max_daily=2_000.0):
        self.path = pathlib.Path(path)
        self.max_trade, self.max_daily = max_trade, max_daily
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {
            "start": start, "cash": start, "trades": [],
        }

    def _save(self):
        self.path.write_text(json.dumps(self.state, indent=1))

    def balance_usd(self):
        return self.state["cash"]

    def check(self, trade):
        if trade["usd"] > self.max_trade:
            return False, f"over the ${self.max_trade:,.0f} per-trade limit"
        today = sum(t["usd"] for t in self.state["trades"] if time.time() - t["t"] < 86400)
        if today + trade["usd"] > self.max_daily:
            return False, f"over the ${self.max_daily:,.0f} daily limit"
        if trade["usd"] > self.state["cash"]:
            return False, "not enough cash"
        return True, "ok"

    def execute(self, trade):
        # The profit is booked whole: the scanner already took every cost out of net_usd.
        self.state["cash"] += trade["net_usd"]
        rec = {**trade, "t": time.time(), "mode": "paper"}
        self.state["trades"].append(rec)
        self._save()
        return rec

    def report(self):
        s = self.state
        return {"start": s["start"], "value": s["cash"], "trades": len(s["trades"]),
                "pnl": s["cash"] / s["start"] - 1, "last": (s["trades"] or [None])[-1]}
