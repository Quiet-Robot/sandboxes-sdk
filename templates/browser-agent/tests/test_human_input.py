from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from human_input import HumanInputPlanner, MAX_PLAN_TOTAL_MS  # noqa: E402


class HumanInputPlannerTest(unittest.TestCase):
    def test_converts_cumulative_mouse_path_to_step_deltas_and_clamps_budget(self) -> None:
        def fake_mouse(start, to, seed=None):
            return [
                (start[0] + 10.0, start[1] + 5.0, 20),
                (to[0] - 2.0, to[1] - 1.0, 55),
                (to[0], to[1], 100),
            ]

        def fake_typing(text, seed=None, wpm=55):
            return [("a", 40), ("Backspace", 120), ("b", 60)]

        def fake_scroll(dy, seed=None):
            return [(100, 30), (100, 50)]

        planner = HumanInputPlanner(
            seed="test-seed",
            mouse_path_fn=fake_mouse,
            typing_plan_fn=fake_typing,
            scroll_plan_fn=fake_scroll,
            seeded_fn=lambda _s: (lambda: 0.5),
        )
        steps, pos = planner.plan_mouse([10, 20], {"x": 100, "y": 200, "width": 80, "height": 40})
        self.assertEqual(pos, {"x": 40.0, "y": 20.0})
        # Cumulative timestamps 20, 55, 100 -> deltas 20, 35, 45.
        self.assertEqual([s[2] for s in steps], [20, 35, 45])
        self.assertEqual((steps[-1][0], steps[-1][1]), (140.0, 220.0))

        typed = planner.plan_typing("ab")
        self.assertEqual(typed, [["type", "a", 40], ["press", "Backspace", 120], ["type", "b", 60]])

        scrolled = planner.plan_scroll(200)
        self.assertEqual(scrolled, [[100, 30], [100, 50]])

    def test_clamps_long_typing_plan_within_max_budget(self) -> None:
        def slow_typing(text, seed=None, wpm=55):
            return [(ch, 5000) for ch in text]

        planner = HumanInputPlanner(
            seed="slow",
            mouse_path_fn=lambda a, b, seed=None: [(b[0], b[1], 10)],
            typing_plan_fn=slow_typing,
            scroll_plan_fn=lambda dy, seed=None: [(int(dy), 10)],
            seeded_fn=lambda _s: (lambda: 0.5),
        )
        typed = planner.plan_typing("abcdef")  # 30,000ms raw -> clamped to <= 15,000ms
        total_ms = sum(step[2] for step in typed)
        self.assertLessEqual(total_ms, MAX_PLAN_TOTAL_MS)
        self.assertGreater(total_ms, 0)

    def test_real_sdk_humanize_integration_when_importable(self) -> None:
        try:
            import quietrobot_sandboxes.humanize  # noqa: F401
        except ImportError:
            self.skipTest("quietrobot_sandboxes.humanize not on sys.path")
        planner = HumanInputPlanner(seed="real-person")
        steps, pos = planner.plan_mouse([100, 100], {"x": 300, "y": 250, "width": 120, "height": 40})
        self.assertGreaterEqual(len(steps), 1)
        self.assertGreaterEqual(pos["x"], 0.0)
        typed = planner.plan_typing("hello world")
        self.assertEqual(len(typed), len("hello world"))
        scrolled = planner.plan_scroll(400)
        self.assertEqual(sum(dy for dy, _ms in scrolled), 400)


if __name__ == "__main__":
    unittest.main()
