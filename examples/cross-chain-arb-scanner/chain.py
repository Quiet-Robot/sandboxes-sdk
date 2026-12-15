"""Build and send swaps on a Uniswap-V2-style router, signing through the signer.

No private key lives here: every transaction goes to the signer, which refuses
anything outside its policy. Plain JSON-RPC over HTTPS, no chain library.
"""

import json
import time
import urllib.request

SWAP = "0x38ed1739"      # swapExactTokensForTokens(uint256,uint256,address[],address,uint256)
APPROVE = "0x095ea7b3"   # approve(address,uint256)
BALANCE = "0x70a08231"   # balanceOf(address)
GET_OUT = "0xd06ca61f"   # getAmountsOut(uint256,address[])


def word(n):
    return format(int(n), "064x")


def addr(a):
    return a.lower().removeprefix("0x").rjust(64, "0")


def encode_swap(amount_in, min_out, path, to, deadline):
    head = [word(amount_in), word(min_out), word(160), addr(to), word(deadline)]
    return SWAP + "".join(head) + word(len(path)) + "".join(addr(p) for p in path)


def encode_approve(spender, amount):
    return APPROVE + addr(spender) + word(amount)


def encode_balance(owner):
    return BALANCE + addr(owner)


def encode_get_out(amount_in, path):
    return GET_OUT + word(amount_in) + word(64) + word(len(path)) + "".join(addr(p) for p in path)


class Rpc:
    def __init__(self, url):
        self.url = url

    def __call__(self, method, params):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        req = urllib.request.Request(self.url, data=body, headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            out = json.loads(r.read())
        if "error" in out:
            raise RuntimeError(out["error"].get("message", out["error"]))
        return out["result"]


class Chain:
    """One chain: an RPC, its router, and a signer for one wallet address."""

    def __init__(self, rpc, chain_id, router, signer, slippage_pct=1.0):
        self.rpc, self.chain_id, self.router, self.signer = rpc, chain_id, router, signer
        self.address, self.slippage = signer.address(), slippage_pct

    def balance_of(self, token):
        return int(self.rpc("eth_call", [{"to": token, "data": encode_balance(self.address)}, "latest"]), 16)

    def quote(self, amount_in, path):
        out = self.rpc("eth_call", [{"to": self.router, "data": encode_get_out(amount_in, path)}, "latest"])
        return int(out[-64:], 16)   # the last amount of the returned array

    def _send(self, to, data):
        tx = {"chainId": self.chain_id, "to": to, "data": data, "value": 0,
              "nonce": int(self.rpc("eth_getTransactionCount", [self.address, "pending"]), 16),
              "gasPrice": int(self.rpc("eth_gasPrice", []), 16)}
        tx["gas"] = int(int(self.rpc("eth_estimateGas", [{"from": self.address, "to": to, "data": data}])
                            , 16) * 1.3)
        h = self.rpc("eth_sendRawTransaction", [self.signer.sign(tx)])
        for _ in range(40):
            rcpt = self.rpc("eth_getTransactionReceipt", [h])
            if rcpt:
                if int(rcpt["status"], 16) != 1:
                    raise RuntimeError(f"transaction {h} failed")
                return h
            time.sleep(3)
        raise RuntimeError(f"transaction {h} not mined in time")

    def swap(self, token_in, token_out, amount_in):
        """Approve exactly `amount_in`, then swap with a minimum out set by the quote and slippage."""
        path = [token_in, token_out]
        min_out = int(self.quote(amount_in, path) * (1 - self.slippage / 100))
        self._send(token_in, encode_approve(self.router, amount_in))
        h = self._send(self.router, encode_swap(amount_in, min_out, path, self.address, int(time.time()) + 300))
        return {"tx": h, "amount_in": amount_in, "min_out": min_out}
