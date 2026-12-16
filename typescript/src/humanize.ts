// Human-like input for a browser you drive with Playwright, Puppeteer or raw CDP.
//
// Pure planners (mousePath, typingPlan, scrollPlan) say what to do and when; they make
// the same plan for the same seed, so a session behaves like one person all the way
// through. humanize(page) applies them to a Playwright-style page. Off by default:
// nothing here runs unless you call it. It makes automation read less like a script;
// it is not a way around a site's rules, and a site that asks for a person still gets one.

export type Point = { x: number; y: number };
export type TimedPoint = Point & { t: number };

/** A small seeded random generator (mulberry32). The same seed gives the same numbers. */
export function seeded(seed: number | string): () => number {
  let h = 1779033703 ^ String(seed).length;
  for (const ch of String(seed)) {
    h = Math.imul(h ^ ch.charCodeAt(0), 3432918353);
    h = (h << 13) | (h >>> 19);
  }
  let a = h >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export type MouseOptions = {
  seed?: number | string;
  /** Pixels per second at its fastest. Default 900. */
  speed?: number;
  /** Chance of running past the target and coming back. Default 0.25. */
  overshoot?: number;
  /** Hand shake in pixels. Default 1.2. */
  jitter?: number;
};

const ease = (u: number) => (u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2);
const bez = (p0: Point, p1: Point, p2: Point, p3: Point, u: number): Point => {
  const v = 1 - u;
  return {
    x: v * v * v * p0.x + 3 * v * v * u * p1.x + 3 * v * u * u * p2.x + u * u * u * p3.x,
    y: v * v * v * p0.y + 3 * v * v * u * p1.y + 3 * v * u * u * p2.y + u * u * u * p3.y,
  };
};

/** A curved, eased path from one point to another with a little shake. `t` is milliseconds from the start. The last point is exactly `to`. */
export function mousePath(from: Point, to: Point, o: MouseOptions = {}): TimedPoint[] {
  const rnd = seeded(o.seed ?? `${from.x},${from.y}>${to.x},${to.y}`);
  const dist = Math.hypot(to.x - from.x, to.y - from.y);
  if (dist < 1) return [{ ...to, t: 0 }];
  const speed = o.speed ?? 900;
  const jitter = o.jitter ?? 1.2;
  const out: TimedPoint[] = [];
  const legs: [Point, Point][] = [];
  let end = to;
  if (dist > 150 && rnd() < (o.overshoot ?? 0.25)) {
    const k = 1 + (6 + rnd() * 14) / dist;
    end = { x: from.x + (to.x - from.x) * k, y: from.y + (to.y - from.y) * k };
    legs.push([from, end], [end, to]);
  } else legs.push([from, to]);
  let clock = 0;
  for (const [a, b] of legs) {
    const d = Math.hypot(b.x - a.x, b.y - a.y);
    const nx = (b.y - a.y) / (d || 1);
    const ny = -(b.x - a.x) / (d || 1);
    const bend = (rnd() - 0.5) * Math.min(120, d * 0.35);
    const c1 = { x: a.x + (b.x - a.x) * 0.3 + nx * bend, y: a.y + (b.y - a.y) * 0.3 + ny * bend };
    const c2 = { x: a.x + (b.x - a.x) * 0.7 + nx * bend * 0.6, y: a.y + (b.y - a.y) * 0.7 + ny * bend * 0.6 };
    const ms = Math.max(120, (d / speed) * 1000 * (1.4 + rnd() * 0.6)) * (legs.length === 2 && b === to ? 0.4 : 1);
    const steps = Math.max(6, Math.min(60, Math.round(ms / 16)));
    for (let i = 1; i <= steps; i++) {
      const u = ease(i / steps);
      const p = bez(a, c1, c2, b, u);
      const shake = i === steps ? 0 : jitter * Math.sin(Math.PI * (i / steps));
      out.push({ x: p.x + (rnd() - 0.5) * 2 * shake, y: p.y + (rnd() - 0.5) * 2 * shake, t: Math.round(clock + (ms * i) / steps) });
    }
    clock += ms;
  }
  out[out.length - 1] = { ...to, t: out[out.length - 1].t };
  return out;
}

export type TypingOptions = {
  seed?: number | string;
  /** Words per minute. Default 55. */
  wpm?: number;
  /** Chance a letter is mistyped and fixed, 0 to 1. Default 0 (none). */
  typos?: number;
};
export type KeyStep = { key: string; delayMs: number };

const NEAR: Record<string, string> = { a: "s", s: "d", d: "f", f: "g", g: "h", h: "j", j: "k", k: "l", q: "w", w: "e", e: "r", r: "t", t: "y", y: "u", u: "i", i: "o", o: "p", z: "x", x: "c", c: "v", v: "b", b: "n", n: "m" };

/** Keys to press with the wait before each: uneven pace, longer after spaces and punctuation, an occasional hesitation. */
export function typingPlan(text: string, o: TypingOptions = {}): KeyStep[] {
  const rnd = seeded(o.seed ?? text);
  const base = 60000 / ((o.wpm ?? 55) * 5);
  const out: KeyStep[] = [];
  const typos = o.typos ?? 0;
  for (const ch of text) {
    let d = base * (0.55 + rnd() * 0.9);
    if (ch === " ") d *= 1.3;
    if (/[.,;:!?]/.test(ch)) d *= 2 + rnd();
    if (ch === "\n") d *= 3;
    if (rnd() < 0.03) d += 250 + rnd() * 500;
    const lower = ch.toLowerCase();
    if (typos > 0 && NEAR[lower] && rnd() < typos) {
      out.push({ key: ch === lower ? NEAR[lower] : NEAR[lower].toUpperCase(), delayMs: Math.round(d) });
      out.push({ key: "Backspace", delayMs: Math.round(180 + rnd() * 260) });
      d = base * (0.7 + rnd() * 0.5);
    }
    out.push({ key: ch, delayMs: Math.round(d) });
  }
  return out;
}

/** A scroll as small wheel steps with pauses, ending at the exact total. */
export function scrollPlan(deltaY: number, o: { seed?: number | string } = {}): { dy: number; delayMs: number }[] {
  const rnd = seeded(o.seed ?? `scroll${deltaY}`);
  const sign = deltaY < 0 ? -1 : 1;
  let left = Math.abs(Math.round(deltaY));
  const out: { dy: number; delayMs: number }[] = [];
  while (left > 0) {
    const step = Math.min(left, Math.round(60 + rnd() * 90));
    left -= step;
    out.push({ dy: sign * step, delayMs: Math.round(16 + rnd() * 40 + (rnd() < 0.1 ? 150 + rnd() * 250 : 0)) });
  }
  return out;
}

/** What humanize needs from a page: Playwright's shape, so Playwright pages work as they are. */
export interface HumanPage {
  mouse: { move(x: number, y: number): Promise<unknown>; down(): Promise<unknown>; up(): Promise<unknown>; wheel(dx: number, dy: number): Promise<unknown> };
  keyboard: { press(key: string): Promise<unknown>; type(text: string): Promise<unknown> };
  locator(selector: string): { boundingBox(): Promise<{ x: number; y: number; width: number; height: number } | null> };
  waitForTimeout(ms: number): Promise<unknown>;
}

export type Humanizer = {
  move(to: Point): Promise<void>;
  /** Moves to a spot inside the element (never the dead centre), pauses, clicks. */
  click(target: string | Point): Promise<void>;
  /** Clicks the element, then types into it. */
  type(selector: string, text: string, o?: TypingOptions): Promise<void>;
  scroll(deltaY: number): Promise<void>;
};

/** Wraps a Playwright-style page. One seed makes one consistent "person" for the whole session. */
export function humanize(page: HumanPage, o: { seed?: number | string; start?: Point; mouse?: MouseOptions; typing?: TypingOptions } = {}): Humanizer {
  const rnd = seeded(o.seed ?? "person");
  let at: Point = o.start ?? { x: 100 + Math.round(rnd() * 400), y: 100 + Math.round(rnd() * 300) };
  const pause = (ms: number) => page.waitForTimeout(ms);
  const move = async (to: Point) => {
    let last = 0;
    for (const p of mousePath(at, to, { ...o.mouse, seed: `${o.seed ?? "p"}:${Math.round(rnd() * 1e9)}` })) {
      await pause(Math.max(0, p.t - last));
      last = p.t;
      await page.mouse.move(p.x, p.y);
    }
    at = to;
  };
  const point = async (t: string | Point): Promise<Point> => {
    if (typeof t !== "string") return t;
    const box = await page.locator(t).boundingBox();
    if (!box) throw new Error(`humanize: no visible element for ${t}`);
    return { x: box.x + box.width * (0.25 + rnd() * 0.5), y: box.y + box.height * (0.3 + rnd() * 0.4) };
  };
  const click = async (t: string | Point) => {
    await move(await point(t));
    await pause(60 + rnd() * 140);
    await page.mouse.down();
    await pause(40 + rnd() * 80);
    await page.mouse.up();
  };
  return {
    move,
    click,
    async type(selector, text, to) {
      await click(selector);
      await pause(150 + rnd() * 300);
      for (const k of typingPlan(text, { ...o.typing, ...to, seed: `${o.seed ?? "p"}:${text.length}` })) {
        await pause(k.delayMs);
        if (k.key.length === 1) await page.keyboard.type(k.key);
        else await page.keyboard.press(k.key);
      }
    },
    async scroll(deltaY) {
      for (const s of scrollPlan(deltaY, { seed: o.seed })) {
        await page.mouse.wheel(0, s.dy);
        await pause(s.delayMs);
      }
    },
  };
}
