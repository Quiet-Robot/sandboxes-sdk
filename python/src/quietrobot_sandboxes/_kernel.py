"""A small persistent Python kernel that runs inside a sandbox.

The SDKs' run_code() / runCode() copies this file into the sandbox once and
then runs each cell with a plain command:

    python3 ~/.qr/kernel.py run <<'QR_CELL'
    ...code...
    QR_CELL

The first call starts a server process that keeps the variables between
cells, so a notebook-style session works the way Jupyter does. The code is in
the command itself, so the sandbox's policy and audit log see every cell.

Each cell answers one JSON line on stdout:
    {"stdout", "stderr", "results": [{"text", "html", "png", "json"}], "error": {"name", "value", "traceback"} | null}

A command's output is kept up to 64 KB, so a longer answer (a chart, a long
print) goes to a file and the line is {"file": path}; the SDK reads it from
there and removes it.

When the command ends before its cell does (its time limit, or a stop), the
cell is interrupted the way Ctrl+C would, and the variables stay. A cell that
ignores that takes the kernel down with it, and the next cell says so.

This file must run on any Python 3.8+, with only the standard library.
"""

import ast
import base64
import contextlib
import fcntl
import glob
import io
import json
import os
import select
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback

DIR = os.path.join(os.path.expanduser("~"), ".qr")
SOCK = os.path.join(DIR, "kernel3.sock")
LOG = os.path.join(DIR, "kernel.log")
# There while a kernel holds variables, with its process id. Found by a kernel
# that is starting, it means the one before ended without being asked to.
PID = os.path.join(DIR, "kernel3.pid")
REPLY = os.path.join(DIR, "reply-")

INLINE_MAX = 60_000  # bytes of an answer printed as it is; under the 64 KB kept of a command's output
STREAM_MAX = 8_000_000  # bytes kept of what one cell prints, per stream, as JSON: up to 12 for one character
CUT_STEP = 65_536  # characters it is cut by
REPLY_MAX = 45_000_000  # bytes of one answer; a file read takes up to 50 MB
REPLY_KEEP = 600  # seconds an answer's file is kept
AGAIN_AFTER = 2  # seconds until a cell that ignored the first interrupt gets another
GIVE_UP_AFTER = 5  # and until the kernel ends with it

LOST = "Python was restarted, so variables from earlier cells are gone.\n"


def _recv_all(conn):
    chunks = []
    while True:
        b = conn.recv(65536)
        if not b:
            break
        chunks.append(b)
    return b"".join(chunks)


def _is_json(value):
    try:
        json.dumps(value, default=repr)
        return True
    except Exception:
        return False


def _rich(value):
    """What a notebook would show for the cell's last expression."""
    out = {"text": repr(value)}
    for attr, key in (("_repr_html_", "html"), ("_repr_png_", "png"), ("_repr_json_", "json")):
        fn = getattr(value, attr, None)
        if callable(fn):
            try:
                v = fn()
            except Exception:
                continue
            if isinstance(v, tuple) and v:
                v = v[0]  # (data, metadata), as IPython allows
            if key == "png" and isinstance(v, bytes):
                v = base64.b64encode(v).decode()
            if v is None or (key != "json" and not isinstance(v, str)):
                continue
            if _is_json(v):
                out[key] = v
    return out


def _message(e):
    try:
        return str(e)
    except BaseException as why:  # the user's __str__ may raise anything too
        return "<its message could not be read: %s>" % type(why).__name__


def _figures():
    """PNGs of any open matplotlib figures, which are then closed."""
    plt = sys.modules.get("matplotlib.pyplot")
    if plt is None:
        return []
    out = []
    for num in plt.get_fignums():
        fig = plt.figure(num)
        buf = io.BytesIO()
        try:
            fig.savefig(buf, format="png", bbox_inches="tight")
            out.append({"text": "<Figure>", "png": base64.b64encode(buf.getvalue()).decode()})
        except Exception:
            pass
    plt.close("all")
    return out


class Kernel:
    def __init__(self, lost=False):
        self.globals = {"__name__": "__main__"}
        self.lost = lost
        self.busy = False  # code of the user's is running, so an interrupt is for it
        self.conn = None  # the client whose cell is running

    def interrupt(self, *_):
        if self.busy:
            raise KeyboardInterrupt

    def run(self, code):
        stdout, stderr = io.StringIO(), io.StringIO()
        results, error = [], None
        if self.lost:
            stderr.write(LOST)
            self.lost = False
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                self.busy = True
                tree = ast.parse(code, "<cell>", "exec")
                last = None
                if tree.body and isinstance(tree.body[-1], ast.Expr):
                    last = ast.Expression(tree.body.pop().value)
                exec(compile(tree, "<cell>", "exec"), self.globals)
                if last is not None:
                    value = eval(compile(last, "<cell>", "eval"), self.globals)
                    if value is not None:
                        self.globals["_"] = value
                        results.append(_rich(value))
                self.busy = False
            except BaseException as e:  # a cell may raise anything, SystemExit included
                self.busy = False
                error = {
                    "name": type(e).__name__,
                    "value": _message(e),
                    "traceback": "".join(traceback.format_exception(type(e), e, e.__traceback__)),
                }
            results.extend(_figures())
        return {"stdout": _cut(stdout), "stderr": _cut(stderr), "results": results, "error": error}


def _cut(stream):
    s = stream.getvalue()
    left = STREAM_MAX
    for at in range(0, len(s), CUT_STEP):
        left -= len(json.dumps(s[at : at + CUT_STEP]))
        if left < 0:
            return s[:at] + "\n[output cut: the cell printed %d characters, %d are kept]\n" % (len(s), at)
    return s


class Done:
    """Set when a cell ends. A pipe carries it too, so that a poll wakes at once."""

    def __init__(self):
        self.event = threading.Event()
        self.r, self.w = os.pipe()

    def set(self):
        if not self.event.is_set():
            self.event.set()
            os.write(self.w, b"1")

    def close(self):
        os.close(self.r)
        os.close(self.w)


def _abandoned(conn, done):
    """Waits until the cell is done (False) or nobody waits for its answer any
    more (True): the command that ran it was ended by its time limit or by a stop."""
    either = select.poll()
    either.register(conn, 0)  # 0: only a full hang-up, not the client's end of input
    either.register(done.r, select.POLLIN)
    either.poll()
    return not done.event.is_set()


def _stop_when_abandoned(conn, done):
    """Interrupts the cell when nobody waits for its answer any more."""
    if not _abandoned(conn, done):
        return
    for wait in (AGAIN_AFTER, GIVE_UP_AFTER - AGAIN_AFTER):
        if done.event.is_set():
            return
        os.kill(os.getpid(), signal.SIGINT)
        if done.event.wait(wait):
            return
    # Code that can't be interrupted. The next cell finds no socket and starts a new kernel; PID stays, so it says so.
    with contextlib.suppress(OSError):
        os.unlink(SOCK)
    os._exit(1)


def _answer(kernel, code):
    """The cell's answer as JSON. Every cell gets one while the kernel lives, whatever its values do."""
    try:
        return json.dumps(kernel.run(code), default=repr).encode()
    except Exception as e:
        why = "The cell ran, but its answer could not be put together: " + _message(e)
        return json.dumps(_failed(type(e).__name__, why)).encode()


def _serve_cell(kernel, conn):
    me = os.getpid()
    done = Done()
    watch = threading.Thread(target=_stop_when_abandoned, args=(conn, done), daemon=True)
    try:
        code = _recv_all(conn).decode("utf-8", "replace")
        kernel.conn = conn
        # A blank line says the cell has started: a client that gets nothing at all may send it again.
        conn.sendall(b"\n")
        watch.start()
        answer = _answer(kernel, code)
        if os.getpid() != me:
            os._exit(0)  # a copy the cell made with os.fork(): the answer is the kernel's to give
        done.set()
        watch.join()
        conn.sendall(answer)
    except Exception:
        traceback.print_exc()
    finally:
        done.set()
        if watch.ident is not None:
            watch.join()
        done.close()
        kernel.conn = None
        # Shut down, not only closed: a process forked by native code may hold the connection, and the client waits for its end.
        with contextlib.suppress(OSError):
            conn.shutdown(socket.SHUT_RDWR)
        conn.close()


def serve():
    os.makedirs(DIR, exist_ok=True)
    os.environ.setdefault("MPLBACKEND", "Agg")
    with contextlib.suppress(FileNotFoundError):
        os.unlink(SOCK)
    kernel = Kernel(lost=os.path.exists(PID))
    # Cells run on the main thread, the only one Python can interrupt.
    signal.signal(signal.SIGINT, kernel.interrupt)
    with open(PID, "w") as f:
        f.write(str(os.getpid()))
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK)
    os.chmod(SOCK, 0o600)
    srv.listen(8)
    # A process a cell forks must not hold the kernel's sockets: with the kernel gone, clients would wait on it for ever.
    os.register_at_fork(after_in_child=lambda: (srv.close(), kernel.conn and kernel.conn.close()))
    while True:
        conn, _ = srv.accept()
        _serve_cell(kernel, conn)


def _connect():
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(SOCK)
    except OSError:
        s.close()
        raise
    return s


def _ensure_server():
    try:
        return _connect()
    except OSError:
        pass
    os.makedirs(DIR, exist_ok=True)
    with open(os.path.join(DIR, "kernel3.lock"), "w") as lock:
        # Two cells at once start one kernel between them.
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return _connect()
        except OSError:
            pass
        with open(LOG, "ab") as log:
            subprocess.Popen(
                [sys.executable, os.path.abspath(__file__), "serve"],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
                close_fds=True,
            )
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                return _connect()
            except OSError:
                time.sleep(0.05)
    raise SystemExit("kernel did not start; see " + LOG)


def _failed(name, value):
    return {"stdout": "", "stderr": "", "results": [], "error": {"name": name, "value": value, "traceback": name + ": " + value}}


def _kernel_pid():
    """The running kernel's process id, or None. The id in the file may have gone to another program since."""
    try:
        with open(PID) as f:
            pid = int(f.read())
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            args = f.read().split(b"\0")
    except (OSError, ValueError):
        return None
    return pid if os.path.abspath(__file__).encode() in args and b"serve" in args else None


def _ask(code):
    """The kernel's answer as bytes, or None when it ended before the cell began."""
    s = _ensure_server()
    try:
        s.sendall(code.encode())
        s.shutdown(socket.SHUT_WR)
        out = _recv_all(s)
    except OSError:
        return None
    finally:
        s.close()
    if not out:
        return None
    if out.strip():
        return out.strip()
    if _kernel_pid():
        return json.dumps(_failed("KernelError", "The cell ended without an answer.")).encode()
    # The kernel ended with the cell. Told here, so the next cell needn't.
    with contextlib.suppress(OSError):
        os.unlink(PID)
    why = "Python ended while this cell ran, most often because the sandbox ran out of memory. Variables from earlier cells are gone; the next cell starts fresh."
    return json.dumps(_failed("KernelDied", why)).encode()


def client(code):
    out = _ask(code)
    if out is None:
        out = _ask(code)
    if out is None:
        out = json.dumps(_failed("KernelDied", "Python could not be started; see " + LOG)).encode()
    failed = json.loads(out).get("error")
    if len(out) > REPLY_MAX:
        why = "The cell's answer is %d MB and at most %d MB can be returned. Save it to a file and download that." % (len(out) // 1_000_000, REPLY_MAX // 1_000_000)
        out = json.dumps(_failed("OutputTooLarge", why)).encode()
        failed = True
    if len(out) > INLINE_MAX:
        out = json.dumps({"file": _save(out)}).encode()
    sys.stdout.write(out.decode() + "\n")
    sys.stdout.flush()
    # A cell that raised exits 1, so the sandbox's audit log counts it as a
    # failed command. The JSON line above still carries the error.
    if failed:
        sys.exit(1)


def _save(out):
    for old in glob.glob(REPLY + "*.json"):
        with contextlib.suppress(OSError):
            if time.time() - os.path.getmtime(old) > REPLY_KEEP:
                os.unlink(old)
    path = "%s%d-%d.json" % (REPLY, os.getpid(), time.time_ns())
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(out)
    return path


def restart():
    """Ends the kernel, whatever it is doing, and the processes its cells started. The next cell starts a new one with no variables."""
    pid = _kernel_pid()
    if pid:
        with contextlib.suppress(OSError):
            os.killpg(pid, signal.SIGKILL)  # it leads its own group: _ensure_server starts it in a new session
    for path in (SOCK, PID):
        with contextlib.suppress(OSError):
            os.unlink(path)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "run"
    if mode == "serve":
        serve()
    elif mode == "restart":
        restart()
    else:
        client(sys.stdin.read())
