"""Run: python3 -m unittest test_signer  (from this folder)"""
import json, threading, time, unittest, urllib.request, urllib.error, tempfile, pathlib
from http.server import ThreadingHTTPServer
from eth_account import Account

import policy as P
import server as S

ROUTER = "0xfff9976782d46cc05630d1f6ebab18b2324d6b14"
POL = {**P.DEFAULT, "chains": {"84532": {"routers": [ROUTER], "selectors": ["0x38ed1739"], "max_value_wei": 10}},
       "max_tx_per_day": 2, "max_value_wei_per_day": 15}
TX = {"chainId": 84532, "to": ROUTER, "data": "0x38ed1739" + "00" * 8, "value": 0, "nonce": 0, "gas": 200000, "gasPrice": 1}


class PolicyTest(unittest.TestCase):
    def ok(self, **kw):
        return P.check(POL, {**TX, **kw}, [])[0]

    def test_allows_listed(self):
        self.assertTrue(self.ok())

    def test_refuses_other_chain_contract_function(self):
        self.assertFalse(self.ok(chainId=1))
        self.assertFalse(self.ok(to="0x0000000000000000000000000000000000000002"))
        self.assertFalse(self.ok(data="0xa9059cbb" + "00" * 8))
        self.assertFalse(self.ok(data="0x"))
        self.assertFalse(self.ok(to=None))
        no_sel = {**POL, "chains": {"84532": {"routers": [ROUTER], "max_value_wei": 10}}}
        self.assertFalse(P.check(no_sel, TX, [])[0])

    def test_value_limits(self):
        self.assertFalse(self.ok(value=-1))
        self.assertFalse(self.ok(value=11))
        now = time.time()
        self.assertFalse(P.check(POL, {**TX, "value": 8}, [(now - 5, 8)], now)[0])   # 16 > 15 a day
        self.assertTrue(P.check(POL, {**TX, "value": 7}, [(now - 5, 8)], now)[0])

    def test_tx_count_and_expiry_and_pause(self):
        now = time.time()
        self.assertFalse(P.check(POL, TX, [(now - 5, 0), (now - 9, 0)], now)[0])
        self.assertTrue(P.check(POL, TX, [(now - 90000, 0), (now - 99000, 0)], now)[0])
        self.assertFalse(P.check({**POL, "expires_at": now - 1}, TX, [], now)[0])
        self.assertFalse(P.check({**POL, "expires_at": 0}, TX, [], 1)[0])
        self.assertFalse(P.check(POL, TX, [], now, paused=True)[0])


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
        code, out = self.call("/sign", {"tx": TX})
        self.assertEqual(code, 200)
        self.assertTrue(out["raw"].startswith("0x"))
        self.assertNotIn(self.acct.key.hex().removeprefix("0x"), json.dumps(out))
        self.assertEqual(self.call("/sign", {"tx": {**TX, "chainId": 1}})[0], 403)
        self.call("/stop", {})
        code, out = self.call("/sign", {"tx": TX})
        self.assertEqual(code, 403)
        self.assertIn("stop", out["error"])


if __name__ == "__main__":
    unittest.main()
