"""Run: python3 -m unittest test_signer  (from this folder)"""
import json, threading, time, unittest, urllib.request, urllib.error, tempfile, pathlib
from http.server import ThreadingHTTPServer
from eth_account import Account

import policy as P
import server as S

ROUTER = "0xfff9976782d46cc05630d1f6ebab18b2324d6b14"
TOKEN_A = "0x4444444444444444444444444444444444444444"
TOKEN_B = "0x1111111111111111111111111111111111111111"
OTHER = "0x2222222222222222222222222222222222222222"
ME = "0x3333333333333333333333333333333333333333"
LIM = {"max_amount": 1000, "max_per_day": 1500}
POL = {**P.DEFAULT, "chains": {"84532": {"routers": [ROUTER], "tokens": {TOKEN_A: LIM, TOKEN_B: LIM}}},
       "max_tx_per_day": 3}


def w(n):
    return format(int(n), "064x")


def a(addr):
    return addr.removeprefix("0x").rjust(64, "0")


def swap(amount_in=500, min_out=1, path=(TOKEN_A, TOKEN_B), to=ME, deadline=None):
    deadline = int(time.time()) + 300 if deadline is None else deadline
    return P.SWAP + w(amount_in) + w(min_out) + w(160) + a(to) + w(deadline) + w(len(path)) + "".join(a(x) for x in path)


def approve(spender=ROUTER, amount=500):
    return P.APPROVE + a(spender) + w(amount)


def tx(data=None, to=ROUTER, **kw):
    return {"chainId": 84532, "to": to, "data": data or swap(), "value": 0, "nonce": 0, "gas": 200000, "gasPrice": 1, **kw}


TX = tx()


class PolicyTest(unittest.TestCase):
    def ok(self, t, history=(), now=None):
        return P.check(POL, t, list(history), now, wallet=ME)

    def test_allows_a_good_swap_and_approve(self):
        self.assertTrue(self.ok(tx())[0])
        self.assertTrue(self.ok(tx(approve(), to=TOKEN_A))[0])

    def test_refuses_other_chain_contract_function(self):
        self.assertFalse(self.ok(tx(chainId=1))[0])
        self.assertFalse(self.ok(tx(to=OTHER))[0])
        self.assertFalse(self.ok(tx("0xa9059cbb" + w(0) * 2))[0])      # transfer
        self.assertFalse(self.ok(tx("0x"))[0])
        self.assertFalse(self.ok(tx(to=None))[0])

    def test_approve_only_to_a_router_and_within_the_cap(self):
        self.assertFalse(self.ok(tx(approve(spender=OTHER), to=TOKEN_A))[0])    # the drain attack
        self.assertFalse(self.ok(tx(approve(amount=1001), to=TOKEN_A))[0])
        self.assertFalse(self.ok(tx(approve(amount=2**256 - 1), to=TOKEN_A))[0])  # unlimited approval
        self.assertFalse(self.ok(tx(approve(), to=OTHER))[0])                    # not an allowed token

    def test_swap_arguments_are_read(self):
        self.assertFalse(self.ok(tx(swap(to=OTHER)))[0])                         # proceeds to someone else
        self.assertFalse(self.ok(tx(swap(path=(TOKEN_A, OTHER))))[0])           # unlisted token
        self.assertFalse(self.ok(tx(swap(amount_in=1001)))[0])
        self.assertFalse(self.ok(tx(swap(amount_in=0)))[0])
        self.assertFalse(self.ok(tx(swap(min_out=0)))[0])                        # no slippage floor
        self.assertFalse(self.ok(tx(swap(deadline=int(time.time()) + 99999)))[0])
        self.assertFalse(self.ok(tx(swap(deadline=1)))[0])
        self.assertFalse(self.ok(tx(swap() + "00"))[0])                          # trailing junk
        self.assertFalse(self.ok(tx(swap(path=(TOKEN_A,) * 5)))[0])

    def test_gas_and_value(self):
        self.assertFalse(self.ok(tx(value=1))[0])
        self.assertFalse(self.ok(tx(value=-1))[0])
        self.assertFalse(self.ok(tx(gas=10**7))[0])
        self.assertFalse(self.ok(tx(gasPrice=10**12))[0])
        t = tx()
        del t["gasPrice"]
        self.assertFalse(self.ok(t)[0])

    def test_daily_limits_expiry_and_pause(self):
        now = time.time()
        self.assertFalse(self.ok(tx(), [(now - 5, TOKEN_A, 1100)], now)[0])      # 1100 + 500 > 1500 a day
        self.assertTrue(self.ok(tx(), [(now - 5, TOKEN_A, 900)], now)[0])        # 900 + 500 = 1400, under 1500
        self.assertTrue(self.ok(tx(), [(now - 90000, TOKEN_A, 1000)], now)[0])   # older than a day
        self.assertFalse(self.ok(tx(), [(now - i, TOKEN_B, 0) for i in (5, 6, 7)], now)[0])   # 3 a day
        self.assertFalse(P.check({**POL, "expires_at": now - 1}, TX, [], now, wallet=ME)[0])
        self.assertFalse(P.check(POL, TX, [], now, paused=True, wallet=ME)[0])
        self.assertFalse(P.check(POL, TX, [], now)[0])                           # no wallet address: refuse swaps


class ServerTest(unittest.TestCase):
    def setUp(self):
        S.STATE["history"] = []
        d = pathlib.Path(tempfile.mkdtemp())
        self.stop = d / "STOP"
        self.acct = Account.create()   # a throwaway test key, never used elsewhere
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), S.make_handler(self.acct, POL, "t" * 30, self.stop, str(d / "log")))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()

    def call(self, path, body=None, token="t" * 30):
        req = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_auth_sign_refuse_stop(self):
        self.assertEqual(self.call("/address", token="wrong")[0], 401)
        self.assertEqual(self.call("/address")[1]["address"], self.acct.address)
        code, out = self.call("/sign", {"tx": tx(swap(to=self.acct.address))})
        self.assertEqual(code, 200)
        self.assertTrue(out["raw"].startswith("0x"))
        self.assertNotIn(self.acct.key.hex().removeprefix("0x"), json.dumps(out))
        self.assertEqual(self.call("/sign", {"tx": tx(chainId=1)})[0], 403)
        self.call("/stop", {})
        code, out = self.call("/sign", {"tx": tx(swap(to=self.acct.address))})
        self.assertEqual(code, 403)
        self.assertIn("stop", out["error"])


if __name__ == "__main__":
    unittest.main()
