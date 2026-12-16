import asyncio
import math
import unittest
from unittest import mock

from quietrobot_sandboxes.humanize import AsyncHumanizer, Humanizer, mouse_path, scroll_plan, seeded, typing_plan


class HumanizeTest(unittest.TestCase):
    def test_seeded_is_repeatable(self):
        a, b = seeded("x"), seeded("x")
        self.assertEqual([a(), a()], [b(), b()])
        self.assertNotEqual(seeded("x")(), seeded("y")())

    def test_mouse_path_ends_on_target_and_is_curved(self):
        start, to = (10, 10), (800, 400)
        p = mouse_path(start, to, seed=1, overshoot=0)
        self.assertEqual((p[-1][0], p[-1][1]), to)
        self.assertTrue(all(p[i][2] >= p[i - 1][2] for i in range(1, len(p))))
        self.assertEqual(p, mouse_path(start, to, seed=1, overshoot=0))
        off = max(abs((to[1] - start[1]) * (x - start[0]) - (to[0] - start[0]) * (y - start[1])) / math.hypot(790, 390) for x, y, _ in p)
        self.assertGreater(off, 2)
        self.assertEqual(len(mouse_path(start, start)), 1)

    def test_overshoot_still_lands(self):
        p = mouse_path((0, 0), (900, 300), seed=4, overshoot=1)
        self.assertGreater(max(x for x, _, _ in p), 900)
        self.assertEqual((p[-1][0], p[-1][1]), (900, 300))

    def test_typing_plan_types_the_text(self):
        plan = typing_plan("Hello, world", seed=2)
        self.assertEqual("".join(k for k, _ in plan), "Hello, world")
        self.assertGreater(len({d for _, d in plan}), 5)

    def test_typos_are_fixed(self):
        text = "the quick brown fox jumps over the lazy dog"
        plan = typing_plan(text, seed=3, typos=0.3)
        self.assertTrue(any(k == "Backspace" for k, _ in plan))
        out = ""
        for k, _ in plan:
            out = out[:-1] if k == "Backspace" else out + k
        self.assertEqual(out, text)

    def test_scroll_adds_up(self):
        for d in (700, -450, 31):
            self.assertEqual(sum(dy for dy, _ in scroll_plan(d, seed=1)), d)
        self.assertEqual(scroll_plan(0), [])


def fake_page(log, typed):
    page = mock.Mock()
    page.mouse.move.side_effect = lambda x, y: log.append(("move", x, y))
    page.mouse.down.side_effect = lambda: log.append(("down",))
    page.mouse.up.side_effect = lambda: log.append(("up",))
    page.mouse.wheel.side_effect = lambda x, y: log.append(("wheel", y))
    page.keyboard.type.side_effect = lambda t: typed.append(t)
    page.locator.return_value.bounding_box.return_value = {"x": 100, "y": 200, "width": 200, "height": 40}
    return page


class AdapterTest(unittest.TestCase):
    def test_sync_click_and_type(self):
        log, typed = [], []
        with mock.patch("time.sleep"):
            h = Humanizer(fake_page(log, typed), seed="s")
            h.type("#q", "hi there")
            h.scroll(300)
        self.assertEqual("".join(typed), "hi there")
        moves = [m for m in log if m[0] == "move"]
        self.assertTrue(100 <= moves[-1][1] <= 300 and 200 <= moves[-1][2] <= 240)
        self.assertEqual(sum(m[1] for m in log if m[0] == "wheel"), 300)

    def test_async_click(self):
        log, typed = [], []
        page = fake_page(log, typed)

        async def run():
            for name in ("move", "down", "up"):
                f = getattr(page.mouse, name)
                se = f.side_effect
                async def w(*a, _se=se):
                    _se(*a)
                f.side_effect = None
                setattr(page.mouse, name, w)
            async def bb():
                return {"x": 100, "y": 200, "width": 200, "height": 40}
            page.locator.return_value.bounding_box = bb
            with mock.patch("asyncio.sleep", new=mock.AsyncMock()):
                await AsyncHumanizer(page, seed="s").click("#b")

        asyncio.run(run())
        self.assertTrue(any(m[0] == "down" for m in log) and any(m[0] == "up" for m in log))


if __name__ == "__main__":
    unittest.main()
