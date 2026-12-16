from __future__ import annotations

from decimal import Decimal
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from policy import (  # noqa: E402
    MAX_MERCHANT_LEN,
    PolicyError,
    STAGING_DIR,
    contains_card_number,
    dollars_to_cents,
    host_matches,
    normalize_allowlist,
    normalize_domain_rule,
    normalize_local_staged_name,
    parse_budget_usd,
    redact_card_numbers,
    resolve_staged_remote_path,
    sanitize_staged_name,
    sanitize_task_id,
    validate_element_uid,
    validate_navigation_url,
    validate_purchase_request,
    validate_receipt_request,
)


class PolicyTest(unittest.TestCase):
    def test_domain_rule_normalization_and_matching(self) -> None:
        self.assertEqual(normalize_domain_rule("Example.COM."), "example.com")
        self.assertEqual(normalize_domain_rule("*.Cars.com"), "*.cars.com")
        self.assertEqual(
            normalize_allowlist(["cars.com", "CARS.COM", "*.cars.com"]),
            ("cars.com", "*.cars.com"),
        )
        self.assertTrue(host_matches("cars.com", "cars.com"))
        self.assertTrue(host_matches("www.cars.com", "*.cars.com"))
        self.assertTrue(host_matches("a.b.cars.com", "*.cars.com"))
        self.assertFalse(host_matches("cars.com", "*.cars.com"))
        self.assertFalse(host_matches("evilcars.com", "*.cars.com"))
        self.assertFalse(host_matches("evilcars.com", "cars.com"))

    def test_domain_rule_rejects_bad_inputs(self) -> None:
        for bad in ("", "   ", "https://cars.com", "cars.com/path", "*.com", "a:80", "u@cars.com", "bad host"):
            with self.assertRaises(PolicyError, msg=f"should reject {bad!r}"):
                normalize_domain_rule(bad)

    def test_navigation_url_fail_closed(self) -> None:
        url, host = validate_navigation_url("https://www.Cars.com/search?q=rav4", ("*.cars.com",))
        self.assertEqual(url, "https://www.Cars.com/search?q=rav4")
        self.assertEqual(host, "www.cars.com")

        for blocked in (
            "",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "chrome://settings",
            "data:text/html,<h1>hi</h1>",
            "ftp://example.com/a",
            "https://user:pass@example.com/",
            "https://evil.example.org/phish",
            "https://cars.com/\ninjected",
        ):
            with self.assertRaises(PolicyError, msg=f"should block {blocked!r}"):
                validate_navigation_url(blocked, ("cars.com", "*.cars.com"))

    def test_staging_path_blocks_traversal_and_dotfiles(self) -> None:
        self.assertEqual(sanitize_staged_name("resume_2026-v1.pdf"), "resume_2026-v1.pdf")
        self.assertEqual(normalize_local_staged_name("My Resume (2026).pdf"), "My_Resume_2026_.pdf")
        self.assertEqual(
            resolve_staged_remote_path("invoice.png"),
            f"{STAGING_DIR}/invoice.png",
        )
        for bad in ("", "../secret", "a/b.txt", "a\\b.txt", ".env", "..", "x\x00y.png", "a" * 181, "has space.txt"):
            with self.assertRaises(PolicyError, msg=f"should block {bad!r}"):
                sanitize_staged_name(bad)

    def test_dollars_to_cents_and_budget_parsing(self) -> None:
        self.assertEqual(dollars_to_cents("15"), 1500)
        self.assertEqual(dollars_to_cents("15.10"), 1510)
        self.assertEqual(dollars_to_cents(Decimal("19.99")), 1999)

        budget = parse_budget_usd("15", merchants=["Shop.Example.com"], other_merchants="block")
        self.assertEqual(budget.limit_cents, 1500)
        self.assertEqual(budget.merchants, ("shop.example.com",))
        self.assertEqual(budget.other_merchants, "block")

        with self.assertRaises(PolicyError):
            parse_budget_usd("0")
        with self.assertRaises(PolicyError):
            parse_budget_usd("-5")
        with self.assertRaises(PolicyError):
            parse_budget_usd("15", other_merchants="allow")
        with self.assertRaises(PolicyError):
            dollars_to_cents(True)  # type: ignore[arg-type]

    def test_card_number_detection_and_purchase_validation(self) -> None:
        # Standard Visa test PAN passes Luhn and must be rejected.
        self.assertTrue(contains_card_number("pay with 4242 4242 4242 4242"))
        self.assertFalse(contains_card_number("order id 9999888877776661"))  # fails Luhn
        self.assertFalse(contains_card_number("USB-C cable $14.99"))

        ok = validate_purchase_request(
            url="https://shop.example.com/checkout",
            items=[
                {"name": "USB-C Cable", "quantity": 1, "priceCents": 1299},
                {"name": "Shipping", "quantity": 1},
            ],
            total_cents=1499,
            currency="usd",
            merchant="Example Shop",
            note="Under $15 budget",
            allow_domains=("shop.example.com",),
        )
        self.assertEqual(ok["host"], "shop.example.com")
        self.assertEqual(ok["currency"], "USD")
        self.assertEqual(ok["total_cents"], 1499)
        self.assertNotIn("priceCents", ok["items"][1])

        # HTTP (non-HTTPS) checkout refused.
        with self.assertRaises(PolicyError):
            validate_purchase_request(
                url="http://shop.example.com/checkout",
                items=[{"name": "Cable", "quantity": 1, "priceCents": 500}],
                total_cents=500,
            )

        # Card number inside note or item refused.
        with self.assertRaises(PolicyError):
            validate_purchase_request(
                url="https://shop.example.com/checkout",
                items=[{"name": "Card 4242-4242-4242-4242", "quantity": 1, "priceCents": 500}],
                total_cents=500,
            )
        with self.assertRaises(PolicyError):
            validate_purchase_request(
                url="https://shop.example.com/checkout",
                items=[{"name": "Cable", "quantity": 1, "priceCents": 500}],
                total_cents=500,
                note="Use 4242424242424242",
            )

        # Merchant length matches server's 100-char limit; oversized URL / quantity rejected.
        long_merchant = validate_purchase_request(
            url="https://shop.example.com/checkout",
            items=[{"name": "Cable", "quantity": 1, "priceCents": 500}],
            total_cents=500,
            merchant="M" * 150,
        )
        self.assertEqual(len(long_merchant["merchant"]), MAX_MERCHANT_LEN)
        with self.assertRaises(PolicyError):
            validate_purchase_request(
                url="https://shop.example.com/" + "a" * 2000,
                items=[{"name": "Cable", "quantity": 1, "priceCents": 500}],
                total_cents=500,
            )
        with self.assertRaises(PolicyError):
            validate_purchase_request(
                url="https://shop.example.com/checkout",
                items=[{"name": "Cable", "quantity": 10001, "priceCents": 500}],
                total_cents=500,
            )

    def test_task_id_uid_redaction_and_receipt_validation(self) -> None:
        self.assertEqual(sanitize_task_id("market-1_ok.2"), "market-1_ok.2")
        for bad_id in ("", "../escape", "a/b", "a\\b", ".dot", "a" * 65, "has space"):
            with self.assertRaises(PolicyError, msg=f"should reject task_id {bad_id!r}"):
                sanitize_task_id(bad_id)

        self.assertEqual(validate_element_uid("e1"), "e1")
        self.assertEqual(validate_element_uid(" e42 "), "e42")
        for bad_uid in ("", "e0", "e-1", "1", 'e1"], input[type=password] [x="e2'):
            with self.assertRaises(PolicyError, msg=f"should reject uid {bad_uid!r}"):
                validate_element_uid(bad_uid)

        self.assertEqual(redact_card_numbers("card 4242-4242-4242-4242 ok"), "card [redacted-card] ok")
        self.assertEqual(redact_card_numbers("order 9999888877776661"), "order 9999888877776661")

        rec = validate_receipt_request(
            total_cents=1499,
            currency="usd",
            order_id="ORD-1",
            last4="4242",
            confirmation_url="about:blank",
            note="Done",
        )
        self.assertEqual(rec["currency"], "USD")
        self.assertIsNone(rec["confirmation_url"])
        self.assertEqual(rec["last4"], "4242")

        # Luhn-valid order IDs / millisecond timestamps in checkout or confirmation URLs are
        # sanitized instead of blocking checkout or receipt recording.
        luhn_purchase = validate_purchase_request(
            url="https://shop.example.com/checkout?ts=4242424242424242",
            items=[{"name": "Cable", "quantity": 1, "priceCents": 500}],
            total_cents=500,
        )
        self.assertEqual(luhn_purchase["url"], "https://shop.example.com/checkout")
        self.assertEqual(luhn_purchase["host"], "shop.example.com")

        luhn_path_purchase = validate_purchase_request(
            url="https://shop.example.com/orders/4242424242424242/pay",
            items=[{"name": "Cable", "quantity": 1, "priceCents": 500}],
            total_cents=500,
        )
        self.assertEqual(luhn_path_purchase["url"], "https://shop.example.com/orders/redacted/pay")

        luhn_receipt = validate_receipt_request(
            total_cents=500,
            confirmation_url="https://shop.example.com/thanks?order=4242424242424242",
        )
        self.assertEqual(luhn_receipt["confirmation_url"], "https://shop.example.com/thanks")

        with self.assertRaises(PolicyError):
            validate_receipt_request(total_cents=100, last4="42")
        with self.assertRaises(PolicyError):
            validate_receipt_request(total_cents=100, note="4242424242424242")
        with self.assertRaises(PolicyError):
            validate_receipt_request(total_cents=-1)


if __name__ == "__main__":
    unittest.main()
