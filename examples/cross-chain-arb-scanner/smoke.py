"""Testnet round trip: swap a little of token A into B and back, through the signer.

Proves the wallet, the signer's limits and the swap step work end to end, with
test tokens. It does not look for price gaps (testnet pools have none) and it does
not bridge: crossing chains is not built.

    python3 smoke.py --rpc https://... --chain-id 84532 --router 0x... \\
        --token-a 0x... --token-b 0x... --amount 1000000 \\
        --signer https://signer.example.com --token "$SIGNER_TOKEN"

Addresses are yours to supply, from the testnet's DEX docs. Put the router and both
tokens in the signer policy's list for that chain, with the swap and approve
functions (0x38ed1739, 0x095ea7b3).
"""

import argparse

from chain import Chain, Rpc
from signer.client import Signer, SignerRefused


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for k in ("rpc", "router", "token-a", "token-b", "signer", "token"):
        ap.add_argument("--" + k, required=True)
    ap.add_argument("--chain-id", type=int, required=True)
    ap.add_argument("--amount", type=int, required=True, help="token A, in its smallest unit")
    a = ap.parse_args()
    c = Chain(Rpc(a.rpc), a.chain_id, a.router, Signer(a.signer, a.token))
    print(f"Wallet {c.address}")
    have = c.balance_of(a.token_a)
    print(f"Holds {have} of token A")
    if have < a.amount:
        raise SystemExit("Not enough of token A: send it test tokens from the testnet's faucet first.")
    try:
        before = c.balance_of(a.token_b)
        out = c.swap(a.token_a, a.token_b, a.amount)
        print(f"Swapped: {out}")
        got = c.balance_of(a.token_b) - before
        if got <= 0:
            raise SystemExit("No token B received from swap.")
        print(f"Received {got} of token B, selling it back")
        print(f"Swapped back: {c.swap(a.token_b, a.token_a, got)}")
    except SignerRefused as e:
        raise SystemExit(f"The signer refused: {e}")


if __name__ == "__main__":
    main()
