"""Files.write: a large file goes in parts, and is sent whole to a server or
sandbox from before parts.

    pip install -e python pytest && pytest python/tests
"""

import json
from typing import Any, List, Tuple
from urllib.parse import parse_qs, urlparse

from quietrobot_sandboxes import Sandboxes
from quietrobot_sandboxes.client import FILE_PART, Sandbox

MIB = 1024 * 1024


def data(n: int) -> bytes:
    return bytes((i * 7) % 251 for i in range(n))


def server(parts: bool = True) -> Tuple[Sandbox, List[str], List[bytes]]:
    """A stand-in API that keeps one file. parts: it writes ?offset= parts and echoes the offset; else it ignores it."""
    calls: List[str] = []
    file = [b""]
    qr = Sandboxes(api_key="qr_live_x", base_url="https://example.invalid")

    def request(method: str, path: str, body: Any = None, raw: bool = False, **_: Any) -> Any:
        off = parse_qs(urlparse(path).query).get("offset", [None])[0]
        calls.append("whole" if off is None else f"part@{int(off) // MIB}MiB")
        if off is None or not parts:
            file[0] = bytes(body)
        else:
            file[0] = file[0][: int(off)] + bytes(body)
        out = {"path": "/home/sandbox/f", "bytes": len(body)}
        if off is not None and parts:
            out.update(offset=int(off), size=len(file[0]))
        return json.dumps(out).encode()

    qr.request = request  # type: ignore[method-assign]
    return Sandbox(qr, {"id": "sbx_1", "status": "running"}), calls, file


def test_part_size() -> None:
    assert FILE_PART == 8 * MIB


def test_up_to_8_mib_is_one_request() -> None:
    sbx, calls, file = server()
    assert sbx.files.write("f", data(8 * MIB)) == {"path": "/home/sandbox/f", "bytes": 8 * MIB}
    assert calls == ["whole"]
    assert file[0] == data(8 * MIB)


def test_larger_goes_in_parts_in_order() -> None:
    sbx, calls, file = server()
    d = data(20 * MIB + 5)
    assert sbx.files.write("f", d) == {"path": "/home/sandbox/f", "bytes": len(d)}
    assert calls == ["part@0MiB", "part@8MiB", "part@16MiB"]
    assert file[0] == d


def test_before_parts_gets_the_file_whole() -> None:
    sbx, calls, file = server(parts=False)
    d = data(10 * MIB)
    sbx.files.write("f", d)
    assert calls == ["part@0MiB", "whole"]
    assert file[0] == d
