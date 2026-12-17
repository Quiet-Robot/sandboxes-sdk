"""A small signer: holds one key, signs only what policy.json allows.

The key is read from the environment, never from a file or an argument, and is
never returned. Run it somewhere you control (not in the sandbox), put it behind
HTTPS, and give the sandbox a bearer token to reach it.

    SIGNER_KEY=0x... SIGNER_TOKEN=... python3 server.py --policy policy.json --port 8787

    GET  /address            the wallet address
    POST /sign   {"tx": {...}}   -> {"raw": "0x..."} or 403 {"error": why}
    POST /stop               pause for good (delete the stop file to resume)

A stop file (default ./STOP) pauses signing until you remove it.
"""

import argparse
import hmac
import json
import os
import pathlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from eth_account import Account
from eth_utils import to_checksum_address

import policy as P

STATE = {"history": []}


def _int_field(v):
    return int(v, 16) if isinstance(v, str) and v.startswith(("0x", "0X")) else int(v)


def make_handler(account, pol, token, stop_file, log_path):
    lock = threading.Lock()
    token_bytes = token.encode("utf-8")

    def log(entry):
        with open(log_path, "a") as f:
            f.write(json.dumps({"t": time.time(), **entry}) + "\n")

    class H(BaseHTTPRequestHandler):
        timeout = 20

        def reply(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def authed(self):
            auth = self.headers.get("authorization") or ""
            if not auth.startswith("Bearer "):
                return False
            return hmac.compare_digest(auth[7:].encode("utf-8"), token_bytes)

        def do_GET(self):
            if not self.authed():
                return self.reply(401, {"error": "bad token"})
            if self.path == "/address":
                return self.reply(200, {"address": account.address})
            self.reply(404, {"error": "not found"})

        def do_POST(self):
            if not self.authed():
                return self.reply(401, {"error": "bad token"})
            try:
                n = int(self.headers.get("content-length") or 0)
            except ValueError:
                return self.reply(400, {"error": "bad content-length"})
            if n < 0 or n > 65536:
                return self.reply(400, {"error": "invalid body length"})
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self.reply(400, {"error": "bad json"})
            if not isinstance(body, dict):
                return self.reply(400, {"error": "bad json"})
            if self.path == "/stop":
                with lock:
                    stop_file.write_text("stopped")
                    log({"event": "stop"})
                return self.reply(200, {"stopped": True})
            if self.path != "/sign":
                return self.reply(404, {"error": "not found"})
            tx = body.get("tx")
            if not isinstance(tx, dict):
                return self.reply(400, {"error": "missing tx object"})
            norm_tx = dict(tx)
            if "value" in norm_tx and norm_tx["value"] is not None:
                try:
                    norm_tx["value"] = _int_field(norm_tx["value"])
                except (TypeError, ValueError):
                    return self.reply(400, {"error": "invalid value"})
            with lock:
                ok, why = P.check(pol, norm_tx, STATE["history"], paused=stop_file.exists(), wallet=account.address)
                if not ok:
                    log({"event": "refused", "why": why, "chainId": tx.get("chainId"), "to": tx.get("to")})
                    return self.reply(403, {"error": why})
                try:
                    clean = {k: norm_tx[k] for k in ("chainId", "to", "value", "data", "nonce", "gas", "gasPrice",
                                                     "maxFeePerGas", "maxPriorityFeePerGas") if k in norm_tx}
                    clean["to"] = to_checksum_address(clean["to"])
                    clean["value"] = _int_field(clean.get("value") or 0)
                    for k in ("chainId", "nonce", "gas", "gasPrice", "maxFeePerGas", "maxPriorityFeePerGas"):
                        if k in clean:
                            clean[k] = _int_field(clean[k])
                    signed = account.sign_transaction(clean)
                except Exception as e:
                    log({"event": "error", "why": str(e), "chainId": tx.get("chainId"), "to": tx.get("to")})
                    return self.reply(400, {"error": f"cannot sign transaction: {e}"})
                STATE["history"].append((time.time(), *P.effects(norm_tx)))
                log({"event": "sign", "why": why, "chainId": clean.get("chainId"), "to": clean.get("to")})
            self.reply(200, {"raw": "0x" + signed.raw_transaction.hex().removeprefix("0x")})

        def log_message(self, *a):
            pass

    return H


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--policy", default="policy.json")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--stop-file", default="STOP")
    ap.add_argument("--log", default="signer.log")
    a = ap.parse_args()
    key, token = os.environ.get("SIGNER_KEY"), os.environ.get("SIGNER_TOKEN")
    if not key or not token or len(token) < 24:
        raise SystemExit("Set SIGNER_KEY and SIGNER_TOKEN (at least 24 characters) in the environment.")
    acct = Account.from_key(key)
    ThreadingHTTPServer((a.host, a.port), make_handler(acct, P.load(a.policy), token, pathlib.Path(a.stop_file), a.log)).serve_forever()


if __name__ == "__main__":
    main()
