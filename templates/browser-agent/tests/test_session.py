from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from human_input import HumanInputPlanner  # noqa: E402
from orchestrator import BrowserTask, run_browser_task  # noqa: E402
from policy import CardConfig, PolicyError, parse_budget_usd  # noqa: E402
from runtime_script import RUNTIME_BOOTSTRAP_CODE  # noqa: E402
from session import BrowserSession, SessionConfig  # noqa: E402

_STDOUT_LIMIT = 64 * 1024  # Matches the sandbox stdout cap.


class FakePorts:
    def __init__(self) -> None:
        self.exposed: list[tuple[int, str]] = []

    def expose(self, port: int, access: str = "private") -> dict[str, Any]:
        self.exposed.append((port, access))
        return {"port": port, "access": access, "shareUrl": f"https://s.quietrobot.dev/live-{port}"}


class FakeFiles:
    def __init__(self) -> None:
        self.written: dict[str, bytes] = {}
        self.removed: list[str] = []

    def write(self, path: str, data: bytes | str) -> dict[str, Any]:
        raw = data.encode("utf-8") if isinstance(data, str) else data
        self.written[path] = raw
        return {"path": path, "bytes": len(raw)}

    def read(self, path: str) -> bytes:
        if path not in self.written:
            raise FileNotFoundError(path)
        return self.written[path]

    def read_text(self, path: str, encoding: str = "utf-8") -> str:
        return self.read(path).decode(encoding)

    def remove(self, path: str) -> dict[str, Any]:
        self.removed.append(path)
        self.written.pop(path, None)
        return {"removed": path}


class FakeSandbox:
    """Server-faithful fake enforcing 64 KiB stdout cap and API-key budget tightening rules."""

    def __init__(self, sbx_id: str, create_kwargs: dict[str, Any]) -> None:
        self.id = sbx_id
        self.create_kwargs = create_kwargs
        self.ports = FakePorts()
        self.files = FakeFiles()
        self.exec_calls: list[str] = []
        self.run_code_calls: list[tuple[str, int | None]] = []
        self.timeout_updates: list[int] = []
        self.destroyed = False
        self.budget_calls: list[dict[str, Any]] = []
        self.login_fills: list[tuple[str, bool]] = []
        self.help_calls: list[dict[str, Any]] = []
        self.purchase_calls: list[dict[str, Any]] = []
        self.cancelled_purchases: list[str] = []
        self.card_fills: list[dict[str, Any]] = []
        self.receipt_calls: list[dict[str, Any]] = []
        self.current_url = "https://shop.example.com/checkout"
        self.current_title = "Example Checkout"
        self.extra_pages: list[dict[str, Any]] = []
        self.next_purchase_status = "approved"
        self.next_receipt_mismatch: str | None = None
        self.redirect_url: str | None = None
        self.warm_cdp = True
        self.screenshot_bytes = b"\xff\xd8\xff" + b"fake-jpeg-bytes" * 4
        self.identity_report: dict[str, Any] = {
            "configured": True,
            "consistent": True,
            "presents": {"mode": "chrome", "timezone": "America/New_York", "locale": "en-US", "screen": "1440x900", "signed": False},
            "leaves": {"via": "region", "region": "iad", "country": None},
            "expected": {"timezone": "America/New_York", "locale": "en-US"},
            "notes": [],
        }
        self._shot_counter = 0

    def exec(self, cmd: str, **_kwargs: Any) -> dict[str, Any]:
        self.exec_calls.append(cmd)
        return {"exitCode": 0, "stdout": "", "stderr": ""}

    def set_timeout(self, timeout_sec: int) -> dict[str, Any]:
        self.timeout_updates.append(timeout_sec)
        return {"timeoutSec": timeout_sec}

    def browser_identity(self) -> dict[str, Any]:
        return dict(self.identity_report)

    def _finish_stdout(self, text: str) -> dict[str, Any]:
        # Enforce the API's real 64 KiB stdout truncation limit so oversized inline replies fail here too.
        raw = text.encode("utf-8")[:_STDOUT_LIMIT].decode("utf-8", errors="ignore")
        return {"stdout": raw, "error": None}

    def run_code(self, code: str, timeout_ms: int | None = None) -> dict[str, Any]:
        self.run_code_calls.append((code, timeout_ms))
        if "_QR_PW = sync_playwright().start()" in code:
            return self._finish_stdout(json.dumps({"ready": True, "warm_cdp": self.warm_cdp, "cdp_filter": self.warm_cdp}))
        if "_qr_dispatch('take_screenshot'" in code:
            self._shot_counter += 1
            path = f"/tmp/.qr-browser-shot-fake-{self._shot_counter}.jpg"
            self.files.write(path, self.screenshot_bytes)
            return self._finish_stdout(
                json.dumps(
                    {
                        "ok": True,
                        "format": "jpeg",
                        "image_path": path,
                        "byte_length": len(self.screenshot_bytes),
                        "observed": {
                            "page_id": 1,
                            "isolated_context": None,
                            "url": self.current_url,
                            "title": self.current_title,
                            "warm_cdp": self.warm_cdp,
                        },
                    }
                )
            )
        if "_qr_dispatch('observe'" in code:
            return self._finish_stdout(
                json.dumps(
                    {
                        "ok": True,
                        "observed": {
                            "page_id": 1,
                            "isolated_context": None,
                            "url": self.current_url,
                            "title": self.current_title,
                            "warm_cdp": self.warm_cdp,
                        },
                    }
                )
            )
        if "_qr_dispatch('list_pages'" in code:
            pages = [
                {
                    "page_id": 1,
                    "isolated_context": None,
                    "url": self.current_url,
                    "title": self.current_title,
                    "warm_cdp": self.warm_cdp,
                },
                *self.extra_pages,
            ]
            return self._finish_stdout(json.dumps({"ok": True, "pages": pages, "active_page_id": 1}))
        if "_qr_dispatch('locate'" in code:
            return self._finish_stdout(
                json.dumps(
                    {
                        "ok": True,
                        "box": {"x": 100.0, "y": 200.0, "width": 120.0, "height": 40.0},
                        "mouse": [50.0, 50.0],
                        "tag": "input",
                        "input_type": "text",
                        "observed": {
                            "page_id": 1,
                            "isolated_context": None,
                            "url": self.current_url,
                            "title": self.current_title,
                            "warm_cdp": self.warm_cdp,
                        },
                    }
                )
            )
        if "_qr_dispatch('list_console_messages'" in code:
            return self._finish_stdout(
                json.dumps(
                    {
                        "ok": True,
                        "messages": [],
                        "console_capture": {
                            "status": "suppressed_by_cdp_filter",
                            "js_errors_observable": False,
                            "note": "Runtime.enable is filtered in Chrome mode.",
                        },
                        "observed": {
                            "page_id": 1,
                            "isolated_context": None,
                            "url": self.current_url,
                            "title": self.current_title,
                            "warm_cdp": self.warm_cdp,
                        },
                    }
                )
            )
        if "_qr_dispatch('new_page'" in code or "_qr_dispatch('navigate_page'" in code:
            url = self.redirect_url or self.current_url
            return self._finish_stdout(
                json.dumps(
                    {
                        "ok": True,
                        "observed": {
                            "page_id": 1,
                            "isolated_context": "clean-1" if "clean-1" in code else None,
                            "url": url,
                            "title": self.current_title,
                            "warm_cdp": self.warm_cdp,
                        },
                        "snapshot": {"nodes": [{"uid": "e1", "role": "button", "name": "Buy"}], "text": "Hello"},
                    }
                )
            )
        return self._finish_stdout(
            json.dumps(
                {
                    "ok": True,
                    "observed": {
                        "page_id": 1,
                        "isolated_context": None,
                        "url": self.current_url,
                        "title": self.current_title,
                        "warm_cdp": self.warm_cdp,
                    },
                }
            )
        )

    def set_browser_budget(self, **kwargs: Any) -> dict[str, Any]:
        # API keys cannot set auto_under_cents on a fresh sandbox.
        if kwargs.get("auto_under_cents") is not None:
            err = RuntimeError("A key can only make a purchase budget tighter: it can't raise the amount that needs no approval.")
            setattr(err, "code", "forbidden")
            setattr(err, "status", 403)
            raise err
        self.budget_calls.append(kwargs)
        return kwargs

    def browser_budget(self) -> dict[str, Any]:
        return self.budget_calls[-1] if self.budget_calls else {"set": False}

    def fill_login(self, login: str, submit: bool = True) -> dict[str, Any]:
        self.login_fills.append((login, submit))
        return {"login": login, "filled": ["username", "password"], "host": "shop.example.com", "submitted": submit}

    def ask_for_help(self, **kwargs: Any) -> dict[str, Any]:
        self.help_calls.append(kwargs)
        return {"id": "hlp_1", "status": "done", "note": "Completed CAPTCHA"}

    def request_purchase(self, **kwargs: Any) -> dict[str, Any]:
        self.purchase_calls.append(kwargs)
        return {"id": "pur_123", "status": self.next_purchase_status, "totalCents": kwargs["total_cents"]}

    def cancel_purchase(self, purchase_id: str) -> dict[str, Any]:
        self.cancelled_purchases.append(purchase_id)
        return {"id": purchase_id, "status": "cancelled"}

    def fill_card(self, secret: str, card: str, sites: list[str] | None = None, submit: bool = False) -> dict[str, Any]:
        self.card_fills.append({"secret": secret, "card": card, "sites": sites, "submit": submit})
        return {"filled": ["number", "expiry", "cvc"], "host": (sites or [None])[0], "last4": "4242", "submitted": submit}

    def purchase_receipt(self, purchase_id: str, **kwargs: Any) -> dict[str, Any]:
        self.receipt_calls.append({"purchase_id": purchase_id, **kwargs})
        return {"id": purchase_id, "status": "completed", "mismatch": self.next_receipt_mismatch}

    def destroy(self) -> dict[str, Any]:
        self.destroyed = True
        return {"status": "destroyed"}


class FakeQRClient:
    def __init__(self) -> None:
        self.sandboxes: list[FakeSandbox] = []

    def create(self, **kwargs: Any) -> FakeSandbox:
        sbx = FakeSandbox(f"sbx_test{len(self.sandboxes) + 1}", kwargs)
        self.sandboxes.append(sbx)
        return sbx


class SessionTest(unittest.TestCase):
    def test_runtime_bootstrap_code_is_valid_python_with_no_sdk_import(self) -> None:
        compile(RUNTIME_BOOTSTRAP_CODE, "<qr-browser-runtime>", "exec")
        self.assertIn("connect_over_cdp", RUNTIME_BOOTSTRAP_CODE)
        self.assertIn("warm_browser_unavailable", RUNTIME_BOOTSTRAP_CODE)
        self.assertIn("_qr_emit", RUNTIME_BOOTSTRAP_CODE)
        self.assertIn("image_path", RUNTIME_BOOTSTRAP_CODE)
        self.assertIn("filter.pid", RUNTIME_BOOTSTRAP_CODE)
        self.assertIn("suppressed_by_cdp_filter", RUNTIME_BOOTSTRAP_CODE)
        self.assertIn("Promise.race", RUNTIME_BOOTSTRAP_CODE)
        self.assertIn("unsnapshotted_frames", RUNTIME_BOOTSTRAP_CODE)
        self.assertNotIn("quietrobot_sandboxes", RUNTIME_BOOTSTRAP_CODE)

    def test_warm_cdp_required_by_default_and_unmanaged_opt_in_restricted(self) -> None:
        class UnwarmQR(FakeQRClient):
            def create(self, **kwargs: Any) -> FakeSandbox:
                sbx = super().create(**kwargs)
                sbx.warm_cdp = False
                return sbx

        with tempfile.TemporaryDirectory() as tmp:
            # Default: warm_cdp=False fails closed and destroys microVM.
            qr = UnwarmQR()
            with self.assertRaises(RuntimeError):
                with BrowserSession(qr, SessionConfig(output_dir=Path(tmp))):
                    pass
            self.assertTrue(qr.sandboxes[0].destroyed)

            # Opt-in disallowed in chrome mode or with managed options.
            with self.assertRaises(PolicyError):
                BrowserSession(qr, SessionConfig(output_dir=Path(tmp), browser_mode="chrome", allow_unmanaged_browser=True))
            with self.assertRaises(PolicyError):
                BrowserSession(
                    qr,
                    SessionConfig(
                        output_dir=Path(tmp),
                        browser_mode="light",
                        browser_login="acme",
                        allow_unmanaged_browser=True,
                    ),
                )

            # Opt-in allowed in bare light mode.
            qr_ok = UnwarmQR()
            with BrowserSession(
                qr_ok,
                SessionConfig(output_dir=Path(tmp), browser_mode="light", allow_unmanaged_browser=True),
            ) as session:
                self.assertFalse(session.ledger.warm_cdp)

    def test_large_screenshot_over_64kib_uses_file_transport_and_cleans_up(self) -> None:
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SessionConfig(output_dir=Path(tmp), task_id="big-shot")
            with BrowserSession(qr, cfg) as session:
                sbx = qr.sandboxes[0]
                sbx.screenshot_bytes = b"\xff\xd8\xff" + (b"A" * 120_000)  # > 64 KiB stdout cap!
                res = session.take_screenshot()
                self.assertTrue(res["ok"])
                self.assertEqual(res["bytes"], len(sbx.screenshot_bytes))
                self.assertEqual(Path(res["path"]).read_bytes(), sbx.screenshot_bytes)
                self.assertEqual(len(sbx.files.removed), 1)
                self.assertNotIn("image_base64", res)

    def test_overflow_snapshot_over_64kib_reads_from_sandbox_file(self) -> None:
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            with BrowserSession(qr, SessionConfig(output_dir=Path(tmp))) as session:
                sbx = qr.sandboxes[0]
                orig_run = sbx.run_code
                huge_payload = {
                    "ok": True,
                    "observed": {"page_id": 1, "url": sbx.current_url, "title": "Huge"},
                    "snapshot": {"nodes": [], "text": "Z" * 90_000},
                }

                def overflow_run(code: str, timeout_ms: int | None = None) -> dict[str, Any]:
                    if "_qr_dispatch('take_snapshot'" in code:
                        sbx.files.write("/tmp/.qr-browser-resp-1.json", json.dumps(huge_payload))
                        return {"stdout": json.dumps({"_overflow_path": "/tmp/.qr-browser-resp-1.json"}), "error": None}
                    return orig_run(code, timeout_ms=timeout_ms)

                sbx.run_code = overflow_run  # type: ignore[method-assign]
                snap = session.take_snapshot(verbose=True)
                self.assertTrue(snap["ok"])
                self.assertEqual(len(snap["snapshot"]["text"]), 90_000)
                self.assertIn("/tmp/.qr-browser-resp-1.json", sbx.files.removed)

    def test_browser_identity_preflight_records_ok_and_warns_on_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            qr = FakeQRClient()
            with BrowserSession(qr, SessionConfig(output_dir=Path(tmp))) as s_ok:
                self.assertEqual(s_ok.ledger.browser_identity["status"], "ok")  # type: ignore[index]
                self.assertEqual(len(s_ok.ledger.entries), 0)

            class MismatchQR(FakeQRClient):
                def create(self, **kwargs: Any) -> FakeSandbox:
                    sbx = super().create(**kwargs)
                    sbx.identity_report = {
                        "configured": True,
                        "consistent": False,
                        "presents": {"mode": "chrome", "timezone": "Europe/Berlin", "locale": "de-DE", "screen": "1440x900", "signed": False},
                        "leaves": {"via": "region", "region": "iad", "country": None},
                        "expected": {"timezone": "America/New_York", "locale": "en-US"},
                        "notes": ["Its time zone is Europe/Berlin but its traffic leaves from America/New_York."],
                    }
                    return sbx

            logs: list[str] = []
            with BrowserSession(MismatchQR(), SessionConfig(output_dir=Path(tmp)), log=logs.append) as s_bad:
                self.assertEqual(s_bad.ledger.browser_identity["status"], "mismatch")  # type: ignore[index]
                self.assertEqual(len(s_bad.ledger.entries), 1)
                self.assertEqual(s_bad.ledger.entries[0].action, "browser_identity")
                self.assertEqual(s_bad.ledger.entries[0].status, "warning")
                self.assertTrue(any("WARNING: browser identity mismatch" in m for m in logs))

    def test_starts_browser_agent_template_without_auto_under_and_destroys_on_exit(self) -> None:
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SessionConfig(
                allow_domains=("shop.example.com",),
                browser_login="acme-shop",
                browser_mode="chrome",
                budget=parse_budget_usd("15", merchants=["shop.example.com"]),
                card=CardConfig(secret_name="privacy", card_token="card_tok_1"),
                expose_live=True,
                output_dir=Path(tmp),
                task_id="buy-1",
            )
            with BrowserSession(qr, cfg) as session:
                sbx = qr.sandboxes[0]
                self.assertEqual(sbx.create_kwargs["template"], "browser-agent")
                self.assertEqual(sbx.create_kwargs["browser_login"], "acme-shop")
                self.assertEqual(sbx.create_kwargs["egress"], {"mode": "allowlist", "allow": ["shop.example.com"]})
                self.assertFalse(any("playwright install" in c for c in sbx.exec_calls))
                # $15 budget applied without auto_under_cents (API keys cannot self-approve).
                self.assertEqual(sbx.budget_calls[0]["limit_cents"], 1500)
                self.assertNotIn("auto_under_cents", sbx.budget_calls[0])
                self.assertEqual(session.live_url, "https://s.quietrobot.dev/live-9300")
                # Boot uses 90s timeout.
                self.assertEqual(sbx.run_code_calls[0][1], 90_000)
            self.assertTrue(qr.sandboxes[0].destroyed)

    def test_three_step_funded_checkout_duplicate_tabs_cancel_and_partial_fill(self) -> None:
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SessionConfig(
                allow_domains=("shop.example.com",),
                budget=parse_budget_usd("15", merchants=["shop.example.com"]),
                card=CardConfig(secret_name="privacy", card_token="card_tok_abc"),
                output_dir=Path(tmp),
            )
            with BrowserSession(qr, cfg) as session:
                sbx = qr.sandboxes[0]
                # evaluate_script disabled for entire session when a card is configured.
                self.assertTrue(session.evaluate_script("() => 1")["blocked"])
                # Raw PAN in fill / fill_form refused.
                self.assertTrue(session.fill("e1", "4242 4242 4242 4242")["blocked"])
                self.assertTrue(session.fill_form([{"uid": "e1", "value": "4242424242424242"}])["blocked"])

                # Step 1: Request purchase extends timeout and captures live file screenshot.
                req = session.request_purchase(
                    items=[{"name": "USB-C Cable", "quantity": 1, "priceCents": 1299}],
                    total_cents=1499,
                    merchant="Example Shop",
                    note="Cable under $15",
                )
                self.assertTrue(req["ok"])
                self.assertIn(3600, sbx.timeout_updates)
                self.assertIsNotNone(sbx.purchase_calls[0]["screenshot"])

                # Duplicate tab on same host must block fill_card.
                sbx.extra_pages = [{"page_id": 2, "url": "https://shop.example.com/other", "title": "Other"}]
                dup = session.fill_approved_card("pur_123")
                self.assertTrue(dup["blocked"])
                self.assertEqual(len(sbx.card_fills), 0)
                sbx.extra_pages = []

                # Host mismatch blocks fill_card and never wipes snapshot uids (uses observe, not take_snapshot).
                sbx.current_url = "https://phishing.example.net/checkout"
                wrong_host = session.fill_approved_card("pur_123")
                self.assertTrue(wrong_host["blocked"])
                self.assertFalse(any("_qr_dispatch('take_snapshot'" in c for c, _ in sbx.run_code_calls))

                # Cancel unused approval releases budget; cannot cancel unknown id.
                self.assertTrue(session.cancel_purchase("pur_unknown")["blocked"])
                cancelled = session.cancel_purchase("pur_123")
                self.assertTrue(cancelled["ok"])
                self.assertEqual(sbx.cancelled_purchases, ["pur_123"])

                # Re-approve on shop.example.com and test partial-fill error locks out retry on submit=True.
                sbx.current_url = "https://shop.example.com/checkout"
                req2 = session.request_purchase(
                    items=[{"name": "USB-C Cable", "quantity": 1, "priceCents": 1299}],
                    total_cents=1499,
                )
                self.assertTrue(req2["ok"])
                orig_fill = sbx.fill_card

                def partial_boom(*_a: Any, **_kw: Any) -> dict[str, Any]:
                    err = RuntimeError("agent timeout after typing")
                    setattr(err, "code", "agent_error")
                    raise err

                sbx.fill_card = partial_boom  # type: ignore[method-assign]
                failed_no_submit = session.fill_approved_card("pur_123", submit=False)
                self.assertFalse(failed_no_submit["ok"])
                # Uncertain fill even with submit=False must block cancel_purchase so budget cannot be released.
                cancel_blocked = session.cancel_purchase("pur_123")
                self.assertFalse(cancel_blocked["ok"])
                self.assertTrue(cancel_blocked["blocked"])

                failed_submit = session.fill_approved_card("pur_123", submit=True)
                self.assertFalse(failed_submit["ok"])
                # Retrying after uncertain submit must be blocked.
                sbx.fill_card = orig_fill  # type: ignore[method-assign]
                retry_blocked = session.fill_approved_card("pur_123", submit=True)
                self.assertTrue(retry_blocked["blocked"])

                # Step 3: Receipt with mismatch flags warning in ledger and response.
                sbx.next_receipt_mismatch = "Approved $14.99 but receipt says $16.99"
                rec = session.record_receipt("pur_123", total_cents=1699, order_id="ORD-99", last4="4242")
                self.assertTrue(rec["ok"])
                self.assertIn("warning", rec)
                self.assertEqual(session.ledger.entries[-1].status, "warning")

    def test_pending_purchase_timeout_auto_cancels_and_failed_screenshot_blocks_purchase(self) -> None:
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SessionConfig(
                allow_domains=("shop.example.com",),
                budget=parse_budget_usd("15", merchants=["shop.example.com"]),
                output_dir=Path(tmp),
            )
            with BrowserSession(qr, cfg) as session:
                sbx = qr.sandboxes[0]
                sbx.next_purchase_status = "pending"
                res = session.request_purchase(
                    items=[{"name": "Cable", "quantity": 1}],
                    total_cents=1000,
                )
                self.assertFalse(res["ok"])
                self.assertEqual(sbx.cancelled_purchases, ["pur_123"])

                # Failed screenshot must fail closed (never submit purchase without live capture).
                sbx.screenshot_bytes = b""
                blocked = session.request_purchase(
                    items=[{"name": "Cable", "quantity": 1}],
                    total_cents=1000,
                )
                self.assertTrue(blocked["blocked"])
                self.assertEqual(len(sbx.purchase_calls), 1)

    def test_humanize_plans_mouse_typing_and_scroll_on_host(self) -> None:
        qr = FakeQRClient()
        planner = HumanInputPlanner(
            seed="unit",
            mouse_path_fn=lambda a, b, seed=None: [(b[0], b[1], 25)],
            typing_plan_fn=lambda text, seed=None, wpm=55: [(ch, 15) for ch in text],
            scroll_plan_fn=lambda dy, seed=None: [(int(dy), 20)],
            seeded_fn=lambda _s: (lambda: 0.5),
        )
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SessionConfig(output_dir=Path(tmp), humanize=True)
            with BrowserSession(qr, cfg, planner=planner) as session:
                sbx = qr.sandboxes[0]
                self.assertTrue(session.click("e1")["ok"])
                self.assertTrue(session.fill("e2", "hello")["ok"])
                self.assertTrue(session.scroll(300)["ok"])
                calls = [c for c, _ in sbx.run_code_calls]
                self.assertTrue(any("_qr_dispatch('locate'" in c for c in calls))
                self.assertTrue(any("mouse_plan" in c for c in calls))
                self.assertTrue(any("typing_plan" in c for c in calls))
                self.assertTrue(any("_qr_dispatch('scroll'" in c for c in calls))

    def test_stage_file_normalizes_local_spaces_and_blocks_traversal(self) -> None:
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            spaced = Path(tmp) / "My Resume.pdf"
            spaced.write_bytes(b"%PDF-1.7 sample")
            with BrowserSession(qr, SessionConfig(output_dir=Path(tmp))) as session:
                staged = session.stage_file(spaced)
                self.assertEqual(staged, "My_Resume.pdf")
                self.assertTrue(session.upload_file("e4", "My_Resume.pdf")["ok"])
                self.assertTrue(session.upload_file("e4", "../../etc/passwd")["blocked"])

    def test_kernel_timeout_destroys_sandbox_and_caps_error_length(self) -> None:
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            with BrowserSession(qr, SessionConfig(output_dir=Path(tmp))) as session:
                sbx = qr.sandboxes[0]

                def hung_code(_code: str, timeout_ms: int | None = None) -> dict[str, Any]:
                    # Exact shape returned when the sandbox exec deadline trips:
                    # status="completed", timedOut=True, error.value="completed".
                    return {
                        "stdout": "",
                        "error": {"name": "KernelError", "value": "completed", "traceback": ""},
                        "execution": {"status": "completed", "timedOut": True},
                    }

                sbx.run_code = hung_code  # type: ignore[method-assign]
                res = session.take_snapshot()
                self.assertFalse(res["ok"])
                self.assertIn("timed out", res["error"].lower())
                self.assertTrue(sbx.destroyed)
                self.assertLessEqual(len(res["error"]), 600)
                # Only one ledger entry for the failed action (no double recording from _call).
                self.assertEqual(len(session.ledger.entries), 1)

    def test_playwright_timeout_keeps_sandbox_alive_for_receipt(self) -> None:
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SessionConfig(
                allow_domains=("shop.example.com",),
                budget=parse_budget_usd("15", merchants=["shop.example.com"]),
                card=CardConfig(secret_name="privacy", card_token="card_tok_15"),
                output_dir=Path(tmp),
            )
            with BrowserSession(qr, cfg) as session:
                sbx = qr.sandboxes[0]
                req = session.request_purchase(
                    items=[{"name": "Cable", "quantity": 1, "priceCents": 1200}],
                    total_cents=1200,
                )
                self.assertTrue(req["ok"])
                self.assertTrue(session.fill_approved_card("pur_123")["ok"])

                orig_run_code = sbx.run_code

                def wait_for_timeout(code: str, timeout_ms: int | None = None) -> dict[str, Any]:
                    if "_qr_dispatch('wait_for'" in code:
                        return {
                            "stdout": json.dumps(
                                {
                                    "ok": False,
                                    "error": "TimeoutError: Locator.wait_for: Timeout 10000ms exceeded.",
                                    "observed": {
                                        "page_id": 1,
                                        "isolated_context": None,
                                        "url": sbx.current_url,
                                        "title": sbx.current_title,
                                        "warm_cdp": True,
                                    },
                                }
                            ),
                            "error": None,
                            "execution": {"status": "completed", "timedOut": False},
                        }
                    return orig_run_code(code, timeout_ms=timeout_ms)

                sbx.run_code = wait_for_timeout  # type: ignore[method-assign]
                waited = session.wait_for(["Order placed"], timeout_ms=10_000)
                self.assertFalse(waited["ok"])
                self.assertFalse(sbx.destroyed)

                # Even if an uncaught kernel error mentions "Timeout", without timedOut=True
                # the session stays alive so post-checkout receipt recording still succeeds.
                def uncaught_pw_timeout(code: str, timeout_ms: int | None = None) -> dict[str, Any]:
                    if "_qr_dispatch('click'" in code:
                        return {
                            "stdout": "",
                            "error": {"name": "TimeoutError", "value": "Timeout 10000ms exceeded"},
                            "execution": {"status": "completed", "timedOut": False},
                        }
                    return orig_run_code(code, timeout_ms=timeout_ms)

                sbx.run_code = uncaught_pw_timeout  # type: ignore[method-assign]
                clicked = session.click("e9")
                self.assertFalse(clicked["ok"])
                self.assertFalse(sbx.destroyed)

                # Even if a real kernel timeout closes the VM after payment, record_receipt still works
                # against the server-side purchase record so overcharge checks are never lost.
                sbx.run_code = lambda *_a, **_kw: {  # type: ignore[method-assign]
                    "stdout": "",
                    "error": {"name": "KernelError", "value": "completed", "traceback": ""},
                    "execution": {"status": "completed", "timedOut": True},
                }
                hung = session.take_snapshot()
                self.assertFalse(hung["ok"])
                self.assertTrue(sbx.destroyed)
                rec = session.record_receipt("pur_123", total_cents=1200, order_id="ORD-77")
                self.assertTrue(rec["ok"])

    def test_fill_approved_card_fails_closed_when_list_pages_fails(self) -> None:
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SessionConfig(
                allow_domains=("shop.example.com",),
                budget=parse_budget_usd("15", merchants=["shop.example.com"]),
                card=CardConfig(secret_name="privacy", card_token="card_tok_15"),
                output_dir=Path(tmp),
            )
            with BrowserSession(qr, cfg) as session:
                sbx = qr.sandboxes[0]
                self.assertTrue(
                    session.request_purchase(
                        items=[{"name": "Cable", "quantity": 1}],
                        total_cents=1000,
                    )["ok"]
                )
                orig_run_code = sbx.run_code

                def failing_list_pages(code: str, timeout_ms: int | None = None) -> dict[str, Any]:
                    if "_qr_dispatch('list_pages'" in code:
                        return {"stdout": json.dumps({"ok": False, "error": "cdp error"}), "error": None}
                    return orig_run_code(code, timeout_ms=timeout_ms)

                sbx.run_code = failing_list_pages  # type: ignore[method-assign]
                blocked = session.fill_approved_card("pur_123")
                self.assertFalse(blocked["ok"])
                self.assertTrue(blocked["blocked"])
                self.assertEqual(sbx.card_fills, [])

    def test_humanized_ten_field_fill_form_scales_exec_timeout(self) -> None:
        qr = FakeQRClient()
        planner = HumanInputPlanner(
            seed="long-form",
            mouse_path_fn=lambda a, b, seed=None: [(b[0], b[1], 600)],
            typing_plan_fn=lambda text, seed=None, wpm=55: [(ch, 250) for ch in text],
            scroll_plan_fn=lambda dy, seed=None: [(int(dy), 50)],
            seeded_fn=lambda _s: (lambda: 0.5),
        )
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SessionConfig(output_dir=Path(tmp), humanize=True)
            with BrowserSession(qr, cfg, planner=planner) as session:
                sbx = qr.sandboxes[0]
                fields = [{"uid": f"e{i}", "value": "A" * 24} for i in range(1, 11)]
                res = session.fill_form(fields)
                self.assertTrue(res["ok"])
                fill_calls = [(c, t) for c, t in sbx.run_code_calls if "_qr_dispatch('fill_form'" in c]
                self.assertEqual(len(fill_calls), 1)
                self.assertIsNotNone(fill_calls[0][1])
                # 10 fields * (600ms mouse + 24*250ms typing) = 66,000ms planned -> +30,000ms buffer = 96,000ms
                self.assertGreaterEqual(fill_calls[0][1], 90_000)

    def test_ask_for_help_sanitizes_invalid_and_oversized_urls(self) -> None:
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            with BrowserSession(qr, SessionConfig(output_dir=Path(tmp))) as session:
                sbx = qr.sandboxes[0]
                for bad_url in (
                    "about:blank",
                    "chrome-error://chromewebdata/",
                    "https://idp.example.com/sso?SAMLRequest=" + ("A" * 2400),
                ):
                    sbx.current_url = bad_url
                    session._call("observe")
                    res = session.ask_for_help(reason="sign_in", message="Please sign in")
                    self.assertTrue(res["ok"])
                    self.assertIsNone(sbx.help_calls[-1]["url"])

                sbx.current_url = "https://shop.example.com/login"
                session._call("observe")
                res = session.ask_for_help(reason="captcha", message="Solve CAPTCHA")
                self.assertTrue(res["ok"])
                self.assertEqual(sbx.help_calls[-1]["url"], "https://shop.example.com/login")

    def test_close_suppresses_destroy_error_and_preserves_subagent_answer(self) -> None:
        class FailingDestroyClient(FakeQRClient):
            def create(self, **kwargs: Any) -> FakeSandbox:
                sbx = super().create(**kwargs)

                def boom() -> None:
                    raise RuntimeError("502 bad gateway")

                sbx.destroy = boom  # type: ignore[method-assign]
                return sbx

        with tempfile.TemporaryDirectory() as tmp:
            res = run_browser_task(
                BrowserTask("t1", "Finish checkout", output_dir=Path(tmp)),
                qr_client=FailingDestroyClient(),
                anthropic_client=None,
                runner_fn=lambda *_a: types.SimpleNamespace(
                    stop_reason="end_turn",
                    content=[types.SimpleNamespace(type="text", text="order ORD-1 placed")],
                ),
                wrap_tool=lambda fn: fn,
            )
            self.assertEqual(res.answer, "order ORD-1 placed")
            self.assertIsNone(res.error)

    def _exec_runtime_controller(self, fake_browser: Any) -> dict[str, Any]:
        """Executes RUNTIME_BOOTSTRAP_CODE against a fake Playwright module to test controller logic directly."""
        ns: dict[str, Any] = {"_QR_BOOT_ALLOW_UNMANAGED": False, "_QR_BOOT_HAS_SAVED_LOGIN": False}
        fake_pw_mod = types.ModuleType("playwright.sync_api")

        class _FakePW:
            class _Chromium:
                @staticmethod
                def connect_over_cdp(_url: str, timeout: int = 8000) -> Any:
                    return fake_browser

            chromium = _Chromium()

            @staticmethod
            def stop() -> None:
                pass

        fake_pw_mod.sync_playwright = lambda: types.SimpleNamespace(start=lambda: _FakePW())  # type: ignore[attr-defined]
        fake_pkg = types.ModuleType("playwright")
        fake_pkg.sync_api = fake_pw_mod  # type: ignore[attr-defined]
        prev_pkg = sys.modules.get("playwright")
        prev_mod = sys.modules.get("playwright.sync_api")
        sys.modules["playwright"] = fake_pkg
        sys.modules["playwright.sync_api"] = fake_pw_mod
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                exec(compile(RUNTIME_BOOTSTRAP_CODE, "runtime_script.py", "exec"), ns)
        finally:
            if prev_pkg is None:
                sys.modules.pop("playwright", None)
            else:
                sys.modules["playwright"] = prev_pkg
            if prev_mod is None:
                sys.modules.pop("playwright.sync_api", None)
            else:
                sys.modules["playwright.sync_api"] = prev_mod
        return ns

    def test_controller_dispatch_catches_errors_syncs_isolated_popups_and_handles_dialogs(self) -> None:
        class FakeDialog:
            def __init__(self, dtype: str, message: str = "Leave?") -> None:
                self.type = dtype
                self.message = message
                self.default_value = ""
                self.actions: list[tuple[str, str | None]] = []

            def accept(self, prompt: str | None = None) -> None:
                self.actions.append(("accept", prompt))

            def dismiss(self) -> None:
                self.actions.append(("dismiss", None))

        class FakePage:
            def __init__(self, url: str, title: str = "Page") -> None:
                self.url = url
                self._title = title
                self._closed = False
                self.handlers: dict[str, Any] = {}

            def is_closed(self) -> bool:
                return self._closed

            def title(self) -> str:
                return self._title

            def on(self, event: str, fn: Any) -> None:
                self.handlers[event] = fn

            def get_by_text(self, _text: str, exact: bool = False) -> Any:
                class _SlowLoc:
                    first = None

                    def wait_for(self, **_kw: Any) -> None:
                        raise TimeoutError("Locator.wait_for: Timeout 10000ms exceeded.")

                loc = _SlowLoc()
                loc.first = loc
                return loc

        class FakeContext:
            def __init__(self, pages: list[FakePage] | None = None) -> None:
                self.pages: list[FakePage] = list(pages or [])

            def new_page(self) -> FakePage:
                p = FakePage("https://shop.example.com/checkout")
                self.pages.append(p)
                return p

        class FakeBrowser:
            def __init__(self) -> None:
                self.default_ctx = FakeContext([FakePage("https://shop.example.com/home", "Home")])
                self.contexts: list[FakeContext] = [self.default_ctx]

            def is_connected(self) -> bool:
                return True

            def new_context(self, **_kw: Any) -> FakeContext:
                ctx = FakeContext()
                self.contexts.append(ctx)
                return ctx

        browser = FakeBrowser()
        ns = self._exec_runtime_controller(browser)
        dispatch = ns["_qr_dispatch"]

        # 1. Isolated context popup opened by the site is synced by list_pages.
        created = dispatch("new_page", {"isolated_context": "checkout", "include_snapshot": False})
        self.assertTrue(created["ok"])
        iso_ctx = ns["_QR_ISOLATED_CTXS"]["checkout"]
        popup = FakePage("https://shop.example.com/checkout?popup=1", "Popup")
        iso_ctx.pages.append(popup)
        listed = dispatch("list_pages", {})
        self.assertTrue(listed["ok"])
        urls = [p["url"] for p in listed["pages"]]
        self.assertIn("https://shop.example.com/checkout?popup=1", urls)
        popup_entry = [p for p in listed["pages"] if p["url"] == popup.url][0]
        self.assertEqual(popup_entry["isolated_context"], "checkout")

        # 2. Playwright TimeoutError inside wait_for is caught by _qr_dispatch (returns ok=False, never raises).
        timed = dispatch("wait_for", {"texts": ["Order confirmed"], "timeout_ms": 1000})
        self.assertFalse(timed["ok"])
        self.assertIn("TimeoutError", timed["error"])
        self.assertIn("observed", timed)

        # 3. Unarmed beforeunload dialog accepts by default; alert dismisses; armed dismiss overrides beforeunload.
        on_dialog = iso_ctx.pages[0].handlers["dialog"]
        d_leave = FakeDialog("beforeunload")
        on_dialog(d_leave)
        self.assertEqual(d_leave.actions, [("accept", None)])
        d_alert = FakeDialog("alert", "Hi")
        on_dialog(d_alert)
        self.assertEqual(d_alert.actions, [("dismiss", None)])
        dispatch("handle_dialog", {"action": "dismiss", "page_id": created["observed"]["page_id"]})
        d_leave_armed = FakeDialog("beforeunload")
        on_dialog(d_leave_armed)
        self.assertEqual(d_leave_armed.actions, [("dismiss", None)])

    def test_cjk_overflow_stays_under_64k_stdout_envelope(self) -> None:
        class FakeBrowser:
            def __init__(self) -> None:
                self.contexts = [types.SimpleNamespace(pages=[])]

            def is_connected(self) -> bool:
                return True

        ns = self._exec_runtime_controller(FakeBrowser())
        emit = ns["_qr_emit"]
        # 22,261 Japanese chars expand 6x when ASCII-escaped inside the kernel JSON envelope.
        cjk_payload = {
            "ok": True,
            "snapshot": {"nodes": [], "text": "日本語テスト" * 3710},
            "observed": {"page_id": 1, "url": "https://jp.example.com", "title": "注文確認"},
        }
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            emit(cjk_payload)
        emitted = buf.getvalue().strip()
        # Simulate the kernel wrapping cell stdout in json.dumps(..., ensure_ascii=True).
        envelope = json.dumps({"stdout": emitted}, ensure_ascii=True)
        self.assertLess(len(envelope.encode("utf-8")), _STDOUT_LIMIT)
        parsed = json.loads(emitted)
        self.assertIn("_overflow_path", parsed)
        overflow_path = Path(parsed["_overflow_path"])
        try:
            restored = json.loads(overflow_path.read_text(encoding="utf-8"))
            self.assertEqual(restored["snapshot"]["text"], cjk_payload["snapshot"]["text"])
        finally:
            overflow_path.unlink(missing_ok=True)

    def test_snapshot_js_masks_cvv_variants_and_exposes_hidden_file_input(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        ns: dict[str, Any] = {}
        start = RUNTIME_BOOTSTRAP_CODE.index("_QR_SNAPSHOT_JS = r'''")
        end = RUNTIME_BOOTSTRAP_CODE.index("\n'''", start) + 4
        exec(RUNTIME_BOOTSTRAP_CODE[start:end], ns)
        js_src = ns["_QR_SNAPSHOT_JS"]
        probe = f"""
const fn = {js_src};
function makeEl(tag, attrs, visible) {{
  const map = Object.assign({{}}, attrs);
  return {{
    tagName: tag.toUpperCase(),
    id: map.id || '',
    value: map.value || '',
    disabled: !!map.disabled,
    href: map.href || '',
    innerText: map.text || '',
    textContent: map.text || '',
    getAttribute(k) {{ return Object.prototype.hasOwnProperty.call(map, k) ? map[k] : null; }},
    setAttribute(k, v) {{ map[k] = String(v); }},
    removeAttribute(k) {{ delete map[k]; }},
    getBoundingClientRect() {{ return visible ? {{ width: 100, height: 30 }} : {{ width: 0, height: 0 }}; }},
    getRootNode() {{ return document; }},
    closest() {{ return null; }},
    matches() {{ return true; }},
    _visible: visible,
  }};
}}
const els = [
  makeEl('input', {{ name: 'card_cvc', type: 'text', value: '987' }}, true),
  makeEl('input', {{ id: 'cvv2', type: 'text', value: '123' }}, true),
  makeEl('input', {{ name: 'securityCode', type: 'text', value: '456' }}, true),
  makeEl('input', {{ name: 'cardNumber', type: 'text', value: '4111' }}, true),
  makeEl('input', {{ name: 'discard_note', type: 'text', value: 'keep me' }}, true),
  makeEl('input', {{ name: 'resume', type: 'file' }}, false),
];
global.window = {{
  getComputedStyle(el) {{
    return el._visible ? {{ display: 'block', visibility: 'visible', opacity: '1' }} : {{ display: 'none', visibility: 'hidden', opacity: '0' }};
  }},
}};
global.CSS = {{ escape: (s) => s }};
global.document = {{
  activeElement: null,
  body: {{ innerText: '' }},
  querySelectorAll(sel) {{ return sel === '[data-qr-uid]' ? [] : els; }},
  querySelector() {{ return null; }},
  getElementById() {{ return null; }},
}};
const out = fn({{ verbose: false, maxNodes: 50 }});
console.log(JSON.stringify(out.nodes));
"""
        proc = subprocess.run([node, "-e", probe], capture_output=True, text=True, check=True)
        nodes = json.loads(proc.stdout)
        self.assertEqual(len(nodes), 6)
        # First 4 sensitive fields must be masked; discard_note stays intact; hidden file input is present with hidden=True.
        self.assertEqual([n.get("value") for n in nodes[:4]], ["***", "***", "***", "***"])
        self.assertEqual(nodes[4].get("value"), "keep me")
        self.assertEqual(nodes[5].get("inputType"), "file")
        self.assertTrue(nodes[5].get("hidden"))

    def test_select_option_matches_label_directly_and_fill_form_scales_by_field_count(self) -> None:
        class FakeBrowser:
            def __init__(self) -> None:
                self.contexts = [types.SimpleNamespace(pages=[])]

            def is_connected(self) -> bool:
                return True

        ns = self._exec_runtime_controller(FakeBrowser())
        apply_field = ns["_qr_apply_field_value"]
        selected_calls: list[dict[str, Any]] = []

        class FakeSelectLocator:
            def evaluate(self, script: str, arg: Any = None) -> Any:
                if "tagName" in script:
                    return "select"
                # Simulate matching visible label "California" at index 1 (value="CA").
                self.assertEqual_val = arg
                return 1

            def select_option(self, **kwargs: Any) -> None:
                selected_calls.append(kwargs)

        apply_field(1, None, FakeSelectLocator(), "California")
        self.assertEqual(selected_calls, [{"index": 1, "timeout": 10000}])

        # Even without --humanize, a 6-field fill_form scales timeout_ms past 45s.
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            with BrowserSession(qr, SessionConfig(output_dir=Path(tmp), humanize=False)) as session:
                sbx = qr.sandboxes[0]
                res = session.fill_form([{"uid": f"e{i}", "value": f"v{i}"} for i in range(1, 7)])
                self.assertTrue(res["ok"])
                fill_calls = [(c, t) for c, t in sbx.run_code_calls if "_qr_dispatch('fill_form'" in c]
                self.assertEqual(len(fill_calls), 1)
                self.assertGreaterEqual(fill_calls[0][1] or 0, 72_000)

    def test_lone_surrogates_in_emit_and_snapshot_slice_produce_valid_utf8(self) -> None:
        class FakeBrowser:
            def __init__(self) -> None:
                self.contexts = [types.SimpleNamespace(pages=[])]

            def is_connected(self) -> bool:
                return True

        ns = self._exec_runtime_controller(FakeBrowser())
        emit = ns["_qr_emit"]

        # 1. Small inline payload with lone UTF-16 surrogate must scrub cleanly (no lone surrogate in JSON).
        buf_small = io.StringIO()
        with contextlib.redirect_stdout(buf_small):
            emit({"ok": True, "text": "hello \ud83d world"})
        small_parsed = json.loads(buf_small.getvalue().strip())
        small_parsed["text"].encode("utf-8")  # must not raise UnicodeEncodeError
        self.assertFalse(any(0xD800 <= ord(c) <= 0xDFFF for c in small_parsed["text"]))
        self.assertIn("?", small_parsed["text"])

        # 2. Large (>16k) payload with lone UTF-16 surrogate must spill cleanly without UnicodeEncodeError.
        buf_big = io.StringIO()
        with contextlib.redirect_stdout(buf_big):
            emit({"ok": True, "text": ("A" * 17000) + "\ud83d"})
        big_parsed = json.loads(buf_big.getvalue().strip())
        overflow_path = Path(big_parsed["_overflow_path"])
        try:
            restored = json.loads(overflow_path.read_text(encoding="utf-8"))
            restored["text"].encode("utf-8")
            self.assertFalse(any(0xD800 <= ord(c) <= 0xDFFF for c in restored["text"]))
            self.assertTrue(restored["text"].endswith("?"))
        finally:
            overflow_path.unlink(missing_ok=True)

        # 3. JS safeSlice truncating across a 4-byte emoji at char 120 yields well-formed UTF-8.
        node = shutil.which("node")
        if node:
            js_ns: dict[str, Any] = {}
            start = RUNTIME_BOOTSTRAP_CODE.index("_QR_SNAPSHOT_JS = r'''")
            end = RUNTIME_BOOTSTRAP_CODE.index("\n'''", start) + 4
            exec(RUNTIME_BOOTSTRAP_CODE[start:end], js_ns)
            probe = f"""
const fn = {js_ns['_QR_SNAPSHOT_JS']};
const nameWithEmojiOnBoundary = 'a'.repeat(119) + '🚀' + 'tail';
const el = {{
  tagName: 'BUTTON', id: '', value: '', disabled: false, href: '',
  innerText: nameWithEmojiOnBoundary, textContent: nameWithEmojiOnBoundary,
  getAttribute() {{ return null; }}, setAttribute() {{}}, removeAttribute() {{}},
  getBoundingClientRect() {{ return {{ width: 50, height: 20 }}; }},
  getRootNode() {{ return document; }}, closest() {{ return null; }}, matches() {{ return true; }},
}};
global.window = {{ getComputedStyle() {{ return {{ display: 'block', visibility: 'visible', opacity: '1' }}; }} }};
global.CSS = {{ escape: (s) => s }};
global.document = {{
  activeElement: null,
  body: {{ innerText: 'b'.repeat(3499) + '🎉' + 'end' }},
  querySelectorAll(sel) {{ return sel === '[data-qr-uid]' ? [] : [el]; }},
  querySelector() {{ return null; }}, getElementById() {{ return null; }},
}};
const out = fn({{ verbose: false, maxNodes: 10 }});
const hasLoneSurrogate = (s) => /[\\uD800-\\uDBFF](?![\\uDC00-\\uDFFF])|(?<![\\uD800-\\uDBFF])[\\uDC00-\\uDFFF]/.test(s);
console.log(JSON.stringify({{
  nameBad: hasLoneSurrogate(out.nodes[0].name),
  textBad: hasLoneSurrogate(out.text),
}}));
"""
            proc = subprocess.run([node, "-e", probe], capture_output=True, text=True, check=True)
            res = json.loads(proc.stdout)
            self.assertFalse(res["nameBad"])
            self.assertFalse(res["textBad"])

    def test_evaluate_script_blocked_after_fill_login_and_ask_for_help_even_on_error(self) -> None:
        # 1. After fill_login (succeeding), evaluate_script is blocked.
        qr1 = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            with BrowserSession(qr1, SessionConfig(output_dir=Path(tmp))) as session:
                self.assertTrue(session.evaluate_script("() => 1")["ok"])
                self.assertTrue(session.fill_login("acme", submit=False)["ok"])
                blocked = session.evaluate_script("() => document.querySelector('input[type=password]').value")
                self.assertFalse(blocked["ok"])
                self.assertTrue(blocked["blocked"])

        # 2. After fill_login raises, evaluate_script is still blocked.
        qr2 = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            with BrowserSession(qr2, SessionConfig(output_dir=Path(tmp))) as session:
                sbx = qr2.sandboxes[0]
                sbx.fill_login = lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("partial timeout"))  # type: ignore[method-assign]
                self.assertFalse(session.fill_login("acme")["ok"])
                self.assertTrue(session.evaluate_script("() => 1")["blocked"])

        # 3. After ask_for_help (even without card/budget), evaluate_script is blocked.
        qr3 = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            with BrowserSession(qr3, SessionConfig(output_dir=Path(tmp))) as session:
                self.assertTrue(session.ask_for_help(reason="payment", message="Enter card")["ok"])
                self.assertTrue(session.evaluate_script("() => document.body.innerText")["blocked"])

    def test_request_purchase_resilient_polling_recovers_and_cancels_on_persistent_error(self) -> None:
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SessionConfig(
                allow_domains=("shop.example.com",),
                budget=parse_budget_usd("15", merchants=["shop.example.com"]),
                output_dir=Path(tmp),
            )
            with BrowserSession(qr, cfg) as session:
                sbx = qr.sandboxes[0]
                sbx.next_purchase_status = "pending"
                polls = {"n": 0}

                def flaky_purchase(pid: str, _wait: int = 0) -> dict[str, Any]:
                    polls["n"] += 1
                    if polls["n"] == 1:
                        raise RuntimeError("502 bad gateway")
                    return {"id": pid, "status": "approved", "totalCents": 1000}

                sbx.purchase = flaky_purchase  # type: ignore[attr-defined]
                ok_res = session.request_purchase(
                    items=[{"name": "Cable", "quantity": 1}],
                    total_cents=1000,
                    wait_sec=10,
                )
                self.assertTrue(ok_res["ok"])
                self.assertEqual(polls["n"], 2)
                self.assertEqual(sbx.cancelled_purchases, [])

                # Persistent poll failure must auto-cancel the created pending purchase so budget is not leaked.
                sbx.purchase = lambda _pid, _wait=0: (_ for _ in ()).throw(RuntimeError("503 unavailable"))  # type: ignore[attr-defined]
                err_res = session.request_purchase(
                    items=[{"name": "Cable", "quantity": 1}],
                    total_cents=1000,
                    wait_sec=0.05,
                )
                self.assertFalse(err_res["ok"])
                self.assertEqual(sbx.cancelled_purchases, ["pur_123"])

    def test_console_messages_passes_through_cdp_filter_status(self) -> None:
        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            with BrowserSession(qr, SessionConfig(output_dir=Path(tmp))) as session:
                res = session.list_console_messages()
                self.assertTrue(res["ok"])
                self.assertEqual(res["console_capture"]["status"], "suppressed_by_cdp_filter")
                self.assertFalse(res["console_capture"]["js_errors_observable"])


if __name__ == "__main__":
    unittest.main()
