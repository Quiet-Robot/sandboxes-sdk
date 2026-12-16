// humanize: the planners are deterministic and land where they should; the wrapper drives a page.
import { test } from "node:test";
import assert from "node:assert/strict";
import { mousePath, typingPlan, scrollPlan, humanize, seeded } from "../dist/index.js";

test("seeded gives the same numbers for the same seed", () => {
  const a = seeded("x"), b = seeded("x"), c = seeded("y");
  assert.deepEqual([a(), a(), a()], [b(), b(), b()]);
  assert.notEqual(seeded("x")(), c());
});

test("mousePath ends exactly on the target, moves forward in time and is curved", () => {
  const from = { x: 10, y: 10 }, to = { x: 800, y: 400 };
  const p = mousePath(from, to, { seed: 1, overshoot: 0 });
  assert.deepEqual({ x: p.at(-1).x, y: p.at(-1).y }, to);
  for (let i = 1; i < p.length; i++) assert.ok(p[i].t >= p[i - 1].t);
  assert.deepEqual(mousePath(from, to, { seed: 1, overshoot: 0 }), p);
  // not a straight line: some point is off the line by more than a few pixels
  const off = Math.max(...p.map((q) => Math.abs((to.y - from.y) * (q.x - from.x) - (to.x - from.x) * (q.y - from.y)) / Math.hypot(to.x - from.x, to.y - from.y)));
  assert.ok(off > 2);
  assert.equal(mousePath(from, from).length, 1);
});

test("mousePath can overshoot a far target and still end on it", () => {
  const to = { x: 900, y: 300 };
  const p = mousePath({ x: 0, y: 0 }, to, { seed: 4, overshoot: 1 });
  assert.ok(Math.max(...p.map((q) => q.x)) > 900);
  assert.deepEqual({ x: p.at(-1).x, y: p.at(-1).y }, to);
});

test("typingPlan types every character in order with uneven waits", () => {
  const text = "Hello, world";
  const plan = typingPlan(text, { seed: 2 });
  assert.equal(plan.map((k) => k.key).join(""), text);
  assert.ok(new Set(plan.map((k) => k.delayMs)).size > 5);
  assert.deepEqual(typingPlan(text, { seed: 2 }), plan);
});

test("typingPlan with typos fixes each one so the text comes out right", () => {
  const text = "the quick brown fox jumps over the lazy dog";
  const plan = typingPlan(text, { seed: 3, typos: 0.3 });
  assert.ok(plan.some((k) => k.key === "Backspace"));
  let out = "";
  for (const k of plan) out = k.key === "Backspace" ? out.slice(0, -1) : out + k.key;
  assert.equal(out, text);
});

test("scrollPlan adds up to the total, either way", () => {
  for (const d of [700, -450, 31]) assert.equal(scrollPlan(d, { seed: 1 }).reduce((s, x) => s + x.dy, 0), d);
  assert.deepEqual(scrollPlan(0), []);
});

test("humanize clicks inside the element and types the text", async () => {
  const log = [];
  let typed = "";
  const page = {
    mouse: { move: async (x, y) => log.push(["move", x, y]), down: async () => log.push(["down"]), up: async () => log.push(["up"]), wheel: async (_x, y) => log.push(["wheel", y]) },
    keyboard: { press: async (k) => log.push(["press", k]), type: async (t) => (typed += t) },
    locator: () => ({ boundingBox: async () => ({ x: 100, y: 200, width: 200, height: 40 }) }),
    waitForTimeout: async () => {},
  };
  const h = humanize(page, { seed: "s" });
  await h.type("#q", "hi there");
  assert.equal(typed, "hi there");
  const [, x, y] = log.filter((l) => l[0] === "move").at(-1);
  assert.ok(x >= 100 && x <= 300 && y >= 200 && y <= 240);
  assert.ok(log.some((l) => l[0] === "down") && log.some((l) => l[0] === "up"));
  await h.scroll(300);
  assert.equal(log.filter((l) => l[0] === "wheel").reduce((s, l) => s + l[1], 0), 300);
});
