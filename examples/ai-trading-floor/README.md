# AI Trading Floor

Ten AI traders, ten browsers, one leaderboard. Each trader runs in its own Quiet Robot Agent Browser sandbox, trades a
$10,000 **play-money** crypto wallet (BTC, ETH, SOL) on live prices in its own style, and draws its desk in its
browser, so you can watch every one of them trade live.

No exchange account, no exchange key and no real money. Nothing here is trading advice.

```bash
pip install quietrobot-sandboxes
qr login                                   # or export QR_API_KEY=...
python trading_floor.py                    # ten traders, 30 minutes
python trading_floor.py --claude           # two of them are Claude (needs your ANTHROPIC_API_KEY secret)
python trading_floor.py --detach --minutes 240   # leave them trading
python trading_floor.py --report           # the leaderboard, any time
python trading_floor.py --report --cleanup # the final leaderboard, then delete them
```

On the Free plan a sandbox stops after an hour, so keep `--minutes` under 55 there; paid plans have no time limit.

| File | What it is |
|---|---|
| `trading_floor.py` | Runs on your computer: starts the sandboxes, keeps the leaderboard (`leaderboard.html`), cleans up. |
| `trader.py` | Runs in each sandbox: reads prices, trades in its style, draws its desk in the browser. |

Prices come from the public Coinbase Exchange API and headlines from CoinDesk's feed; those are the only hosts a
trader can reach (plus Claude's API with `--claude`, through the secrets gateway, so the key never enters the
sandbox). Each trade costs a 0.5% fee.

Guide: https://quietrobot.ai/docs/sandboxes/examples/ai-trading-floor
