"""Host-side humanized input planner using quietrobot_sandboxes.humanize.

Plans curved pointer trajectories, uneven keystroke timings, and stepped wheel
scrolls on the host and serializes them into plain JSON arrays that the
in-sandbox Playwright controller executes without requiring quietrobot-sandboxes
inside the microVM.
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

MAX_PLAN_TOTAL_MS = 15_000
MAX_HUMANIZED_TEXT_LEN = 400


class HumanizeUnavailableError(RuntimeError):
    """Raised when --humanize is requested without quietrobot_sandboxes.humanize."""


def _clamp_delays(steps: list[list[Any]], delay_index: int, budget_ms: int = MAX_PLAN_TOTAL_MS) -> list[list[Any]]:
    """Caps cumulative delay across a step sequence so one action never stalls the session."""
    total = sum(max(0, int(step[delay_index])) for step in steps)
    if total <= budget_ms or total <= 0:
        return steps
    scale = budget_ms / float(total)
    out: list[list[Any]] = []
    for step in steps:
        row = list(step)
        row[delay_index] = max(0, int(round(max(0, int(row[delay_index])) * scale)))
        out.append(row)
    return out


class HumanInputPlanner:
    """Converts SDK humanize planners into JSON-serializable step sequences."""

    def __init__(
        self,
        seed: str = "person",
        *,
        mouse_path_fn: Callable[..., Sequence[tuple[float, float, int]]] | None = None,
        typing_plan_fn: Callable[..., Sequence[tuple[str, int]]] | None = None,
        scroll_plan_fn: Callable[..., Sequence[tuple[int, int]]] | None = None,
        seeded_fn: Callable[[str], Callable[[], float]] | None = None,
    ) -> None:
        if mouse_path_fn is None or typing_plan_fn is None or scroll_plan_fn is None or seeded_fn is None:
            try:
                from quietrobot_sandboxes.humanize import mouse_path, scroll_plan, seeded, typing_plan
            except ImportError as exc:
                raise HumanizeUnavailableError(
                    "--humanize requires quietrobot_sandboxes.humanize "
                    "(install the latest quietrobot-sandboxes package or `pip install -e ../../python`)."
                ) from exc
            mouse_path_fn = mouse_path_fn or mouse_path
            typing_plan_fn = typing_plan_fn or typing_plan
            scroll_plan_fn = scroll_plan_fn or scroll_plan
            seeded_fn = seeded_fn or seeded

        self._seed = seed
        self._mouse_path = mouse_path_fn
        self._typing_plan = typing_plan_fn
        self._scroll_plan = scroll_plan_fn
        self._rnd = seeded_fn(seed)
        self._seq = 0

    def _next_seed(self, tag: str) -> str:
        self._seq += 1
        return f"{self._seed}:{tag}:{self._seq}"

    def plan_mouse(
        self,
        start: Sequence[float],
        box: dict[str, Any],
    ) -> tuple[list[list[Any]], dict[str, float]]:
        """Returns (mouse_plan [[x, y, dt_ms], ...], relative_position {x, y}) for a bounding box."""
        bx = float(box["x"])
        by = float(box["y"])
        bw = max(1.0, float(box["width"]))
        bh = max(1.0, float(box["height"]))
        rel_x = round(bw * (0.25 + self._rnd() * 0.5), 1)
        rel_y = round(bh * (0.3 + self._rnd() * 0.4), 1)
        target = (bx + rel_x, by + rel_y)
        origin = (float(start[0]), float(start[1]))
        raw = self._mouse_path(origin, target, seed=self._next_seed("mouse"))
        # mouse_path returns cumulative t_ms timestamps; convert to per-step wait deltas.
        steps: list[list[Any]] = []
        last_t = 0
        for x, y, t_ms in raw:
            dt = max(0, int(t_ms) - last_t)
            last_t = int(t_ms)
            steps.append([round(float(x), 1), round(float(y), 1), dt])
        return _clamp_delays(steps, 2), {"x": rel_x, "y": rel_y}

    def plan_typing(self, text: str, *, wpm: float = 55.0) -> list[list[Any]]:
        """Returns typing steps [["type"|"press", key, wait_ms], ...]."""
        raw = self._typing_plan(text, seed=self._next_seed("type"), wpm=wpm)
        steps: list[list[Any]] = [
            ["press" if len(key) > 1 else "type", key, max(0, int(wait_ms))]
            for key, wait_ms in raw
        ]
        return _clamp_delays(steps, 2)

    def plan_scroll(self, delta_y: float) -> list[list[int]]:
        """Returns wheel steps [[dy, wait_ms], ...] summing to delta_y."""
        raw = self._scroll_plan(delta_y, seed=self._next_seed("scroll"))
        steps: list[list[Any]] = [[int(dy), max(0, int(wait_ms))] for dy, wait_ms in raw]
        return [[int(dy), int(ms)] for dy, ms in _clamp_delays(steps, 1)]
