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
    "expires_at": None,        # unix time after which nothing is signed
}


def load(path):
    with open(path) as f:
        p = json.load(f)
    return {**DEFAULT, **p}


def check(policy, tx, history, now=None, paused=False):
    """Return (ok, reason). `history` is [(unix_time, value_wei)] of what was already signed."""
    now = time.time() if now is None else now
    if paused:
        return False, "paused: the stop file exists"
    if policy["expires_at"] is not None and now > policy["expires_at"]:
        return False, "the policy has expired"
    chain = policy["chains"].get(str(tx.get("chainId")))
    if not chain:
        return False, f"chain {tx.get('chainId')} is not allowed"
    raw_to = tx.get("to")
    to = raw_to.lower() if isinstance(raw_to, str) else ""
    if not to or to not in {a.lower() for a in chain.get("routers", [])}:
        return False, f"{to or 'contract creation'} is not an allowed contract"
    raw_data = tx.get("data")
    data = raw_data if isinstance(raw_data, str) and raw_data else "0x"
    allowed = {s.lower() for s in (chain.get("selectors") or [])}
    if len(data) < 10 or data[:10].lower() not in allowed:
        return False, f"function {data[:10]} is not allowed"
    try:
        value = int(tx.get("value") or 0)
    except (TypeError, ValueError):
        return False, "invalid transaction value"
    if value < 0:
        return False, "value cannot be negative"
    if value > int(chain.get("max_value_wei", 0)):
        return False, "value is over the per-transaction limit"
    day = [(t, v) for t, v in history if now - t < 86400]
    if len(day) >= policy["max_tx_per_day"]:
        return False, "daily transaction limit reached"
    if sum(v for _, v in day) + value > int(policy["max_value_wei_per_day"]):
        return False, "daily value limit reached"
    return True, "ok"
