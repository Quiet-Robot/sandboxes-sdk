"""Run the cross-chain scanner in a sandbox, check on it, and clean up.

    python run.py                      # start one sandbox, scan for 30 minutes
    python run.py --report             # the wallet and the scanner's log, any time
    python run.py --report --cleanup   # the same, then delete the sandbox

The sandbox can reach DexScreener's API and nothing else. Play money only.
"""

import argparse
import json
import os
import time

from quietrobot_sandboxes import Sandboxes

HERE = os.path.dirname(os.path.abspath(__file__))
TAG = {"demo": "cross-chain-arb-scanner"}
HOSTS = ["api.dexscreener.com"]


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--tick", type=float, default=60, help="seconds between scans")
    ap.add_argument("--tokens", help="comma-separated symbols to watch")
    ap.add_argument("--wallet-file", help="your own wallet module (a .py file with a Wallet subclass), used as <module>:<Class>")
    ap.add_argument("--wallet", default="paper", help="'paper' or module:Class")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--cleanup", action="store_true")
    a = ap.parse_args()
    qr = Sandboxes()
    if a.report or a.cleanup:
        for info in qr.list():
            if (info.get("metadata") or {}).get("demo") == TAG["demo"] and info.get("status") not in ("stopped", "destroyed"):
                sbx = qr.get(info["id"])
                try:
                    print(json.dumps(json.loads(sbx.files.read_text("report.json")), indent=1))
                    print(sbx.exec("tail -n 25 scan.log").stdout)
                except Exception as e:
                    print(f"{info['id']}: nothing yet ({e})")
        if a.cleanup:
            print(f"Cleaned up {len(qr.destroy_many(metadata=TAG)['destroyed'])} sandbox(es).")
        return
    sbx = qr.create(
        name="arb-scanner",
        egress={"mode": "allowlist", "allow": HOSTS},
        metadata=TAG,
        timeout_sec=int(a.minutes * 60) + 900,
        ephemeral=True,
    )
    for f in ("scanner.py", "wallet.py"):
        sbx.files.write(f, open(os.path.join(HERE, f)).read())
    if a.wallet_file:
        sbx.files.write(os.path.basename(a.wallet_file), open(a.wallet_file).read())
    cmd = f"python3 scanner.py --minutes {a.minutes} --tick {a.tick} --wallet {a.wallet}"
    if a.tokens:
        cmd += f" --tokens {a.tokens}"
    sbx.spawn(f"{cmd} > scan.log 2>&1")
    print(f"Scanning in {sbx.id} for {a.minutes:g} minutes. Check with: python run.py --report")


if __name__ == "__main__":
    main()
