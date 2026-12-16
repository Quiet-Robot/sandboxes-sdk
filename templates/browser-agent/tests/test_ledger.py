from __future__ import annotations

import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ledger import VerificationLedger, origin_of, sha256_bytes  # noqa: E402


class LedgerTest(unittest.TestCase):
    def test_origin_extraction(self) -> None:
        self.assertEqual(origin_of("https://www.Cars.com/vehicledetail/123"), "https://www.cars.com")
        self.assertEqual(origin_of("https://example.com:443/a"), "https://example.com")
        self.assertEqual(origin_of("http://localhost:8080/app"), "http://localhost:8080")
        self.assertEqual(origin_of("about:blank"), "")
        self.assertEqual(origin_of(""), "")

    def test_records_steps_origins_and_screenshot_sha256(self) -> None:
        ticks = iter(["2026-12-16T00:00:01Z", "2026-12-16T00:00:02Z", "2026-12-16T00:00:03Z"])
        ledger = VerificationLedger(clock=lambda: next(ticks))

        ledger.record(
            action="new_page",
            url="https://cars.com/search",
            title="Cars Search",
            page_id=1,
            isolated_context="market-1",
        )
        raw_shot = b"\x89PNG\r\nfake-shot-bytes"
        obs = ledger.record(
            action="take_screenshot",
            url="https://cars.com/listing/42",
            title="2022 RAV4",
            page_id=1,
            screenshot_path="shots/task-1-01.png",
            screenshot_bytes=raw_shot,
        )
        ledger.record(
            action="navigate_page",
            url="https://tracker.other.net/redir",
            title="Redirect",
            page_id=1,
            off_allowlist=True,
        )

        self.assertEqual(obs.step, 2)
        self.assertEqual(obs.screenshot_sha256, sha256_bytes(raw_shot))
        self.assertEqual(ledger.origins(), ["https://cars.com", "https://tracker.other.net"])
        self.assertEqual(len(ledger.off_allowlist_events()), 1)

        ledger.warm_cdp = True
        ledger.browser_identity = {"status": "mismatch", "consistent": False, "notes": ["tz mismatch"]}
        data = ledger.to_dict()
        self.assertEqual(data["steps"], 3)
        self.assertTrue(data["warmCdp"])
        self.assertEqual(data["browserIdentity"]["status"], "mismatch")
        self.assertEqual(data["offAllowlistCount"], 1)
        self.assertEqual(len(data["screenshots"]), 1)
        self.assertEqual(data["screenshots"][0]["sha256"], sha256_bytes(raw_shot))

        summary = ledger.format_summary()
        self.assertIn("https://cars.com", summary)
        self.assertIn("WARNING: 1 off-allowlist", summary)
        self.assertIn("browser timezone/locale", summary)


if __name__ == "__main__":
    unittest.main()
