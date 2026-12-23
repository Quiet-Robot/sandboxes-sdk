"""Packs a folder as the gzipped tar a template build takes its files from (POST /template-files), leaving out what
a .dockerignore names."""

from __future__ import annotations

import glob
import gzip
import io
import os
import posixpath
import re
import tarfile
from pathlib import Path
from typing import Callable, Iterable, Iterator, List, Optional, Sequence, Set, Tuple, Union

#: Left out of a whole folder that has no .dockerignore: big, and made again by the build.
DEFAULT_IGNORE = ("**/.git", "**/node_modules")


def _regex(pattern: str) -> "re.Pattern[str]":
    out, i = "", 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif c == "*":
            out, i = out + "[^/]*", i + 1
        elif c == "?":
            out, i = out + "[^/]", i + 1
        elif c == "[" and "]" in pattern[i + 2 :]:
            end = pattern.index("]", i + 2)
            out, i = out + "[" + pattern[i + 1 : end].replace("\\", "\\\\").replace("[", "\\[") + "]", end + 1
        elif c == "\\" and i + 1 < len(pattern):
            out, i = out + re.escape(pattern[i + 1]), i + 2
        else:
            out, i = out + re.escape(c), i + 1
    return re.compile(out, re.S)


class Ignore:
    """A .dockerignore's lines: the last one that matches a path, or a folder it is in, decides."""

    def __init__(self, lines: Iterable[str]):
        self._rules: List[Tuple[bool, "re.Pattern[str]"]] = []
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            keep = line.startswith("!")
            path = posixpath.normpath(line[1:].strip() if keep else line).lstrip("/")
            if path != ".":
                self._rules.append((keep, _regex(path)))
        #: Whether anything can be kept inside an ignored folder.
        self.exceptions = any(keep for keep, _ in self._rules)

    def __call__(self, path: str) -> bool:
        parts = path.split("/")
        prefixes = ["/".join(parts[: n + 1]) for n in range(len(parts))]
        ignored = False
        for keep, rule in self._rules:
            if ignored == keep and any(rule.fullmatch(p) for p in prefixes):
                ignored = not keep
        return ignored


def _walk(root: str, path: str, ignore: Ignore, followed: Callable[[str], bool], above: Tuple[str, ...] = ()) -> Iterator[str]:
    """path and what is under it, as paths from root. above: the real folders it is in."""
    full = os.path.join(root, path) if path else root
    out = bool(path) and ignore(path)
    if path and not out:
        yield path
    if os.path.isdir(full) and (not path or not os.path.islink(full) or followed(path)) and (not out or ignore.exceptions):
        real = os.path.realpath(full)
        if real in above:
            raise OSError(f"{path} is a link to a folder it is in, so following it never ends")
        for name in sorted(os.listdir(full)):
            yield from _walk(root, f"{path}/{name}" if path else name, ignore, followed, (*above, real))


def pack(folder: Union[str, "os.PathLike[str]"], only: Optional[Sequence[str]] = None, ignore: Sequence[str] = (), follow: Sequence[str] = ()) -> bytes:
    """The folder as a gzipped tar. only: just these paths in it, which may hold * and ?. ignore: more lines for its
    .dockerignore. follow: paths, which may hold * and ? too, where links are sent as what they point to. In both,
    "." is the whole folder."""
    root = os.path.abspath(os.fspath(folder))
    if not os.path.isdir(root):
        raise NotADirectoryError(f"{folder} is not a folder")
    rules = Path(root, ".dockerignore")
    # utf-8-sig: a mark at the start, as Windows editors write, isn't part of the first line.
    lines = rules.read_text("utf-8-sig", "replace").splitlines() if rules.is_file() else None
    named = Ignore([*(lines or []), *ignore])
    whole = named if lines is not None else Ignore([*DEFAULT_IGNORE, *ignore])

    def find(source: str) -> List[str]:
        return [source] if os.path.lexists(os.path.join(root, source)) else [p.replace(os.sep, "/") for p in sorted(_glob(root, source))]

    links = {p for source in follow for p in find(source)}

    def followed(path: str) -> bool:
        parts = path.split("/")
        return "." in links or any("/".join(parts[: n + 1]) in links for n in range(len(parts)))

    chosen: List[str] = []
    for source in ["."] if only is None else only:
        if source == ".":
            chosen += _walk(root, "", whole, followed)
            continue
        found = find(source)
        if not found:
            raise FileNotFoundError(f"No file matches {source} in {root}")
        before = len(chosen)
        chosen += [p for f in found for p in _walk(root, f, named, followed)]
        if len(chosen) == before:
            raise FileNotFoundError(f"{source} is left out by .dockerignore")
    buffer = io.BytesIO()
    seen: Set[str] = set()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as zipped, tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path in chosen:
            if path in seen:
                continue
            seen.add(path)
            tar.dereference = followed(path)
            entry = tar.gettarinfo(os.path.join(root, path), arcname=path)
            if entry is None or not (entry.isreg() or entry.isdir() or entry.issym() or entry.islnk()):
                continue  # a socket or a device
            entry.uid = entry.gid = 0
            entry.uname = entry.gname = ""
            if entry.isreg():
                with open(os.path.join(root, path), "rb") as f:
                    tar.addfile(entry, f)
            else:
                tar.addfile(entry)
    return buffer.getvalue()


def _glob(root: str, pattern: str) -> List[str]:
    return [os.path.relpath(p, root) for p in glob.glob(os.path.join(glob.escape(root), pattern))]
