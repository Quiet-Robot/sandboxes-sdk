"""e2b_desktop's Sandbox, on our desktop template. Switch with one line:

    - from e2b_desktop import Sandbox
    + from quietrobot_sandboxes.e2b_desktop import Sandbox

    desktop = Sandbox.create()
    desktop.open("https://example.com")
    desktop.left_click(200, 300)
    png = desktop.screenshot()
    desktop.stream.start(require_auth=True)
    print(desktop.stream.get_url(auth_key=desktop.stream.get_auth_key()))

It has everything quietrobot_sandboxes.e2b's Sandbox has too. The desktop is Fluxbox with Chromium and a terminal,
not Xfce with an office suite; add programs with a template of your own based on ours. dpi and display are taken
and not used.
"""

from __future__ import annotations

import re
import secrets
import shlex
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union
from urllib.parse import urlencode

from .client import Sandbox as _QrSandbox
from .e2b import *  # noqa: F403 (its __all__)
from .e2b import Sandbox as _Sandbox
from .e2b import SandboxException, __all__  # noqa: F401
from ._e2b_types import InvalidArgumentException

_BUTTONS = {"left": 1, "middle": 2, "right": 3}

#: E2B's names for keys, and other usual ones, as X calls them. A name of X's own (Return, Page_Up) works as it is.
_KEYS = {
    "alt": "Alt_L", "backspace": "BackSpace", "break": "Pause", "caps_lock": "Caps_Lock", "capslock": "Caps_Lock", "cmd": "Super_L",
    "command": "Super_L", "control": "Control_L", "ctl": "Control_L", "ctrl": "Control_L", "del": "Delete", "enter": "Return",
    "esc": "Escape", "meta": "Meta_L", "option": "Alt_L", "pagedown": "Page_Down", "pageup": "Page_Up", "super": "Super_L",
    "win": "Super_L", "windows": "Super_L", "shift": "Shift_L",
    " ": "space", "+": "plus", "-": "minus", "=": "equal", ".": "period", ",": "comma", "/": "slash", "\\": "backslash", ";": "semicolon",
    "'": "apostrophe", "`": "grave", "[": "bracketleft", "]": "bracketright", "!": "exclam", "?": "question", "@": "at", "#": "numbersign",
    **{f"{k}_{side}": f"{x}_{side[0].upper()}" for k, x in (("alt", "Alt"), ("control", "Control"), ("shift", "Shift"), ("super", "Super")) for side in ("left", "right")},
    **{
        k.lower(): k
        for k in ("Delete", "Down", "End", "Escape", "Home", "Insert", "Left", "Menu", "Num_Lock", "Page_Down", "Page_Up", "Pause", "Print",
                  "Right", "Scroll_Lock", "Tab", "Up", "Return", "KP_Enter", "Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R",
                  "Super_L", "Super_R", "Meta_L", "Meta_R", "Prior", "Next", *(f"F{n}" for n in range(1, 25)))
    },
}  # fmt: skip


def _key(name: str) -> str:
    return _KEYS.get(name.lower(), name.lower() if len(name) == 1 else name)


#: Browsers a program may ask for by name. The template has Chromium.
_BROWSERS = ("chrome", "firefox", "firefox-esr", "google-chrome", "google-chrome-stable", "chromium-browser")

# Starts the screen at the size asked for. One that runs at another size (a spare started before it was yours) is
# started again, once the old one has let go of the display.
_START = """size={size}
now=$(xdpyinfo 2>/dev/null | awk '/dimensions:/ {{print $2}}')
if [ -n "$now" ] && [ "$now" != "$size" ]; then
  qr-desktop stop >/dev/null
  for i in $(seq 50); do [ -e /tmp/.X0-lock ] || break; sleep 0.1; done
fi
QR_DESKTOP_SIZE=$size qr-desktop start"""

# Runs the VNC server again with a password, for one window only, or as qr-desktop starts it. Its web page stays up.
# The old server must be gone first: one that still answered would show the desktop with no password.
_VNC = """s="$HOME/.local/state/qr-desktop"; mkdir -p "$s"
up() {{ python3 -c 'import socket; socket.create_connection(("127.0.0.1", 5900), 1)' 2>/dev/null; }}
old="$(cat "$s/vnc.pid" 2>/dev/null)"
[ "$(cat "/proc/$old/comm" 2>/dev/null)" = x11vnc ] || old=
[ -z "$old" ] || kill "$old" 2>/dev/null
for i in $(seq 50); do up || break; sleep 0.1; done
if [ -n "$old" ] && up; then kill -9 "$old" 2>/dev/null; sleep 0.2; fi
if up; then echo "The desktop's old stream didn't stop, or another program uses port 5900" >&2; exit 1; fi
{password}
setsid nohup x11vnc -display "$DISPLAY" -localhost -rfbport 5900 -forever -shared -quiet {options} > "$s/vnc.log" 2>&1 < /dev/null &
echo $! > "$s/vnc.pid"
for i in $(seq 100); do python3 -c 'import socket; socket.create_connection(("127.0.0.1", 5900), 1)' 2>/dev/null && exit 0; sleep 0.1; done
cat "$s/vnc.log" >&2; exit 1"""

# The server that runs on doesn't get the password in its environment.
_VNC_PASSWORD = """x11vnc -storepasswd "$QR_VNC_PASSWORD" "$s/passwd" >/dev/null 2>&1 || { echo "Couldn't set the stream's password" >&2; exit 1; }
unset QR_VNC_PASSWORD"""

_WEB = """setsid nohup websockify --web /usr/share/novnc 0.0.0.0:{port} 127.0.0.1:5900 > /tmp/novnc-{port}.log 2>&1 < /dev/null &
for i in $(seq 100); do python3 -c 'import socket; socket.create_connection(("127.0.0.1", {port}), 1)' 2>/dev/null && exit 0; sleep 0.1; done
cat /tmp/novnc-{port}.log >&2; exit 1"""


class Stream:
    """The desktop in a browser: desktop.stream."""

    def __init__(self, desktop: "Sandbox"):
        self._desktop = desktop
        self._port = 6080
        self._password: Optional[str] = None
        self._running = False

    def start(self, vnc_port: Optional[int] = None, port: Optional[int] = None, require_auth: bool = False, window_id: Optional[str] = None) -> None:
        """Makes the desktop's page reachable: anyone with its address can watch and take part, so pass
        require_auth=True to put a password on it. window_id shows one window only. A port you made private before
        stays private: open the page with the share link expose_port() gave."""
        if self._running:
            raise SandboxException("Stream is already running")
        self._password = secrets.token_hex(4) if require_auth else None  # VNC reads eight characters
        password = _VNC_PASSWORD if require_auth else ":"
        options = '-rfbauth "$s/passwd"' if require_auth else "-nopw"
        if window_id:
            options += f" -id {shlex.quote(str(window_id))}"
        # The password goes beside the command, not in it: your audit log keeps commands.
        self._desktop._sh(_VNC.format(password=password, options=options), {"QR_VNC_PASSWORD": self._password} if self._password else None)
        if port and port != self._port:
            self._desktop._sh(_WEB.format(port=int(port)))
            self._port = int(port)
        self._desktop.get_host(self._port)
        self._running = True

    def stop(self) -> None:
        """Ends the page for everyone who has it open."""
        self._desktop._sh('kill "$(cat "$HOME/.local/state/qr-desktop/vnc.pid")" 2>/dev/null || true')
        self._running = False

    def get_auth_key(self) -> str:
        """The password of a stream started with require_auth."""
        if not self._password:
            raise SandboxException("The stream has no auth key: start it with require_auth=True")
        return self._password

    def get_url(self, auto_connect: bool = True, view_only: bool = False, resize: Optional[str] = "scale", auth_key: Optional[str] = None) -> str:
        query = {}
        if auto_connect:
            query["autoconnect"] = "true"
        if view_only:
            query["view_only"] = "true"
        if resize:
            query["resize"] = resize
        if auth_key:
            query["password"] = auth_key
        return f"https://{self._desktop.get_host(self._port)}/vnc.html" + (f"?{urlencode(query)}" if query else "")


class Sandbox(_Sandbox):
    """A sandbox with a desktop your code can see and use."""

    default_template = "desktop"

    def __init__(
        self,
        template: Optional[str] = None,
        timeout: Optional[int] = None,
        metadata: Optional[Dict[str, str]] = None,
        envs: Optional[Dict[str, str]] = None,
        resolution: Optional[Tuple[int, int]] = None,
        dpi: Optional[int] = None,
        display: Optional[str] = None,
        _sandbox: Optional[_QrSandbox] = None,
        **opts: Any,
    ):
        """resolution is the screen's width and height: (1024, 768) unless given."""
        super().__init__(template, timeout, metadata, envs, _sandbox=_sandbox, **opts)
        self.stream = Stream(self)
        if _sandbox is None:
            width, height = resolution or (1024, 768)
            try:
                self._sh(_START.format(size=f"{int(width)}x{int(height)}"))
            except Exception:
                self.kill()
                raise

    @classmethod
    def create(cls, template: Optional[str] = None, resolution: Optional[Tuple[int, int]] = None, dpi: Optional[int] = None,
               display: Optional[str] = None, timeout: Optional[int] = None, metadata: Optional[Dict[str, str]] = None,
               envs: Optional[Dict[str, str]] = None, **opts: Any) -> "Sandbox":  # fmt: skip
        """Starts a sandbox with its desktop running. See the constructor."""
        return cls(template, timeout, metadata, envs, resolution, dpi, display, **opts)

    def _sh(self, cmd: str, envs: Optional[Dict[str, str]] = None) -> str:
        return self.commands.run(cmd, envs=envs).stdout  # type: ignore[union-attr]

    def _mouse(self, action: str, x: Optional[int] = None, y: Optional[int] = None) -> None:
        if (x is None) != (y is None):
            raise InvalidArgumentException("Both x and y must be provided together")
        move = f"mousemove {int(x)} {int(y)} " if x is not None and y is not None else ""
        self._sh(f"xdotool {move}{action}")

    def screenshot(self, format: str = "bytes") -> Union[bytearray, Iterator[bytes]]:
        """The screen, with the pointer, as a PNG. format: "bytes" or "stream"."""
        path = f"/tmp/screenshot-{secrets.token_hex(8)}.png"
        self._sh(f"scrot --pointer {path}")
        try:
            return self.files.read(path, format=format)  # type: ignore[return-value]
        finally:
            self.files.remove(path)

    def left_click(self, x: Optional[int] = None, y: Optional[int] = None) -> None:
        """At x and y, or where the pointer is."""
        self._mouse("click --delay 0 1", x, y)

    def double_click(self, x: Optional[int] = None, y: Optional[int] = None) -> None:
        self._mouse("click --repeat 2 --delay 50 1", x, y)

    def right_click(self, x: Optional[int] = None, y: Optional[int] = None) -> None:
        self._mouse("click --delay 0 3", x, y)

    def middle_click(self, x: Optional[int] = None, y: Optional[int] = None) -> None:
        self._mouse("click --delay 0 2", x, y)

    def scroll(self, direction: str = "down", amount: int = 1) -> None:
        """direction: "up" or "down"."""
        self._mouse(f"click --repeat {max(1, int(amount))} --delay 10 {4 if direction == 'up' else 5}")

    def move_mouse(self, x: int, y: int) -> None:
        self._sh(f"xdotool mousemove {int(x)} {int(y)}")

    def mouse_press(self, button: str = "left") -> None:
        self._sh(f"xdotool mousedown {_BUTTONS[button]}")

    def mouse_release(self, button: str = "left") -> None:
        self._sh(f"xdotool mouseup {_BUTTONS[button]}")

    def drag(self, fr: Tuple[int, int], to: Tuple[int, int]) -> None:
        # In steps with a pause: a window that is told only of the end takes it for a click.
        x, y = (fr[0] + to[0]) // 2, (fr[1] + to[1]) // 2
        self._sh(f"xdotool mousemove {int(fr[0])} {int(fr[1])} mousedown 1 sleep 0.05 mousemove {int(x)} {int(y)} sleep 0.05 mousemove {int(to[0])} {int(to[1])} sleep 0.05 mouseup 1")

    def get_cursor_position(self) -> Tuple[int, int]:
        m = re.search(r"x:(\d+)\s+y:(\d+)", self._sh("xdotool getmouselocation"))
        if not m:
            raise SandboxException("The pointer's position could not be read")
        return int(m.group(1)), int(m.group(2))

    def get_screen_size(self) -> Tuple[int, int]:
        m = re.search(r"dimensions:\s+(\d+)x(\d+)", self._sh("xdpyinfo"))
        if not m:
            raise SandboxException("The screen's size could not be read")
        return int(m.group(1)), int(m.group(2))

    def write(self, text: str, *, chunk_size: int = 25, delay_in_ms: int = 75) -> None:
        """Types text where the focus is, chunk_size characters at a time, delay_in_ms apart."""
        for i in range(0, len(text), chunk_size):
            self._sh(f"xdotool type --delay {int(delay_in_ms)} -- {shlex.quote(text[i : i + chunk_size])}")

    def press(self, key: Union[str, List[str]]) -> None:
        """One key ("enter"), or several together (["ctrl", "c"])."""
        names = [key] if isinstance(key, str) else key
        # "ctrl+c" and E2B's older "Ctrl-C" are a combination too, "ctrl++" one with the plus key.
        parts = [p for n in names for p in re.findall(r"[^+-]+|(?:^|(?<=[+-]))[+-]", n)]
        self._sh(f"xdotool key -- {shlex.quote('+'.join(_key(p) for p in parts))}")

    def wait(self, ms: int) -> None:
        self._sh(f"sleep {ms / 1000}")

    def open(self, file_or_url: str) -> None:
        """Opens a web address or a file in Chromium."""
        target = file_or_url if re.match(r"[a-z][a-z0-9+.-]*:", file_or_url, re.I) else None
        self._sh(f"qr-desktop open {shlex.quote(target)}" if target else f'qr-desktop open "file://$(realpath -- {shlex.quote(file_or_url)})"')

    def launch(self, application: str, uri: Optional[str] = None) -> None:
        """Starts a program by its command. A browser's name starts Chromium."""
        if application in _BROWSERS or application == "chromium":
            self._sh("qr-desktop open " + shlex.quote(uri or "about:blank"))
            return
        app = shlex.quote(application)
        self._sh(f"command -v {app} >/dev/null || {{ echo {app} is not installed >&2; exit 127; }}; setsid nohup {app} {shlex.quote(uri) if uri else ''} >/dev/null 2>&1 < /dev/null &")

    def get_current_window_id(self) -> str:
        return self._sh("xdotool getwindowfocus").strip()

    def get_application_windows(self, application: str) -> List[str]:
        """The visible windows of a program, by its window class; empty when it has none."""
        name = "chromium" if application in _BROWSERS else application
        return self._sh(f"xdotool search --onlyvisible --class {shlex.quote(name)} || true").split()

    def get_window_title(self, window_id: str) -> str:
        return self._sh(f"xdotool getwindowname {shlex.quote(str(window_id))}").strip()
