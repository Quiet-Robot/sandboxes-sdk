"""The signer's rules. Pure functions: no key, no network, easy to test.

A transaction is signed only if every rule passes. Anything not named in the
policy file is refused (deny by default).

The signer understands exactly two functions, both on a Uniswap-V2-style router,
and reads their arguments, so the limits are on what the transaction does, not
just where it goes:

* ``approve(spender, amount)`` on an allowed token: the spender must be an
  allowed router and the amount at most the token's ``max_amount``.
* ``swapExactTokensForTokens(amountIn, amountOutMin, path, to, deadline)`` on an
  allowed router: every token in ``path`` must be allowed, ``amountIn`` at most
  the first token's ``max_amount``, ``amountOutMin`` above zero, the proceeds
  must go back to the signer's own address, and the deadline must be near.

Every transaction must send no native value and cap its gas and fee. Per-day
counts and per-token amounts are checked against what the signer already signed.
"""

import json
import time

SWAP = "0x38ed1739"      # swapExactTokensForTokens(uint256,uint256,address[],address,uint256)
APPROVE = "0x095ea7b3"   # approve(address,uint256)
MAX_PATH = 4
MAX_DEADLINE_SECONDS = 3600
DEFAULT_MAX_GAS = 500_000
DEFAULT_MAX_GAS_PRICE_WEI = 100 * 10**9

DEFAULT = {
    # chain id -> {
    #   "routers": [addresses],
    #   "tokens": {address: {"max_amount": int, "max_per_day": int}},   # smallest units
    #   "max_gas": int, "max_gas_price_wei": int,                       # optional
    # }
    "chains": {},
    "max_tx_per_day": 20,      # signed transactions in any 24 h
    "expires_at": None,        # unix time after which nothing is signed
}


def load(path):
    with open(path) as f:
        p = json.load(f)
    return {**DEFAULT, **p}


def decode(tx):
    """The call's function and arguments, or raise ValueError for anything unexpected."""
    data = tx.get("data")
    if not isinstance(data, str) or len(data) < 10:
        raise ValueError("no function call")
    sel, body = data[:10].lower(), data[10:]
    try:
        raw = bytes.fromhex(body)
    except ValueError:
        raise ValueError("calldata is not hex") from None
    if len(raw) % 32:
        raise ValueError("calldata is not whole 32-byte words")
    words = [int.from_bytes(raw[i:i + 32], "big") for i in range(0, len(raw), 32)]

    def address(w):
        if w >> 160:
            raise ValueError("not an address")
        return "0x" + format(w, "040x")

    if sel == APPROVE:
        if len(words) != 2:
            raise ValueError("approve takes two arguments")
        return {"fn": "approve", "spender": address(words[0]), "amount": words[1]}
    if sel == SWAP:
        if len(words) < 6 or words[2] != 160:
            raise ValueError("unexpected swap layout")
        n = words[5]
        if not 2 <= n <= MAX_PATH or len(words) != 6 + n:
            raise ValueError("unexpected swap path")
        return {"fn": "swap", "amount_in": words[0], "min_out": words[1], "to": address(words[3]),
                "deadline": words[4], "path": [address(w) for w in words[6:]]}
    raise ValueError(f"function {sel} is not allowed")


def effects(tx):
    """(token, amount) a signed transaction spends, for the daily totals. Approvals spend nothing."""
    c = decode(tx)
    if c["fn"] == "swap":
        return c["path"][0], c["amount_in"]
    return (tx.get("to") or "").lower(), 0


def _int(v):
    if isinstance(v, bool):
        raise ValueError
    return int(v, 16) if isinstance(v, str) and v.lower().startswith("0x") else int(v)


def check(policy, tx, history, now=None, paused=False, wallet=None):
    """Return (ok, reason). `history` is [(unix_time, token, amount)] of what was already signed."""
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
    routers = {a.lower() for a in chain.get("routers", [])}
    tokens = {a.lower(): lim for a, lim in (chain.get("tokens") or {}).items()}
    if not to:
        return False, "contract creation is not allowed"
    try:
        if _int(tx.get("value") or 0) != 0:
            return False, "native value must be zero"
        gas = _int(tx.get("gas"))
        fee = _int(tx.get("maxFeePerGas") if tx.get("maxFeePerGas") is not None else tx.get("gasPrice"))
    except (TypeError, ValueError):
        return False, "gas and a fee are required, and value must be a number"
    if gas <= 0 or gas > int(chain.get("max_gas", DEFAULT_MAX_GAS)):
        return False, "gas is over the limit"
    if fee <= 0 or fee > int(chain.get("max_gas_price_wei", DEFAULT_MAX_GAS_PRICE_WEI)):
        return False, "gas price is over the limit"
    try:
        call = decode(tx)
    except ValueError as e:
        return False, str(e)
    if call["fn"] == "approve":
        lim = tokens.get(to)
        if lim is None:
            return False, f"{to} is not an allowed token"
        if call["spender"] not in routers:
            return False, "approvals may only go to an allowed router"
        if call["amount"] > int(lim["max_amount"]):
            return False, "approval is over the per-transaction limit"
        amount, token = 0, to
    else:
        if to not in routers:
            return False, f"{to} is not an allowed router"
        if not wallet or call["to"] != wallet.lower():
            return False, "swap proceeds must go to the signer's own address"
        if any(p not in tokens for p in call["path"]):
            return False, "the swap path has a token that is not allowed"
        if call["min_out"] <= 0:
            return False, "a minimum amount out is required"
        if not now - 60 <= call["deadline"] <= now + MAX_DEADLINE_SECONDS:
            return False, "the swap deadline is not within the next hour"
        token, amount = call["path"][0], call["amount_in"]
        if amount <= 0 or amount > int(tokens[token]["max_amount"]):
            return False, "amount is over the per-transaction limit"
    day = [h for h in history if now - h[0] < 86400]
    if len(day) >= policy["max_tx_per_day"]:
        return False, "daily transaction limit reached"
    spent = sum(h[2] for h in day if h[1] == token)
    if amount and spent + amount > int(tokens[token].get("max_per_day", 0)):
        return False, "daily amount limit reached for that token"
    return True, "ok"
