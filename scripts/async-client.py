#!/usr/bin/env python3
"""Writes python/src/quietrobot_sandboxes/aio.py, the async client, from client.py.

    python3 scripts/async-client.py            # write it
    python3 scripts/async-client.py --check    # fail when it is out of date (the tests run this)

Every public method of client.py's classes gets an async twin with the same parameters and help, which runs it in
one of our threads (see _threads.py). So a method is only ever written in client.py.
"""

from __future__ import annotations

import ast
import copy
import re
import sys
import textwrap
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "python/src/quietrobot_sandboxes"

CLASSES = [
    "Wallet", "Channels", "Graphs", "Recipes", "Agents", "Tries", "Flows", "GitHubRunners", "Runs", "Process", "Terminal", "Files", "Ports", "Tokens", "Ssh", "Sandbox",
    "Sandboxes",
]  # fmt: skip

#: Methods that send nothing, so there is nothing to await.
PLAIN = {("Sandboxes", "dashboard_url"), ("Sandboxes", "approval_url"), ("Sandbox", "host")}

#: What the objects hold besides methods: other objects of ours, and plain values.
OBJECTS = {
    "Sandboxes": {"graphs": "Graphs", "recipes": "Recipes", "flows": "Flows", "tries": "Tries", "agents": "Agents", "runs": "Runs", "github_runners": "GitHubRunners", "channels": "Channels"},
    "Sandbox": {"files": "Files", "ports": "Ports", "tokens": "Tokens", "ssh": "Ssh"},
}
VALUES = {
    "Sandboxes": {"root": "str", "api_key": "str", "preview_domain": "str"},
    "Sandbox": {"info": "Json"},
    "Process": {"execution": "Json", "done": "bool", "exit_code": "Optional[int]", "missed": "int"},
}

HEAD = '''"""Quiet Robot Sandboxes: the async Python client.

    from quietrobot_sandboxes import AsyncSandboxes

    async with AsyncSandboxes() as qr:  # reads QR_API_KEY
        async with await qr.create() as sbx:
            run = await sbx.exec("python3 -c 'print(42)'")
            print(run["stdout"])

It has every call of Sandboxes, with the same parameters. Callbacks may be async. A call in flight uses one thread
of the client's own, so many can run at once without holding up the event loop or its default executor.

Written by scripts/async-client.py from client.py. Change that file, then run the script.
"""

from __future__ import annotations

import contextlib
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Sequence, Tuple, Union

from . import _threads
from .client import (
%s
    Json,
    SandboxesError,
)

__all__ = [
%s
]


def _wrap(value: Any) -> Any:
    """An answer with the client's own objects in it as their async twins."""
    twin = _TWINS.get(type(value))
    if twin:
        return twin._of(value)
    if isinstance(value, list) and value and type(value[0]) in _TWINS:
        return [_wrap(v) for v in value]
    if isinstance(value, dict) and any(isinstance(v, list) and v and type(v[0]) in _TWINS for v in value.values()):
        return {k: _wrap(v) if isinstance(v, list) else v for k, v in value.items()}
    return value


def _callbacks(options: Dict[str, Any]) -> Dict[str, Any]:
    return {k: _threads.callback(v) if k.startswith("on_") else v for k, v in options.items()}


class _Twin:
    _sync: Any

    @classmethod
    def _of(cls, sync: Any) -> Any:
        self = object.__new__(cls)
        self._sync = sync
        return self

    def __repr__(self) -> str:
        return repr(self._sync).replace("<", "<Async", 1)
'''


class _Rename(ast.NodeTransformer):
    """Our classes in annotations, as their twins."""

    def visit_Name(self, node: ast.Name) -> ast.Name:
        return ast.Name("Async" + node.id) if node.id in CLASSES else node

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        return ast.Name("Async" + node.value) if isinstance(node.value, str) and node.value in CLASSES else node


def _annotation(node: ast.expr | None) -> str:
    return ast.unparse(_Rename().visit(copy.deepcopy(node))) if node is not None else "Any"


def _parameters(fn: ast.FunctionDef, owner: str) -> str:
    args = copy.deepcopy(fn.args)
    for a in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]:
        if a is not None and a.annotation is not None:
            a.annotation = _Rename().visit(a.annotation)
            text = ast.unparse(a.annotation)
            if a.arg.startswith("on_"):
                # A callback may return something to await.
                a.annotation = ast.parse(text.replace(", None]", ", Any]"), mode="eval").body
    for i, d in enumerate(args.defaults):
        if isinstance(d, ast.Name) and d.id.startswith("_"):
            args.defaults[i] = ast.parse(f"{owner}.{d.id}", mode="eval").body
    return ast.unparse(args)


def _forwarded(fn: ast.FunctionDef) -> str:
    def value(name: str) -> str:
        return f"_threads.callback({name})" if name.startswith("on_") else name

    a = fn.args
    out = [value(x.arg) for x in [*a.posonlyargs, *a.args][1:]]
    if a.vararg:
        out.append("*" + a.vararg.arg)
    out += [f"{x.arg}={value(x.arg)}" for x in a.kwonlyargs]
    if a.kwarg:
        out.append(f"**_callbacks({a.kwarg.arg})")
    return ", ".join(out)


def _help(node: ast.FunctionDef | ast.ClassDef, indent: str) -> list[str]:
    doc = ast.get_docstring(node)
    if not doc:
        return []
    doc = doc.replace("\\", "\\\\")
    return textwrap.indent(f'"""{doc}"""', indent, lambda line: bool(line.strip())).split("\n")


def _method(owner: str, fn: ast.FunctionDef) -> list[str]:
    name, params, args = fn.name, _parameters(fn, owner), _forwarded(fn)
    returns = _annotation(fn.returns)
    doc = _help(fn, " " * 8)
    decorators = {ast.unparse(d) for d in fn.decorator_list}
    if "property" in decorators:
        return ["    @property", f"    def {name}({params}) -> {returns}:", *doc, f"        return self._sync.{name}"]
    if "classmethod" in decorators:
        return ["    @classmethod", f"    def {name}({params}) -> {returns}:", *doc, f"        return cls._of({owner}.{name}({args}))"]
    if (owner, name) in PLAIN:
        return [f"    def {name}({params}) -> {returns}:", *doc, f"        return self._sync.{name}({args})"]
    if any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in ast.walk(fn)):
        return [f"    def {name}({params}) -> AsyncIterator[Any]:", *doc, f"        return _threads.iterate(self._sync.{name}({args}))"]
    call = f"_threads.run(self._sync.{name}{', ' if args else ''}{args})"
    return [f"    async def {name}({params}) -> {returns}:", *doc, f"        return _wrap(await {call})" if returns != "None" else f"        await {call}"]


def _class(node: ast.ClassDef) -> list[str]:
    name = node.name
    base = next((f"Async{b.id}" for b in node.bases if isinstance(b, ast.Name) and b.id in CLASSES), "_Twin")
    out = ["", "", f"class Async{name}({base}):", f'    """{name}, to await."""', "", f"    _sync: {name}"]
    init = next((f for f in node.body if isinstance(f, ast.FunctionDef) and f.name == "__init__"), None)
    if name == "Sandboxes":
        assert init
        out += ["", f"    def __init__({_parameters(init, name)}) -> None:", *_help(node, " " * 8), f"        self._sync = Sandboxes({_forwarded(init)})"]
    for attribute, value in {**VALUES.get(name, {}), **{k: f"Async{v}" for k, v in OBJECTS.get(name, {}).items()}}.items():
        of = f"{value}._of(self._sync.{attribute})" if attribute in OBJECTS.get(name, {}) else f"self._sync.{attribute}"
        out += ["", "    @property", f"    def {attribute}(self) -> {value}:", f"        return {of}"]
    for part in node.body:
        if isinstance(part, ast.FunctionDef) and part.name == "__iter__":
            out += ["", "    def __aiter__(self) -> AsyncIterator[Any]:", "        return _threads.iterate(iter(self._sync))"]
        elif isinstance(part, ast.FunctionDef) and not part.name.startswith("_"):
            out += ["", *_method(name, part)]
        elif isinstance(part, ast.Assign) and isinstance(part.value, ast.Name) and not part.targets[0].id.startswith("_"):
            out += ["", f"    {ast.unparse(part)}"]
    if name in ("Sandbox", "Sandboxes"):
        end = "self.destroy()" if name == "Sandbox" else "self.close()"
        out += ["", f'    async def __aenter__(self) -> "Async{name}":', "        return self", "", "    async def __aexit__(self, *exc: Any) -> None:"]
        out += ["        with contextlib.suppress(SandboxesError):", f"            await {end}"]
    return out


def source() -> str:
    tree = ast.parse((PACKAGE / "client.py").read_text())
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    names = sorted(CLASSES)
    text = HEAD % ("\n".join(f"    {n}," for n in names), "\n".join(f'    "Async{n}",' for n in names))
    body = "\n".join(line for n in CLASSES for line in _class(classes[n]))
    twins = "\n".join(f"    {n}: Async{n}," for n in CLASSES)
    text += f"{body}\n\n\n_TWINS: Dict[type, Any] = {{\n{twins}\n}}\n"
    # An example in a help text shows the async call only where it is one line of ours: leave the rest as it is.
    unused = [n for n in ("Callable", "Dict", "List", "Optional", "Sequence", "Tuple", "Union") if not re.search(rf"\b{n}\[", text)]
    for n in unused:
        text = re.sub(rf", {n}\b", "", text, count=1)
    return text


def main() -> int:
    target = PACKAGE / "aio.py"
    new = source()
    if "--check" in sys.argv:
        if target.exists() and target.read_text() == new:
            return 0
        print("aio.py is out of date: run python3 scripts/async-client.py", file=sys.stderr)
        return 1
    target.write_text(new)
    print(f"wrote {target.relative_to(PACKAGE.parent.parent.parent)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
