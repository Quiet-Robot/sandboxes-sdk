"""A small persistent Python kernel that runs inside a sandbox.

The SDKs' run_code() / runCode() copies this file into the sandbox once and
then runs each cell with a plain command:

    python3 ~/.qr/kernel.py run <<'QR_CELL'
    ...code...
    QR_CELL

The first call starts a server process that keeps the variables between
cells, so a notebook-style session works the way Jupyter does. The code is in
the command itself, so the sandbox's policy and audit log see every cell.

A cell is Python, plus what notebooks add to it: `!command`, `x = !command`,
%pip and a few other magics, `await` outside a function, display(), and code
indented as a whole.

A cell normally runs in the sandbox's one kernel. `run NAME` runs it in the context
NAME instead: a kernel of its own, with its own variables. A context is made by its
first cell, or by `create NAME [FOLDER]`, which also says where it starts. One whose
name starts with ctx_ was named by the SDK, and has to be created first.

Each cell answers one JSON line on stdout:
    {"stdout", "stderr", "results": [{"text", "html", "png", ..., "main"}], "error": {"name", "value", "traceback"} | null}

"main": true marks the value of the cell's last expression. The other results
were shown with display() or are matplotlib figures.

A command's output is kept up to 64 KB, so a longer answer (a chart, a long
print) goes to a file and the line is {"file": path}; the SDK reads it from
there and removes it.

When the command ends before its cell does (its time limit, or a stop), the
cell is interrupted the way Ctrl+C would, and the variables stay. A cell that
ignores that takes the kernel down with it, and the next cell says so.

This file must run on any Python 3.8+, with only the standard library.
"""

import ast
import asyncio
import base64
import contextlib
import fcntl
import glob
import inspect
import io
import json
import os
import re
import select
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback

DIR = os.path.join(os.path.expanduser("~"), ".qr")
SOCK = os.path.join(DIR, "kernel5.sock")
LOG = os.path.join(DIR, "kernel.log")
# There while a kernel holds variables, with its process id. Found by a kernel
# that is starting, it means the one before ended without being asked to.
PID = os.path.join(DIR, "kernel5.pid")
LOCK = os.path.join(DIR, "kernel5.lock")
CONTEXT = None  # the name of the context these are for; None is the sandbox's own kernel
NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
REPLY = os.path.join(DIR, "reply-")

INLINE_MAX = 60_000  # bytes of an answer printed as it is; under the 64 KB kept of a command's output
STREAM_MAX = 8_000_000  # bytes kept of what one cell prints, per stream, as JSON: up to 12 for one character
CUT_STEP = 65_536  # characters it is cut by
REPLY_MAX = 45_000_000  # bytes of one answer; a file read takes up to 50 MB
REPLY_KEEP = 600  # seconds an answer's file is kept
AGAIN_AFTER = 2  # seconds until a cell that ignored the first interrupt gets another
GIVE_UP_AFTER = 5  # and until the kernel ends with it

# What a value can show itself as, and the key it goes under.
FORMATS = (
    ("_repr_html_", "html"),
    ("_repr_markdown_", "markdown"),
    ("_repr_svg_", "svg"),
    ("_repr_png_", "png"),
    ("_repr_jpeg_", "jpeg"),
    ("_repr_latex_", "latex"),
    ("_repr_json_", "json"),
)
MIMES = {
    "text/plain": "text",
    "text/html": "html",
    "text/markdown": "markdown",
    "image/svg+xml": "svg",
    "image/png": "png",
    "image/jpeg": "jpeg",
    "text/latex": "latex",
    "application/json": "json",
}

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
    bundle = _bundle(value)
    for attr, key in FORMATS:
        fn = getattr(value, attr, None)
        if callable(fn) or key in bundle:
            try:
                v = bundle[key] if key in bundle else fn()
            except Exception:
                continue
            if isinstance(v, tuple) and v:
                v = v[0]  # (data, metadata), as IPython allows
            if key in ("png", "jpeg") and isinstance(v, bytes):
                v = base64.b64encode(v).decode()
            if v is None or (key != "json" and not isinstance(v, str)):
                continue
            if _is_json(v):
                out[key] = v
    return out


def _bundle(value):
    """What _repr_mimebundle_ gives (plotly, altair), by our keys."""
    fn = getattr(value, "_repr_mimebundle_", None)
    if not callable(fn) or isinstance(value, type):
        return {}
    try:
        data = fn()
        if isinstance(data, tuple):
            data = data[0]
        return {MIMES[k]: v for k, v in data.items() if k in MIMES and k != "text/plain"}
    except Exception:
        return {}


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


ASSIGNED = re.compile(r"^(\s*)([^=!%()]+?)\s*=\s*([!%])(?!=)(.*)$", re.S)
IGNORED_MAGICS = ("matplotlib", "load_ext", "reload_ext", "autoreload", "config", "autosave", "precision")


def _parse(code):
    """The cell's syntax tree. Only what isn't Python as it stands is read as a notebook would: the indent
    all of it shares is dropped, and a line that starts with ! or % becomes a call. Valid Python never changes."""
    lines = code.split("\n")
    first = next((line for line in lines if line.strip()), "")
    if first.startswith("%%"):
        at = lines.index(first)
        lines = lines[:at] + ["__qr_cell_magic__(%r, %r)" % (first[2:].strip(), "\n".join(lines[at + 1 :]))]
    dedented = False
    while True:
        try:
            return ast.parse("\n".join(lines), "<cell>", "exec")
        except IndentationError:
            indent = first[: len(first) - len(first.lstrip())]
            if dedented or not indent:
                raise
            dedented = True
            lines = [line[len(indent) :] if line.startswith(indent) else line for line in lines]
        except SyntaxError as e:
            at = (e.lineno or 0) - 1
            if not 0 <= at < len(lines) or not _call_for(lines, at):
                raise


def _call_for(lines, at):
    """Turns the ! or % line `at`, with the lines a backslash carries it on to, into a call. False: it isn't one."""
    end = at
    while lines[end].endswith("\\") and end + 1 < len(lines):
        end += 1
    # Continued lines are joined, and left empty so that later line numbers hold.
    text = " ".join([line[:-1].strip(" ") if line.endswith("\\") else line.strip(" ") for line in lines[at : end + 1]])
    line = lines[at]
    indent = line[: len(line) - len(line.lstrip())]
    assigned = ASSIGNED.match(indent + text.lstrip())
    if text.lstrip()[:1] in ("!", "%"):
        kind, rest, target = text.lstrip()[0], text.lstrip()[1:], ""
    elif assigned:
        kind, rest, target = assigned.group(3), assigned.group(4), assigned.group(2) + " = "
    else:
        return False
    name = "__qr_shell__" if kind == "!" else "__qr_magic__"
    lines[at : end + 1] = ["%s%s%s(%r, %r)" % (indent, target, name, rest.lstrip("!").strip(), bool(target))] + [""] * (end - at)
    return True


def _around_magics(body):
    """The statements in parts, each %magic a part of its own: it may await (%time await f()), which it can't do
    inside a part that is running on the event loop."""
    parts = [[]]
    for statement in body:
        call = getattr(statement, "value", None)
        if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "__qr_magic__":
            parts += [[statement], []]
        else:
            parts[-1].append(statement)
    return [part for part in parts if part]


class _Fds:
    """What a cell's child processes and native code write to the file descriptors 1 and 2 (os.system, C libraries).
    With no room on the disk for it, that goes to the kernel's log."""

    def __enter__(self):
        self.held = []
        self.text = ["", ""]
        with contextlib.suppress(OSError):
            for fd in (1, 2):
                f = tempfile.TemporaryFile()
                self.held.append((fd, f, os.dup(fd)))
                os.dup2(f.fileno(), fd)
        return self

    def __exit__(self, *_):
        for fd, f, old in self.held:
            os.dup2(old, fd)
            os.close(old)
            # pread: a process the cell left running shares the file's position.
            self.text[fd - 1] = os.pread(f.fileno(), STREAM_MAX, 0).decode("utf-8", "replace")
            f.close()


class Kernel:
    def __init__(self, lost=False):
        self.globals = {"__name__": "__main__"}
        self.shown = []  # what display() was given in this cell
        self.loop = None  # for cells that await
        for name, fn in (("shell", self.shell), ("magic", self.magic), ("cell_magic", self.cell_magic)):
            self.globals["__qr_%s__" % name] = fn
        self.globals["display"] = self.display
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
        self.shown = results
        fds = _Fds()
        with fds, contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                self.busy = True
                tree = _parse(code)
                if "IPython" in code:
                    self.take_display()
                value = self.value_of(tree)
                if value is not None:
                    self.globals["_"] = value
                    if not code.rstrip().endswith(";"):
                        results.append(dict(_rich(value), main=True))
                self.busy = False
            except BaseException as e:  # a cell may raise anything, SystemExit included
                self.busy = False
                error = {
                    "name": type(e).__name__,
                    "value": _message(e),
                    "traceback": "".join(traceback.format_exception(type(e), e, e.__traceback__)),
                }
            results.extend(_figures())
        stdout.write(fds.text[0])
        stderr.write(fds.text[1])
        return {"stdout": _cut(stdout), "stderr": _cut(stderr), "results": results, "error": error}

    def value_of(self, tree):
        """Runs the tree. The value of its last expression, or None when it ends in something else."""
        last = None
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            last = ast.Expression(tree.body.pop().value)
        for part in _around_magics(tree.body):
            self.execute(ast.Module(part, []), "exec")
        return None if last is None else self.execute(last, "eval")

    def execute(self, tree, mode):
        """Runs the tree, on an event loop when it awaits outside a function."""
        code = compile(tree, "<cell>", mode, flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        if not code.co_flags & inspect.CO_COROUTINE:
            return eval(code, self.globals)
        if self.loop is None or self.loop.is_closed():
            self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        task = self.loop.create_task(eval(code, self.globals))
        try:
            return self.loop.run_until_complete(task)
        except BaseException:
            if not task.done():  # interrupted: the cell's own code must not go on in the next cell
                task.cancel()
                with contextlib.suppress(BaseException):
                    self.loop.run_until_complete(task)
            raise

    def display(self, *values, **_):
        for value in values:
            self.shown.append(_rich(value))

    def take_display(self):
        """Has IPython's display() add to the cell's results. Without a notebook it only prints."""
        try:
            import IPython.display
            from IPython.core import display_functions
        except Exception:
            return
        IPython.display.display = display_functions.display = self.display

    # -- notebook commands -----------------------------------------------

    def fill(self, text):
        """{expression} and $name in a ! line are the cell's values, where they are there; the rest is the shell's."""

        def braces(m):
            try:
                value = eval(m.group(1), self.globals)
            except Exception:
                return m.group(0)
            return m.group(0) if callable(value) else str(value)  # {print} is awk's

        text = re.sub(r"(?<![${])\{([^{}]+)\}", braces, text)
        return re.sub(r"(?<![$\\])\$([A-Za-z_]\w*)", lambda m: str(self.globals[m.group(1)]) if m.group(1) in self.globals else m.group(0), text)

    def shell(self, command, keep=False, fill=True):
        """!command: its output is the cell's, as it comes. x = !command gives its lines instead."""
        p = subprocess.Popen(
            ["/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh", "-c", self.fill(command) if fill else command],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            preexec_fn=os.setpgrp,
        )
        out = []
        try:
            for line in io.TextIOWrapper(p.stdout, "utf-8", "replace", newline=""):
                out.append(line) if keep else sys.stdout.write(line)
            self.globals["_exit_code"] = p.wait()
        except BaseException:
            with contextlib.suppress(OSError):
                os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            raise
        return "".join(out).splitlines() if keep else None

    def magic(self, line, keep=False):
        name, _, rest = line.partition(" ")
        rest = rest.strip()
        if name in ("pip", "conda", "uv"):
            return self.shell((sys.executable + " -m pip " if name == "pip" else name + " ") + rest, keep)
        if name in ("sx", "system"):
            return self.shell(rest, True)
        if name == "cd":
            os.chdir(os.path.expanduser(self.fill(rest) or "~"))
        elif name == "pwd":
            return os.getcwd()
        elif name in ("env", "set_env") and rest:
            key, eq, value = rest.partition("=") if "=" in rest else rest.partition(" ")
            if not eq:
                return os.environ.get(key)
            os.environ[key.strip()] = self.fill(value.strip())
        elif name in ("time", "timeit"):
            start = time.perf_counter()
            value = self.value_of(ast.parse(rest, "<cell>", "exec"))
            print("Wall time: %.3g s" % (time.perf_counter() - start))
            return value if name == "time" else None  # %timeit shows only the time, as in Jupyter
        elif name == "run":
            return self.shell("%s %s" % (sys.executable, rest), keep)
        elif name not in IGNORED_MAGICS:
            raise ValueError("%%%s isn't supported here. Use Python, or !command for the shell." % name)

    def cell_magic(self, line, body):
        name, _, rest = line.partition(" ")
        if name in ("bash", "sh"):
            self.shell(body, fill=False)
        elif name == "writefile":
            with open(os.path.expanduser(rest.replace("-a", "", 1).strip()), "a" if rest.startswith("-a") else "w") as f:
                f.write(body if body.endswith("\n") else body + "\n")
        elif name in ("time", "timeit", "capture"):
            start = time.perf_counter()
            value = self.value_of(_parse(body))
            if name != "capture":
                print("Wall time: %.3g s" % (time.perf_counter() - start))
            return value if name == "time" else None
        else:
            raise ValueError("%%%%%s isn't supported here" % name)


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


def _about(name):
    """The file that says a context exists, and the folder it starts in."""
    return os.path.join(DIR, "ctx-%s.json" % name)


def _use(name):
    """Points everything below at a context's kernel."""
    global SOCK, PID, LOCK, CONTEXT
    if not NAME.fullmatch(name):
        raise SystemExit("A context's name is 1 to 64 letters, digits, dashes or underscores")
    SOCK, PID, LOCK = (os.path.join(DIR, "ctx-%s.%s" % (name, end)) for end in ("sock", "pid", "lock"))
    CONTEXT = name


def _create(cwd):
    cwd = os.path.join(os.path.expanduser("~"), os.path.expanduser(cwd))
    if not os.path.isdir(cwd):
        raise SystemExit("There is no folder " + cwd)
    cwd = os.path.normpath(cwd)
    with contextlib.suppress(OSError, ValueError), open(_about(CONTEXT)) as f:
        # Its kernel may be running, and stays in the folder it started in.
        if json.load(f)["cwd"] != cwd:
            raise SystemExit("There is already a context %s in another folder. Remove it first, or choose another name" % CONTEXT)
    os.makedirs(DIR, exist_ok=True)
    made = "%s.%d" % (_about(CONTEXT), os.getpid())
    with open(made, "w") as f:
        json.dump({"id": CONTEXT, "cwd": cwd}, f)
    os.replace(made, _about(CONTEXT))


def _contexts():
    found = []
    for path in sorted(glob.glob(_about("*")), key=os.path.getmtime):
        with contextlib.suppress(OSError, ValueError), open(path) as f:
            found.append(json.load(f))
    return found


def _known():
    """Whether the cell's context can be used: one a person named is made when it is first used."""
    if CONTEXT is None or os.path.exists(_about(CONTEXT)):
        return True
    if CONTEXT.startswith("ctx_"):
        return False
    _create("")
    return True


def serve():
    os.makedirs(DIR, exist_ok=True)
    if CONTEXT is not None:
        with contextlib.suppress(OSError, ValueError), open(_about(CONTEXT)) as f:
            os.chdir(json.load(f)["cwd"])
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
    with open(LOCK, "w") as lock:
        # Two cells at once start one kernel between them.
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return _connect()
        except OSError:
            pass
        with open(LOG, "ab") as log:
            subprocess.Popen(
                [sys.executable, os.path.abspath(__file__), "serve"] + ([CONTEXT] if CONTEXT else []),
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
    ours = [os.path.abspath(__file__), "serve"] + ([CONTEXT] if CONTEXT else [])
    return pid if args[1:-1] == [a.encode() for a in ours] else None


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
    if not _known():
        sys.stdout.write(json.dumps(_failed("ContextNotFound", "There is no context %s in this sandbox" % CONTEXT)) + "\n")
        sys.exit(1)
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


def _in_session(leader):
    """The processes still running in a session. A !command has a group of its own, but stays in the kernel's session."""
    found = []
    for path in glob.glob("/proc/[0-9]*/stat"):
        with contextlib.suppress(OSError, ValueError, IndexError):
            with open(path, errors="replace") as f:
                # After the name, which may hold anything: state, parent, group, session.
                pid, (state, _, _, session) = int(path.split("/")[2]), f.read().rsplit(") ", 1)[1].split()[:4]
            if int(session) == leader and state not in "ZX" and pid != os.getpid():
                found.append(pid)
    return found


def restart():
    """Ends the kernel, whatever it is doing, and the processes its cells started. The next cell starts a new one with no variables."""
    pid = _kernel_pid()
    if pid:
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)  # first, so that it starts nothing more
        for _ in range(20):  # again, for what one of them started meanwhile
            left = _in_session(pid)  # its own session: _ensure_server starts it in a new one
            if not left:
                break
            for one in left:
                with contextlib.suppress(OSError):
                    os.kill(one, signal.SIGKILL)
            time.sleep(0.01)
    for path in (SOCK, PID):
        with contextlib.suppress(OSError):
            os.unlink(path)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "run"
    if len(sys.argv) > 2:
        _use(sys.argv[2])
    if mode == "serve":
        serve()
    elif mode == "create":
        _create(sys.argv[3] if len(sys.argv) > 3 else "")
        with open(_about(CONTEXT)) as f:
            print(f.read())
    elif mode == "list":
        print(json.dumps(_contexts()))
    elif mode in ("restart", "remove"):
        if CONTEXT is None and mode == "remove":
            raise SystemExit("Name the context to remove")
        if CONTEXT is not None and not os.path.exists(_about(CONTEXT)):
            raise SystemExit("There is no context %s in this sandbox" % CONTEXT)
        restart()
        if mode == "remove":
            for path in (LOCK, _about(CONTEXT)):
                with contextlib.suppress(OSError):
                    os.unlink(path)
    else:
        client(sys.stdin.read())
