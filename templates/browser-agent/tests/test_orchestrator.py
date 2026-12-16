from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent import build_parser, build_tasks_from_args  # noqa: E402
from orchestrator import BrowserTask, run_parallel_tasks  # noqa: E402
from policy import PolicyError  # noqa: E402
from tests.test_session import FakeQRClient  # noqa: E402


class OrchestratorTest(unittest.TestCase):
    def test_parallel_fan_out_isolates_failures_and_destroys_all_sandboxes(self) -> None:
        qr = FakeQRClient()

        def fake_runner(_client: Any, task: BrowserTask, tools: list[Any], prompt: str) -> Any:
            tool_map = {fn.__name__: fn for fn in tools}
            # Exercise actual DevTools-style tool invocations through the bound session.
            nav_json = tool_map["new_page"](url="https://shop.example.com/search", isolated_context=task.task_id)
            nav = json.loads(nav_json)
            assert nav["ok"] is True
            assert task.prompt in prompt
            if task.task_id == "market-2":
                raise RuntimeError("simulated worker crash")
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=f"Result for {task.task_id}")],
            )

        with tempfile.TemporaryDirectory() as tmp:
            tasks = [
                BrowserTask(task_id="market-1", prompt="Check site 1", allow_domains=("shop.example.com",), output_dir=Path(tmp)),
                BrowserTask(task_id="market-2", prompt="Check site 2", allow_domains=("shop.example.com",), output_dir=Path(tmp)),
                BrowserTask(task_id="market-3", prompt="Check site 3", allow_domains=("shop.example.com",), output_dir=Path(tmp)),
            ]
            results = run_parallel_tasks(
                tasks,
                qr_client=qr,
                anthropic_client=object(),
                max_concurrency=3,
                runner_fn=fake_runner,
                wrap_tool=lambda fn: fn,
            )

        self.assertEqual([r.task_id for r in results], ["market-1", "market-2", "market-3"])
        self.assertEqual(results[0].answer, "Result for market-1")
        self.assertIsNone(results[0].error)
        self.assertEqual(results[0].ledger["origins"], ["https://shop.example.com"])

        self.assertIsNotNone(results[1].error)
        self.assertIn("simulated worker crash", results[1].error or "")
        # Pre-crash host-observed steps MUST still be preserved in the failed worker's ledger.
        self.assertEqual(results[1].ledger["origins"], ["https://shop.example.com"])
        self.assertGreaterEqual(results[1].ledger["steps"], 1)

        self.assertEqual(results[2].answer, "Result for market-3")
        self.assertIsNone(results[2].error)

        # Every single microVM must be destroyed, including the one whose worker crashed.
        self.assertEqual(len(qr.sandboxes), 3)
        self.assertTrue(all(sbx.destroyed for sbx in qr.sandboxes))

    def test_cli_parses_single_budget_task_doppler_card_and_identity_flags(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "--allow",
                "shop.example.com",
                "--budget-usd",
                "15",
                "--merchant",
                "shop.example.com",
                "--other-merchants",
                "block",
                "--timezone",
                "America/New_York",
                "--locale",
                "en-US",
                "--screen",
                "1440x900",
                "--humanize",
                "Buy one cable under $15",
            ]
        )
        tasks = build_tasks_from_args(
            args,
            {"QR_CARD_SECRET": "privacy", "QR_CARD_TOKEN": "tok_xyz"},
        )
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].allow_domains, ("shop.example.com",))
        self.assertIsNotNone(tasks[0].budget)
        assert tasks[0].budget is not None
        self.assertEqual(tasks[0].budget.limit_cents, 1500)
        self.assertEqual(tasks[0].budget.other_merchants, "block")
        self.assertIsNotNone(tasks[0].card)
        assert tasks[0].card is not None
        self.assertEqual(tasks[0].card.secret_name, "privacy")
        self.assertEqual(tasks[0].card.card_token, "tok_xyz")
        self.assertEqual(tasks[0].timezone, "America/New_York")
        self.assertEqual(tasks[0].locale, "en-US")
        self.assertEqual(tasks[0].screen, "1440x900")
        self.assertTrue(tasks[0].humanize)
        # Budget automatically turns on Watch live visibility.
        self.assertTrue(tasks[0].expose_live)

    def test_cli_rejects_budget_with_multiple_parallel_tasks(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "--task",
                "Buy item A",
                "--task",
                "Buy item B",
                "--budget-usd",
                "15",
            ]
        )
        with self.assertRaises(PolicyError):
            build_tasks_from_args(args, {})

    def test_conditional_tool_registration_hides_purchase_and_eval_appropriately(self) -> None:
        from policy import CardConfig, parse_budget_usd
        from orchestrator import build_tools
        from session import BrowserSession, SessionConfig

        qr = FakeQRClient()
        with tempfile.TemporaryDirectory() as tmp:
            # No budget, no card -> evaluate_script present, purchase/card tools absent.
            with BrowserSession(qr, SessionConfig(output_dir=Path(tmp))) as s_plain:
                names_plain = {fn.__name__ for fn in build_tools(s_plain, wrap_tool=lambda f: f)}
                self.assertIn("evaluate_script", names_plain)
                self.assertIn("scroll", names_plain)
                self.assertNotIn("request_purchase", names_plain)
                self.assertNotIn("fill_approved_card", names_plain)

            # Budget without card -> purchase tools present, fill_approved_card and evaluate_script omitted.
            cfg_budget_only = SessionConfig(
                output_dir=Path(tmp),
                budget=parse_budget_usd("15"),
            )
            with BrowserSession(qr, cfg_budget_only) as s_budget:
                names_budget = {fn.__name__ for fn in build_tools(s_budget, wrap_tool=lambda f: f)}
                self.assertIn("request_purchase", names_budget)
                self.assertNotIn("fill_approved_card", names_budget)
                self.assertNotIn("evaluate_script", names_budget)

            # Watch live -> evaluate_script omitted.
            cfg_live = SessionConfig(output_dir=Path(tmp), expose_live=True)
            with BrowserSession(qr, cfg_live) as s_live:
                names_live = {fn.__name__ for fn in build_tools(s_live, wrap_tool=lambda f: f)}
                self.assertNotIn("evaluate_script", names_live)

            # Saved login -> evaluate_script omitted.
            cfg_login = SessionConfig(output_dir=Path(tmp), browser_login="acme")
            with BrowserSession(qr, cfg_login) as s_login:
                names_login = {fn.__name__ for fn in build_tools(s_login, wrap_tool=lambda f: f)}
                self.assertNotIn("evaluate_script", names_login)

            # Budget + card -> purchase/cancel/fill_approved_card present, evaluate_script omitted.
            cfg_paid = SessionConfig(
                output_dir=Path(tmp),
                budget=parse_budget_usd("15"),
                card=CardConfig(secret_name="privacy", card_token="tok_1"),
            )
            with BrowserSession(qr, cfg_paid) as s_paid:
                names_paid = {fn.__name__ for fn in build_tools(s_paid, wrap_tool=lambda f: f)}
                self.assertIn("request_purchase", names_paid)
                self.assertIn("cancel_purchase", names_paid)
                self.assertIn("fill_approved_card", names_paid)
                self.assertNotIn("evaluate_script", names_paid)

    def test_cli_rejects_half_configured_card(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["Check example.com"])
        with self.assertRaises(PolicyError):
            build_tasks_from_args(args, {"QR_CARD_SECRET": "privacy"})

    def test_cli_loads_tasks_file(self) -> None:
        parser = build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            tf = Path(tmp) / "tasks.json"
            tf.write_text(
                json.dumps(
                    [
                        {"id": "cars", "prompt": "Find RAV4", "allow_domains": ["cars.com"]},
                        "Find Civic on autotrader.com",
                    ]
                ),
                encoding="utf-8",
            )
            args = parser.parse_args(["--tasks-file", str(tf), "--allow", "autotrader.com"])
            tasks = build_tasks_from_args(args, {})
            self.assertEqual(len(tasks), 2)
            self.assertEqual(tasks[0].task_id, "cars")
            self.assertEqual(tasks[0].allow_domains, ("cars.com",))
            self.assertEqual(tasks[1].allow_domains, ("autotrader.com",))

    def test_cli_rejects_duplicate_task_ids(self) -> None:
        parser = build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            tf = Path(tmp) / "dup.json"
            tf.write_text(
                json.dumps([{"id": "same", "prompt": "One"}, {"id": "same", "prompt": "Two"}]),
                encoding="utf-8",
            )
            args = parser.parse_args(["--tasks-file", str(tf)])
            with self.assertRaises(PolicyError):
                build_tasks_from_args(args, {})

            # Empty per-task allow_domains cannot silently strip global --allow to open egress.
            tf_empty = Path(tmp) / "empty_allow.json"
            tf_empty.write_text(json.dumps([{"id": "t1", "prompt": "Buy", "allow_domains": []}]), encoding="utf-8")
            args_empty = parser.parse_args(["--allow", "shop.example.com", "--tasks-file", str(tf_empty)])
            with self.assertRaises(PolicyError):
                build_tasks_from_args(args_empty, {})

    def test_cli_rejects_traversal_task_id_and_malformed_tasks_file_fields(self) -> None:
        parser = build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            for payload in (
                [{"id": "../../pwn", "prompt": "Bad id"}],
                [{"id": "t1", "prompt": "Bad allow", "allow_domains": "cars.com"}],
                [{"id": "t1", "prompt": "Bad stage", "stage_files": "resume.pdf"}],
                [{"id": "t1", "prompt": "Bad mode", "browser_mode": "invalid"}],
            ):
                tf = Path(tmp) / "bad.json"
                tf.write_text(json.dumps(payload), encoding="utf-8")
                args = parser.parse_args(["--tasks-file", str(tf)])
                with self.assertRaises(PolicyError):
                    build_tasks_from_args(args, {})

            args = parser.parse_args(["--max-concurrency", "0", "Check example.com"])
            with self.assertRaises(PolicyError):
                build_tasks_from_args(args, {})

            args_iter = parser.parse_args(["--max-iterations", "0", "Check example.com"])
            with self.assertRaises(PolicyError):
                build_tasks_from_args(args_iter, {})

            args_iter_ok = parser.parse_args(["--max-iterations", "60", "Check example.com"])
            tasks_iter = build_tasks_from_args(args_iter_ok, {})
            self.assertEqual(tasks_iter[0].max_iterations, 60)

    def test_incomplete_stop_reasons_set_error_and_preserve_partial_answer(self) -> None:
        for reason in ("tool_use", "max_tokens", "refusal", None):
            qr = FakeQRClient()
            with tempfile.TemporaryDirectory() as tmp:
                task = BrowserTask("t1", "Complete checkout", max_iterations=12, output_dir=Path(tmp))
                res = run_parallel_tasks(
                    [task],
                    qr_client=qr,
                    anthropic_client=None,
                    runner_fn=lambda *_a, _r=reason: SimpleNamespace(
                        stop_reason=_r,
                        content=[SimpleNamespace(type="text", text="partial progress")],
                    ),
                    wrap_tool=lambda f: f,
                )[0]
                self.assertEqual(res.stop_reason, reason)
                self.assertEqual(res.answer, "partial progress")
                self.assertIsNotNone(res.error)
                self.assertTrue(any(e["action"] == "task_incomplete" for e in res.ledger["entries"]))


if __name__ == "__main__":
    unittest.main()
