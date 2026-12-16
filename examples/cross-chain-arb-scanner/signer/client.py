"""Ask the signer to sign a transaction. Use it from your Wallet.execute.

    from signer.client import Signer
    s = Signer("https://signer.example.com", token)   # token from a sandbox secret
    raw = s.sign({"chainId": 8453, "to": ROUTER, "data": calldata, "value": 0, "nonce": n, "gas": g, "gasPrice": p})
    # send `raw` to the chain's RPC with eth_sendRawTransaction

The signer refuses (SignerRefused) anything outside its policy.
"""

import json
import urllib.error
import urllib.request


class SignerRefused(Exception):
    pass


class Signer:
    def __init__(self, url, token):
        self.url, self.token = url.rstrip("/"), token

    def _call(self, path, body=None):
        req = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"authorization": f"Bearer {self.token}", "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                msg = json.loads(raw).get("error", f"HTTP {e.code}")
            except ValueError:
                msg = f"HTTP {e.code}"
            raise SignerRefused(msg) from None

    def address(self):
        return self._call("/address")["address"]

    def sign(self, tx):
        return self._call("/sign", {"tx": tx})["raw"]

    def stop(self):
        self._call("/stop", {})
