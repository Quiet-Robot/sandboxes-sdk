"""Human-like input for a browser you drive with Playwright (sync or async).

The planners (mouse_path, typing_plan, scroll_plan) say what to do and when. The same
seed gives the same plan, so a session behaves like one person all the way through.
Humanizer / AsyncHumanizer apply them to a Playwright page. Off by default: nothing here
runs unless you call it. It makes automation read less like a script; it is not a way
around a site's rules, and a site that asks for a person still gets one.
"""
from __future__ import annotations

import asyncio
import math
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

Point = Tuple[float, float]
Seed = Union[int, str]


def seeded(seed: Seed) -> Callable[[], float]:
    """A small seeded random generator. The same seed gives the same numbers."""
    h = 1779033703 ^ len(str(seed))
    for ch in str(seed):
        h = ((h ^ ord(ch)) * 3432918353) & 0xFFFFFFFF
        h = ((h << 13) | (h >> 19)) & 0xFFFFFFFF
    a = [h]

    def rnd() -> float:
        a[0] = (a[0] + 0x6D2B79F5) & 0xFFFFFFFF
        t = a[0]
        t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
        t ^= (t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296

    return rnd


def _ease(u: float) -> float:
    return 4 * u * u * u if u < 0.5 else 1 - ((-2 * u + 2) ** 3) / 2


def _bez(p0: Point, p1: Point, p2: Point, p3: Point, u: float) -> Point:
    v = 1 - u
    return (
        v**3 * p0[0] + 3 * v * v * u * p1[0] + 3 * v * u * u * p2[0] + u**3 * p3[0],
        v**3 * p0[1] + 3 * v * v * u * p1[1] + 3 * v * u * u * p2[1] + u**3 * p3[1],
    )


def mouse_path(start: Point, to: Point, seed: Optional[Seed] = None, speed: float = 900, overshoot: float = 0.25, jitter: float = 1.2) -> List[Tuple[float, float, int]]:
    """A curved, eased path as (x, y, t_ms) points. The last point is exactly `to`."""
    rnd = seeded(seed if seed is not None else f"{start}>{to}")
    dist = math.hypot(to[0] - start[0], to[1] - start[1])
    if dist < 1:
        return [(to[0], to[1], 0)]
    legs: List[Tuple[Point, Point]] = []
    if dist > 150 and rnd() < overshoot:
        k = 1 + (6 + rnd() * 14) / dist
        end = (start[0] + (to[0] - start[0]) * k, start[1] + (to[1] - start[1]) * k)
        legs = [(start, end), (end, to)]
    else:
        legs = [(start, to)]
    out: List[Tuple[float, float, int]] = []
    clock = 0.0
    for a, b in legs:
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        nx, ny = (b[1] - a[1]) / (d or 1), -(b[0] - a[0]) / (d or 1)
        bend = (rnd() - 0.5) * min(120, d * 0.35)
        c1 = (a[0] + (b[0] - a[0]) * 0.3 + nx * bend, a[1] + (b[1] - a[1]) * 0.3 + ny * bend)
        c2 = (a[0] + (b[0] - a[0]) * 0.7 + nx * bend * 0.6, a[1] + (b[1] - a[1]) * 0.7 + ny * bend * 0.6)
        ms = max(120.0, d / speed * 1000 * (1.4 + rnd() * 0.6)) * (0.4 if len(legs) == 2 and b == to else 1)
        steps = max(6, min(60, round(ms / 16)))
        for i in range(1, steps + 1):
            p = _bez(a, c1, c2, b, _ease(i / steps))
            shake = 0 if i == steps else jitter * math.sin(math.pi * i / steps)
            out.append((p[0] + (rnd() - 0.5) * 2 * shake, p[1] + (rnd() - 0.5) * 2 * shake, round(clock + ms * i / steps)))
        clock += ms
    out[-1] = (to[0], to[1], out[-1][2])
    return out


_NEAR = dict(zip("asdfghjkqwertyuiopzxcvbn", "sdfghjklwertyuiopxcvbnm"))
_NEAR.update({"a": "s", "z": "x"})


def typing_plan(text: str, seed: Optional[Seed] = None, wpm: float = 55, typos: float = 0) -> List[Tuple[str, int]]:
    """(key, wait_ms_before) pairs: uneven pace, longer after spaces and punctuation, an occasional hesitation."""
    rnd = seeded(seed if seed is not None else text)
    base = 60000 / (wpm * 5)
    out: List[Tuple[str, int]] = []
    for ch in text:
        d = base * (0.55 + rnd() * 0.9)
        if ch == " ":
            d *= 1.3
        if ch in ".,;:!?":
            d *= 2 + rnd()
        if ch == "\n":
            d *= 3
        if rnd() < 0.03:
            d += 250 + rnd() * 500
        low = ch.lower()
        if typos > 0 and low in _NEAR and rnd() < typos:
            wrong = _NEAR[low]
            out.append((wrong if ch == low else wrong.upper(), round(d)))
            out.append(("Backspace", round(180 + rnd() * 260)))
            d = base * (0.7 + rnd() * 0.5)
        out.append((ch, round(d)))
    return out


def scroll_plan(delta_y: float, seed: Optional[Seed] = None) -> List[Tuple[int, int]]:
    """(dy, wait_ms) wheel steps that add up to exactly delta_y."""
    rnd = seeded(seed if seed is not None else f"scroll{delta_y}")
    sign = -1 if delta_y < 0 else 1
    left = abs(round(delta_y))
    out: List[Tuple[int, int]] = []
    while left > 0:
        step = min(left, round(60 + rnd() * 90))
        left -= step
        out.append((sign * step, round(16 + rnd() * 40 + (150 + rnd() * 250 if rnd() < 0.1 else 0))))
    return out


class _Base:
    def __init__(self, page: Any, seed: Seed = "person", start: Optional[Point] = None, **opts: Any):
        self.page, self.seed, self.opts = page, seed, opts
        self.rnd = seeded(seed)
        self.at: Point = start or (100 + round(self.rnd() * 400), 100 + round(self.rnd() * 300))

    def _path(self, to: Point) -> List[Tuple[float, float, int]]:
        return mouse_path(self.at, to, seed=f"{self.seed}:{round(self.rnd() * 1e9)}", **self.opts.get("mouse", {}))

    def _spot(self, box: Dict[str, float]) -> Point:
        return (box["x"] + box["width"] * (0.25 + self.rnd() * 0.5), box["y"] + box["height"] * (0.3 + self.rnd() * 0.4))


class Humanizer(_Base):
    """Wraps a Playwright sync page."""

    def move(self, to: Point) -> None:
        last = 0
        for x, y, t in self._path(to):
            time.sleep(max(0, t - last) / 1000)
            last = t
            self.page.mouse.move(x, y)
        self.at = to

    def click(self, target: Union[str, Point]) -> None:
        if isinstance(target, str):
            box = self.page.locator(target).bounding_box()
            if not box:
                raise RuntimeError(f"humanize: no visible element for {target}")
            target = self._spot(box)
        self.move(target)
        time.sleep((60 + self.rnd() * 140) / 1000)
        self.page.mouse.down()
        time.sleep((40 + self.rnd() * 80) / 1000)
        self.page.mouse.up()

    def type(self, selector: str, text: str, wpm: float = 55, typos: float = 0) -> None:
        self.click(selector)
        time.sleep((150 + self.rnd() * 300) / 1000)
        for key, wait in typing_plan(text, seed=f"{self.seed}:{len(text)}", wpm=wpm, typos=typos):
            time.sleep(wait / 1000)
            (self.page.keyboard.type if len(key) == 1 else self.page.keyboard.press)(key)

    def scroll(self, delta_y: float) -> None:
        for dy, wait in scroll_plan(delta_y, seed=self.seed):
            self.page.mouse.wheel(0, dy)
            time.sleep(wait / 1000)


class AsyncHumanizer(_Base):
    """Wraps a Playwright async page."""

    async def move(self, to: Point) -> None:
        last = 0
        for x, y, t in self._path(to):
            await asyncio.sleep(max(0, t - last) / 1000)
            last = t
            await self.page.mouse.move(x, y)
        self.at = to

    async def click(self, target: Union[str, Point]) -> None:
        if isinstance(target, str):
            box = await self.page.locator(target).bounding_box()
            if not box:
                raise RuntimeError(f"humanize: no visible element for {target}")
            target = self._spot(box)
        await self.move(target)
        await asyncio.sleep((60 + self.rnd() * 140) / 1000)
        await self.page.mouse.down()
        await asyncio.sleep((40 + self.rnd() * 80) / 1000)
        await self.page.mouse.up()

    async def type(self, selector: str, text: str, wpm: float = 55, typos: float = 0) -> None:
        await self.click(selector)
        await asyncio.sleep((150 + self.rnd() * 300) / 1000)
        for key, wait in typing_plan(text, seed=f"{self.seed}:{len(text)}", wpm=wpm, typos=typos):
            await asyncio.sleep(wait / 1000)
            await (self.page.keyboard.type if len(key) == 1 else self.page.keyboard.press)(key)

    async def scroll(self, delta_y: float) -> None:
        for dy, wait in scroll_plan(delta_y, seed=self.seed):
            await self.page.mouse.wheel(0, dy)
            await asyncio.sleep(wait / 1000)


def humanize(page: Any, seed: Seed = "person", **opts: Any) -> Humanizer:
    """A Humanizer for a Playwright sync page. One seed is one consistent "person" for the whole session."""
    return Humanizer(page, seed, **opts)
