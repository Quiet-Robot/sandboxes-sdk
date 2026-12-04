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

This file must run on any Python 3.8+, with only the standard library.
"""

import ast
import base64
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import traceback

SOCK = os.path.join(os.path.expanduser("~"), ".qr", "kernel.sock")
LOG = os.path.join(os.path.expanduser("~"), ".qr", "kernel.log")


def _recv_all(conn):
    chunks = []
    while True:
        b = conn.recv(65536)
        if not b:
            break
        chunks.append(b)
    return b"".join(chunks)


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
            if v is None:
                continue
            if key == "png" and isinstance(v, bytes):
                v = base64.b64encode(v).decode()
            out[key] = v
    return out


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
    def __init__(self):
        self.globals = {"__name__": "__main__"}
        self.lock = threading.Lock()

    def run(self, code):
        stdout, stderr = io.StringIO(), io.StringIO()
        results, error = [], None
        with self.lock, contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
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
            except BaseException as e:  # a cell may raise anything, SystemExit included
                error = {
                    "name": type(e).__name__,
                    "value": str(e),
                    "traceback": "".join(traceback.format_exception(type(e), e, e.__traceback__)),
                }
            results.extend(_figures())
        return {"stdout": stdout.getvalue(), "stderr": stderr.getvalue(), "results": results, "error": error}


def serve():
    os.makedirs(os.path.dirname(SOCK), exist_ok=True)
    os.environ.setdefault("MPLBACKEND", "Agg")
    with contextlib.suppress(FileNotFoundError):
        os.unlink(SOCK)
    kernel = Kernel()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK)
    os.chmod(SOCK, 0o600)
    srv.listen(8)
    while True:
        conn, _ = srv.accept()
        try:
            code = _recv_all(conn).decode("utf-8", "replace")
            if code == "\0restart":
                # The next cell starts a fresh kernel with no variables.
                srv.close()
                os.unlink(SOCK)
                conn.sendall(b'{"restarted": true}')
                conn.close()
                os._exit(0)
            conn.sendall(json.dumps(kernel.run(code)).encode())
        except Exception:
            pass
        finally:
            with contextlib.suppress(Exception):
                conn.close()


def _connect():
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(SOCK)
    return s


def _ensure_server():
    try:
        return _connect()
    except OSError:
        pass
    os.makedirs(os.path.dirname(SOCK), exist_ok=True)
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


def client(code):
    s = _ensure_server()
    s.sendall(code.encode())
    s.shutdown(socket.SHUT_WR)
    out = _recv_all(s).decode()
    s.close()
    sys.stdout.write(out + "\n")
    sys.stdout.flush()
    # A cell that raised exits 1, so the sandbox's audit log counts it as a
    # failed command. The JSON line above still carries the error.
    try:
        if json.loads(out).get("error"):
            sys.exit(1)
    except ValueError:
        pass


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "run"
    if mode == "serve":
        serve()
    elif mode == "restart":
        client("\0restart")
    else:
        client(sys.stdin.read())
