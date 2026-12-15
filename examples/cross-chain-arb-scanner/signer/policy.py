"""The signer's rules. Pure functions: no key, no network, easy to test.

A transaction is signed only if every rule passes. Anything not named in the
policy file is refused (deny by default).
"""

import json
import time

DEFAULT = {
    "chains": {},              # chain id -> {"routers": [addresses], "max_value_wei": int, "selectors": ["0x..."]}
    "max_tx_per_day": 20,      # signed transactions in any 24 h
    "max_value_wei_per_day": 0,  # native value (ETH, BNB...) sent in any 24 h; 0 = none
    "stop_loss": {"min_balance_wei": 0},   # pause for good below this native balance (checked by the server)
    "expires_at": None,        # unix time after which nothing is signed
}


def load(path):
    p = json.load(open(path))
    return {**DEFAULT, **p}


def check(policy, tx, history, now=None, paused=False):
    """Return (ok, reason). `history` is [(unix_time, value_wei)] of what was already signed."""
    now = now or time.time()
    if paused:
        return False, "paused: the stop file exists"
    if policy["expires_at"] and now > policy["expires_at"]:
        return False, "the policy has expired"
    chain = policy["chains"].get(str(tx.get("chainId")))
    if not chain:
        return False, f"chain {tx.get('chainId')} is not allowed"
    to = (tx.get("to") or "").lower()
    if to not in {a.lower() for a in chain.get("routers", [])}:
        return False, f"{to or 'contract creation'} is not an allowed contract"
    data = tx.get("data") or "0x"
    allowed = chain.get("selectors")
    if allowed is not None and data[:10].lower() not in {s.lower() for s in allowed}:
        return False, f"function {data[:10]} is not allowed"
    value = int(tx.get("value") or 0)
    if value > int(chain.get("max_value_wei", 0)):
        return False, "value is over the per-transaction limit"
    day = [(t, v) for t, v in history if now - t < 86400]
    if len(day) >= policy["max_tx_per_day"]:
        return False, "daily transaction limit reached"
    if sum(v for _, v in day) + value > int(policy["max_value_wei_per_day"]):
        return False, "daily value limit reached"
    return True, "ok"
