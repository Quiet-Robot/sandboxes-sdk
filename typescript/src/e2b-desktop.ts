/**
 * @e2b/desktop's Sandbox, on our desktop template. Switch with one line:
 *
 *   - import { Sandbox } from "@e2b/desktop";
 *   + import { Sandbox } from "@quietrobot/sandboxes/e2b-desktop";
 *
 *   const desktop = await Sandbox.create();
 *   await desktop.open("https://example.com");
 *   await desktop.leftClick(200, 300);
 *   const png = await desktop.screenshot();
 *   await desktop.stream.start({ requireAuth: true });
 *   console.log(desktop.stream.getUrl({ authKey: desktop.stream.getAuthKey() }));
 *
 * It has everything "@quietrobot/sandboxes/e2b"'s Sandbox has too. The desktop is Fluxbox with Chromium and a
 * terminal, not Xfce with an office suite; add programs with a template of your own based on ours. dpi and display are
 * taken and not used.
 */

import { CommandExitError, type CommandResult, type SandboxOpts as BaseOpts, InvalidArgumentError, SandboxError, Sandbox as BaseSandbox } from "./e2b.js";
import { q } from "./e2b-types.js";
import type { Sandbox as QrSandbox } from "./index.js";

export * from "./e2b.js";

const BUTTONS = { left: 1, middle: 2, right: 3 };

/** E2B's names for keys, and other usual ones, as X calls them. A name of X's own (Return, Page_Up) works as it is. */
const KEYS: Record<string, string> = {
  ...Object.fromEntries(
    [
      ..."Delete Down End Escape Home Insert Left Menu Num_Lock Page_Down Page_Up Pause Print Right Scroll_Lock Tab Up Return KP_Enter".split(" "),
      ..."Control_L Control_R Shift_L Shift_R Alt_L Alt_R Super_L Super_R Meta_L Meta_R Prior Next".split(" "),
      ...Array.from({ length: 24 }, (_, n) => `F${n + 1}`),
    ].map((k) => [k.toLowerCase(), k]),
  ),
  ...Object.fromEntries(["Alt", "Control", "Shift", "Super"].flatMap((k) => [[`${k.toLowerCase()}_left`, `${k}_L`], [`${k.toLowerCase()}_right`, `${k}_R`]])),
  alt: "Alt_L", backspace: "BackSpace", break: "Pause", caps_lock: "Caps_Lock", capslock: "Caps_Lock", cmd: "Super_L", command: "Super_L",
  control: "Control_L", ctl: "Control_L", ctrl: "Control_L", del: "Delete", enter: "Return", esc: "Escape", meta: "Meta_L", option: "Alt_L",
  pagedown: "Page_Down", pageup: "Page_Up", super: "Super_L", win: "Super_L", windows: "Super_L", shift: "Shift_L",
  " ": "space", "+": "plus", "-": "minus", "=": "equal", ".": "period", ",": "comma", "/": "slash", "\\": "backslash", ";": "semicolon",
  "'": "apostrophe", "`": "grave", "[": "bracketleft", "]": "bracketright", "!": "exclam", "?": "question", "@": "at", "#": "numbersign",
};

const keyName = (name: string) => KEYS[name.toLowerCase()] ?? (name.length === 1 ? name.toLowerCase() : name);

/** Browsers a program may ask for by name. The template has Chromium. */
const BROWSERS = ["chromium", "chrome", "firefox", "firefox-esr", "google-chrome", "google-chrome-stable", "chromium-browser"];

// Starts the screen at the size asked for. One that runs at another size (a spare started before it was yours) is
// started again, once the old one has let go of the display.
const startScreen = (size: string) => `size=${size}
now=$(xdpyinfo 2>/dev/null | awk '/dimensions:/ {print $2}')
if [ -n "$now" ] && [ "$now" != "$size" ]; then
  qr-desktop stop >/dev/null
  for i in $(seq 50); do [ -e /tmp/.X0-lock ] || break; sleep 0.1; done
fi
QR_DESKTOP_SIZE=$size qr-desktop start`;

const answers = (port: number) =>
  `for i in $(seq 100); do python3 -c 'import socket; socket.create_connection(("127.0.0.1", ${port}), 1)' 2>/dev/null && exit 0; sleep 0.1; done`;

// Runs the VNC server again with a password, for one window only, or as qr-desktop starts it. Its web page stays up.
// The old server must be gone first: one that still answered would show the desktop with no password.
const startVnc = (password: string, options: string) => `s="$HOME/.local/state/qr-desktop"; mkdir -p "$s"
up() { python3 -c 'import socket; socket.create_connection(("127.0.0.1", 5900), 1)' 2>/dev/null; }
old="$(cat "$s/vnc.pid" 2>/dev/null)"
[ "$(cat "/proc/$old/comm" 2>/dev/null)" = x11vnc ] || old=
[ -z "$old" ] || kill "$old" 2>/dev/null
for i in $(seq 50); do up || break; sleep 0.1; done
if [ -n "$old" ] && up; then kill -9 "$old" 2>/dev/null; sleep 0.2; fi
if up; then echo "The desktop's old stream didn't stop, or another program uses port 5900" >&2; exit 1; fi
${password}
setsid nohup x11vnc -display "$DISPLAY" -localhost -rfbport 5900 -forever -shared -quiet ${options} > "$s/vnc.log" 2>&1 < /dev/null &
echo $! > "$s/vnc.pid"
${answers(5900)}
cat "$s/vnc.log" >&2; exit 1`;

// The server that runs on doesn't get the password in its environment.
const setPassword = `x11vnc -storepasswd "$QR_VNC_PASSWORD" "$s/passwd" >/dev/null 2>&1 || { echo "Couldn't set the stream's password" >&2; exit 1; }
unset QR_VNC_PASSWORD`;

const startWeb = (port: number) => `setsid nohup websockify --web /usr/share/novnc 0.0.0.0:${port} 127.0.0.1:5900 > /tmp/novnc-${port}.log 2>&1 < /dev/null &
${answers(port)}
cat /tmp/novnc-${port}.log >&2; exit 1`;

const hex = (bytes: number) => Array.from(crypto.getRandomValues(new Uint8Array(bytes)), (b) => b.toString(16).padStart(2, "0")).join("");

/** A number for a command line: what a model answers may be a fraction, or not a number at all. */
function int(n: number): number {
  const whole = Math.trunc(Number(n));
  if (!Number.isFinite(whole)) throw new InvalidArgumentError(`Expected a number, not ${n}`);
  return whole;
}

export interface StreamOpts {
  /** The port of the page. 6080 unless given. */
  port?: number;
  /** Accepted and not used: the VNC server's own port is inside the sandbox. */
  vncPort?: number;
  /** Puts a password on the page: getAuthKey(). */
  requireAuth?: boolean;
  /** Shows one window only. */
  windowId?: string;
}

/** The desktop in a browser: desktop.stream. */
export class Stream {
  private port = 6080;
  private password?: string;
  private running = false;

  constructor(private desktop: Sandbox) {}

  /**
   * Makes the desktop's page reachable. Anyone with its address can watch and take part, unless requireAuth is set.
   * A port you made private before stays private: open the page with the share link exposePort() gave.
   */
  async start(opts: StreamOpts = {}): Promise<void> {
    if (this.running) throw new SandboxError("Stream is already running");
    this.password = opts.requireAuth ? hex(4) : undefined; // VNC reads eight characters
    const password = this.password ? setPassword : ":";
    const options = (this.password ? '-rfbauth "$s/passwd"' : "-nopw") + (opts.windowId ? ` -id ${q(String(opts.windowId))}` : "");
    // The password goes beside the command, not in it: your audit log keeps commands.
    await this.desktop.sh(startVnc(password, options), this.password ? { QR_VNC_PASSWORD: this.password } : undefined);
    if (opts.port && opts.port !== this.port) {
      await this.desktop.sh(startWeb(int(opts.port)));
      this.port = int(opts.port);
    }
    await this.desktop.share(this.port);
    this.running = true;
  }

  /** Ends the page for everyone who has it open. */
  async stop(): Promise<void> {
    await this.desktop.sh('kill "$(cat "$HOME/.local/state/qr-desktop/vnc.pid")" 2>/dev/null || true');
    this.running = false;
  }

  /** The password of a stream started with requireAuth. */
  getAuthKey(): string {
    if (!this.password) throw new SandboxError("The stream has no auth key: start it with requireAuth: true");
    return this.password;
  }

  getUrl(opts: { autoConnect?: boolean; viewOnly?: boolean; resize?: "off" | "scale" | "remote"; authKey?: string } = {}): string {
    const { autoConnect = true, viewOnly = false, resize = "scale", authKey } = opts;
    const query = new URLSearchParams();
    if (autoConnect) query.set("autoconnect", "true");
    if (viewOnly) query.set("view_only", "true");
    if (resize) query.set("resize", resize);
    if (authKey) query.set("password", authKey);
    return `https://${this.desktop.getHost(this.port)}/vnc.html${query.size ? `?${query}` : ""}`;
  }
}

export interface SandboxOpts extends BaseOpts {
  /** The screen's width and height: [1024, 768] unless given. */
  resolution?: [number, number];
  /** Accepted and not used. */
  dpi?: number;
  /** Accepted and not used. */
  display?: string;
}

/** A sandbox with a desktop your code can see and use. */
export class Sandbox extends BaseSandbox {
  protected static override readonly defaultTemplate: string | undefined = "desktop";

  readonly stream: Stream;

  constructor(sbx: QrSandbox) {
    super(sbx);
    this.stream = new Stream(this);
  }

  /** Starts a sandbox with its desktop running. */
  static override async create<S extends typeof BaseSandbox>(this: S, opts?: SandboxOpts): Promise<InstanceType<S>>;
  static override async create<S extends typeof BaseSandbox>(this: S, template: string, opts?: SandboxOpts): Promise<InstanceType<S>>;
  static override async create<S extends typeof BaseSandbox>(this: S, a?: string | SandboxOpts, b?: SandboxOpts): Promise<InstanceType<S>> {
    const args = (typeof a === "string" ? [a, b] : [a]) as [string, SandboxOpts?];
    return BaseSandbox.create.apply(this, args) as Promise<InstanceType<S>>;
  }

  protected override async started({ resolution: [width, height] = [1024, 768] }: SandboxOpts): Promise<void> {
    try {
      await this.sh(startScreen(`${int(width)}x${int(height)}`));
    } catch (e) {
      await this.kill().catch(() => {});
      throw e;
    }
  }

  /** @internal */
  async sh(cmd: string, envs?: Record<string, string>): Promise<string> {
    return (await this.commands.run(cmd, { envs })).stdout;
  }

  private async mouse(action: string, x?: number, y?: number): Promise<void> {
    if ((x === undefined) !== (y === undefined)) throw new InvalidArgumentError("Both x and y must be provided together");
    await this.sh(`xdotool ${x !== undefined && y !== undefined ? `mousemove ${int(x)} ${int(y)} ` : ""}${action}`);
  }

  /** The screen, with the pointer, as a PNG. */
  screenshot(format?: "bytes"): Promise<Uint8Array>;
  screenshot(format: "blob"): Promise<Blob>;
  screenshot(format: "stream"): Promise<ReadableStream<Uint8Array>>;
  async screenshot(format: "bytes" | "blob" | "stream" = "bytes"): Promise<Uint8Array | Blob | ReadableStream<Uint8Array>> {
    const path = `/tmp/screenshot-${hex(8)}.png`;
    await this.sh(`scrot --pointer ${path}`);
    try {
      return await this.files.read(path, { format: format as "bytes" });
    } finally {
      await this.files.remove(path).catch(() => {});
    }
  }

  /** At x and y, or where the pointer is. */
  leftClick(x?: number, y?: number): Promise<void> {
    return this.mouse("click --delay 0 1", x, y);
  }

  doubleClick(x?: number, y?: number): Promise<void> {
    return this.mouse("click --repeat 2 --delay 50 1", x, y);
  }

  rightClick(x?: number, y?: number): Promise<void> {
    return this.mouse("click --delay 0 3", x, y);
  }

  middleClick(x?: number, y?: number): Promise<void> {
    return this.mouse("click --delay 0 2", x, y);
  }

  scroll(direction: "up" | "down" = "down", amount = 1): Promise<void> {
    return this.mouse(`click --repeat ${Math.max(1, int(amount))} --delay 10 ${direction === "up" ? 4 : 5}`);
  }

  async moveMouse(x: number, y: number): Promise<void> {
    await this.sh(`xdotool mousemove ${int(x)} ${int(y)}`);
  }

  mousePress(button: keyof typeof BUTTONS = "left"): Promise<void> {
    return this.mouse(`mousedown ${BUTTONS[button]}`);
  }

  mouseRelease(button: keyof typeof BUTTONS = "left"): Promise<void> {
    return this.mouse(`mouseup ${BUTTONS[button]}`);
  }

  async drag([x1, y1]: [number, number], [x2, y2]: [number, number]): Promise<void> {
    // In steps with a pause: a window that is told only of the end takes it for a click.
    const middle = `${int((x1 + x2) / 2)} ${int((y1 + y2) / 2)}`;
    await this.sh(`xdotool mousemove ${int(x1)} ${int(y1)} mousedown 1 sleep 0.05 mousemove ${middle} sleep 0.05 mousemove ${int(x2)} ${int(y2)} sleep 0.05 mouseup 1`);
  }

  async getCursorPosition(): Promise<{ x: number; y: number }> {
    const m = /x:(\d+)\s+y:(\d+)/.exec(await this.sh("xdotool getmouselocation"));
    if (!m) throw new SandboxError("The pointer's position could not be read");
    return { x: Number(m[1]), y: Number(m[2]) };
  }

  async getScreenSize(): Promise<{ width: number; height: number }> {
    const m = /dimensions:\s+(\d+)x(\d+)/.exec(await this.sh("xdpyinfo"));
    if (!m) throw new SandboxError("The screen's size could not be read");
    return { width: Number(m[1]), height: Number(m[2]) };
  }

  /** Types text where the focus is, chunkSize characters at a time, delayInMs apart. */
  async write(text: string, { chunkSize = 25, delayInMs = 75 }: { chunkSize?: number; delayInMs?: number } = {}): Promise<void> {
    const chars = Array.from(text);
    for (let i = 0; i < chars.length; i += chunkSize) {
      await this.sh(`xdotool type --delay ${int(delayInMs)} -- ${q(chars.slice(i, i + chunkSize).join(""))}`);
    }
  }

  /** One key ("enter"), or several together (["ctrl", "c"]). */
  async press(key: string | string[]): Promise<void> {
    // "ctrl+c" and E2B's older "Ctrl-C" are a combination too, "ctrl++" one with the plus key.
    const parts = [key].flat().flatMap((n) => n.match(/[^+-]+|(?:^|(?<=[+-]))[+-]/g) ?? []);
    await this.sh(`xdotool key -- ${q(parts.map(keyName).join("+"))}`);
  }

  async wait(ms: number): Promise<void> {
    await new Promise((r) => setTimeout(r, ms));
  }

  /** Runs cmd until onResult says yes to its answer. false when it hasn't within timeout, in seconds. */
  async waitAndVerify(cmd: string, onResult: (result: CommandResult) => boolean, timeout = 10, interval = 0.5): Promise<boolean> {
    for (const end = Date.now() + timeout * 1000; Date.now() < end; await this.wait(interval * 1000)) {
      const result = await this.commands.run(cmd).catch((e: unknown) => {
        if (e instanceof CommandExitError) return e;
        throw e;
      });
      if (onResult(result)) return true;
    }
    return false;
  }

  /** Opens a web address or a file in Chromium. */
  async open(fileOrUrl: string): Promise<void> {
    await this.sh(/^[a-z][a-z0-9+.-]*:/i.test(fileOrUrl) ? `qr-desktop open ${q(fileOrUrl)}` : `qr-desktop open "file://$(realpath -- ${q(fileOrUrl)})"`);
  }

  /** Starts a program by its command. A browser's name starts Chromium. */
  async launch(application: string, uri?: string): Promise<void> {
    if (BROWSERS.includes(application)) {
      await this.sh(`qr-desktop open ${q(uri || "about:blank")}`);
      return;
    }
    const app = q(application);
    await this.sh(`command -v ${app} >/dev/null || { echo ${app} is not installed >&2; exit 127; }; setsid nohup ${app} ${uri ? q(uri) : ""} >/dev/null 2>&1 < /dev/null &`);
  }

  async getCurrentWindowId(): Promise<string> {
    return (await this.sh("xdotool getwindowfocus")).trim();
  }

  /** The visible windows of a program, by its window class; empty when it has none. */
  async getApplicationWindows(application: string): Promise<string[]> {
    const name = BROWSERS.includes(application) ? "chromium" : application;
    return (await this.sh(`xdotool search --onlyvisible --class ${q(name)} || true`)).split(/\s+/).filter(Boolean);
  }

  async getWindowTitle(windowId: string): Promise<string> {
    return (await this.sh(`xdotool getwindowname ${q(String(windowId))}`)).trim();
  }
}

export default Sandbox;
