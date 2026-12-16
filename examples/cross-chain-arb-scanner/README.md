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

### Real tokens: the signer

`signer/` is a small reference signer. It holds one key (from the environment, never returned), and signs a
transaction only if `policy.json` allows it: the chain, the exact contract and function, the native value per
transaction and per day, and a count of transactions per day. Everything not listed is refused. A `STOP` file, or
`POST /stop`, pauses it until you delete the file. Run it on a machine you control, behind HTTPS, and give the
sandbox only its bearer token (as a secret) and its host (in the allowed hosts). Your `Wallet.execute` builds the
swap, asks `signer.client.Signer.sign` for the signed bytes and sends them to an RPC.

```bash
pip install eth-account
cd signer && cp policy.example.json policy.json        # edit chains, router, function
SIGNER_KEY=0x... SIGNER_TOKEN=<24+ characters> python3 server.py --policy policy.json
python3 -m unittest test_signer                        # the rules, tested without any key of yours
```

**What the signer does not do.** It checks only the 4-byte function selector, not the arguments inside calldata
(token amounts, `approve` spender or allowance, or swap recipient; an on-chain allowance also outlives `STOP`). Its
daily counters live in memory (they reset on restart) and do not cap gas fees. The real cap on what can be lost is what you put in the wallet:
fund it with an amount you accept losing, never more. Start on a testnet with a throwaway key. A smart account with a
capped, expiring session key is the next step if you want the chain itself to enforce token limits.

### Testnet round trip

`chain.py` builds the swap (approve the exact amount, then swap with a minimum out set from a quote) and sends it
through the signer; `smoke.py` runs a swap from token A to B and back on a testnet with test tokens, so you can
check the wallet, the signer's limits and the swap step end to end. You supply the testnet's RPC, router and token
addresses, and list the router and both tokens in the signer's policy. `python3 -m unittest test_chain` tests the
encoding and the sequence on a fake chain. **Not built:** bridging between chains. The scanner can find a gap across
chains, but nothing here moves funds from one chain to another, so it cannot yet act on one.

#### Ethereum Sepolia, ready to use

`signer/policy.sepolia.json` allows the Uniswap V2 router on Sepolia (`0xeE56…CfE3`), WETH and the Sepolia LINK token, with approve and swap only. On-chain, the router has code, answers `factory()`, and a WETH/LINK pool exists. Use the free RPC `https://ethereum-sepolia-rpc.publicnode.com` (chain id 11155111). Testnet pools can be nearly empty, so the quote and minimum-out will show it: keep amounts small.
