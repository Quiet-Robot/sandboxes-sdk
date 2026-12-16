"""Run: python3 -m unittest test_chain  (from this folder). A fake chain; nothing leaves your computer."""
import unittest

import chain as C

R, A, B, ME = ("0x" + c * 40 for c in "1abc")


class FakeSigner:
    def __init__(self): self.signed = []
    def address(self): return ME
    def sign(self, tx):
        self.last = tx
        self.signed.append(tx)
        return "0x" + "ab" * 4


class FakeRpc:
    def __init__(self): self.sent = []
    def __call__(self, m, p):
        if m == "eth_call": return "0x" + "0" * 63 + "9"
        if m == "eth_getTransactionCount": return "0x5"
        if m == "eth_gasPrice": return "0x3b9aca00"
        if m == "eth_estimateGas": return "0x30d40"
        if m == "eth_sendRawTransaction":
            self.sent.append(p[0]); return "0x" + "11" * 32
        if m == "eth_getTransactionReceipt": return {"status": "0x1"}


class ChainTest(unittest.TestCase):
    def test_encoding(self):
        d = C.encode_swap(10, 9, [A, B], ME, 1000)
        self.assertTrue(d.startswith("0x38ed1739"))
        self.assertEqual(len(d), 10 + 64 * (5 + 1 + 2))
        self.assertEqual(C.encode_approve(R, 7)[:10], "0x095ea7b3")
        self.assertEqual(len(C.encode_approve(R, 7)), 10 + 128)
        self.assertEqual(int(C.encode_approve(R, 7)[-64:], 16), 7)

    def test_swap_approves_exactly_then_swaps(self):
        rpc, s = FakeRpc(), FakeSigner()
        c = C.Chain(rpc, 84532, R, s, slippage_pct=1)
        out = c.swap(A, B, 1000)
        self.assertEqual(len(rpc.sent), 2)           # approve, then swap
        self.assertEqual(s.signed[0]["to"], A)
        self.assertEqual(s.signed[0]["data"], C.encode_approve(R, 1000))
        self.assertEqual(out["min_out"], 8)           # quote 9, minus 1% slippage, floored
        self.assertEqual(s.last["to"], R)
        self.assertEqual(s.last["data"][:10], "0x38ed1739")
        self.assertEqual(s.last["nonce"], 5)
        self.assertEqual(s.last["gas"], int(0x30d40 * 1.3))


if __name__ == "__main__":
    unittest.main()
