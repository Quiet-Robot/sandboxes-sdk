# Cross-chain price-gap scanner (play money)

Watches the same token on several chains, finds where it is cheapest and dearest, takes **every cost** out of the
gap (DEX fees, slippage from pool depth, gas, bridge fee, and the part of the gap that disappears while a bridge
lands) and books the ones that still pay in a **play-money** wallet. It reads real prices from DexScreener's public
API. No exchange account, no private key, no real money. Nothing here is trading advice.

```bash
pip install quietrobot-sandboxes
qr login                                         # or export QR_API_KEY=...
python run.py --minutes 30                       # scan in a sandbox that can reach one host
python run.py --report --cleanup                 # wallet, log, then delete it
python scanner.py --once --tokens PEPE,BRETT     # or just look, on your computer, nothing booked
```

| File | What it is |
|---|---|
| `scanner.py` | Finds gaps, applies the cost model and your limits, asks the wallet to book. |
| `wallet.py` | The wallet interface (4 methods) and the default play-money wallet. |
| `run.py` | Starts the sandbox (egress limited to `api.dexscreener.com`), reads its report, cleans up. |

## What to expect

Most gaps on small tokens are not real. The same symbol on two chains is often two different tokens, a pool can be
thin enough that the quote moves against you at your size, and a bridge takes minutes while a gap lasts seconds. So
the scanner books a gap only when both pools hold the **same contract** (add `--allow-unverified` for bridged
tokens, and check them yourself), caps the gap it believes at 5%, and assumes half of it is gone by the time a
bridge lands. Expect few or no trades; a quiet run is the honest answer. It also cannot tell a honeypot (a token
that can be bought but not sold) from a good one, which is the main way real money is lost on small tokens.

Testnets do not help here: their pools are made up, so there are no real gaps to find. A testnet run only proves
that signing and the wallet's limits work.

## Your own wallet

The scanner only calls four methods, so any wallet logic plugs in. Subclass `Wallet` in `wallet.py`:

```python
# mywallet.py
from wallet import Wallet

class MyWallet(Wallet):
    def balance_usd(self): ...            # cash you can trade
    def check(self, trade): ...           # (True, "ok") or (False, "why not"): your limits, an approval
    def execute(self, trade): ...         # place it, return a record
    def report(self): ...                 # {"start", "value", "trades", "pnl", "last"}
```

```bash
python run.py --wallet-file mywallet.py --wallet mywallet:MyWallet
```

### Real tokens: keep the key out of the sandbox

Do not put a private key in the sandbox or in your wallet class. Run a **signer** somewhere you control that holds the
key, knows the allowed chains, tokens and caps, and signs only trades inside them; `execute` sends it the
unsigned swap over HTTPS and it replies with a transaction hash. The sandbox's egress list then needs that one host
added. This example does not ship a signer: start on a testnet with a throwaway key, and use a smart account with a
capped, expiring session key if you want the chain itself to enforce the limits.
