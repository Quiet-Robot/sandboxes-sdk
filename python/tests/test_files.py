"""Writing a file in the Python SDK: whole when small, in 8 MiB parts when large.

    pip install -e python pytest && pytest python/tests
"""

import json
from typing import Any, List, Optional, Tuple

from quietrobot_sandboxes import Sandboxes
from quietrobot_sandboxes.client import Sandbox, SandboxesError

MIB = 1024 * 1024


def sandbox(old: bool = False) -> Tuple[Sandbox, List[Tuple[Optional[int], int, int]]]:
    """A sandbox that takes parts, or (old) answers like an image from before them."""
    calls: List[Tuple[Optional[int], int, int]] = []
    qr = Sandboxes(api_key="qr_live_x", base_url="https://example.invalid")

    def request(method: str, path: str, body: Any = None, **_: Any) -> Any:
        assert method == "PUT" and path.startswith("/sandboxes/sbx_1/files?path=")
        offset = int(path.split("&offset=")[1]) if "&offset=" in path else None
        calls.append((offset, len(body), body[0]))
        if old and offset:
            raise SandboxesError(409, "offset_unsupported", "This sandbox's image predates writing a file in parts")
        return json.dumps({"path": "/home/sandbox/big.bin", "bytes": len(body)}).encode()

    qr.request = request  # type: ignore[method-assign]
    return Sandbox(qr, {"id": "sbx_1", "status": "running"}), calls


def test_a_small_file_is_one_request() -> None:
    sbx, calls = sandbox()
    assert sbx.files.write("a.txt", "hello") == {"path": "/home/sandbox/big.bin", "bytes": 5}
    sbx.files.write("b.bin", bytes(8 * MIB))
    assert [(o, n) for o, n, _ in calls] == [(None, 5), (None, 8 * MIB)]


def test_a_large_file_goes_in_parts_in_order() -> None:
    sbx, calls = sandbox()
    data = bytearray(20 * MIB)
    data[0], data[8 * MIB], data[16 * MIB] = 1, 2, 3
    assert sbx.files.write("big.bin", bytes(data)) == {"path": "/home/sandbox/big.bin", "bytes": 20 * MIB}
    assert calls == [(0, 8 * MIB, 1), (8 * MIB, 8 * MIB, 2), (16 * MIB, 4 * MIB, 3)]


def test_a_string_is_measured_in_bytes() -> None:
    sbx, calls = sandbox()
    assert sbx.files.write("text.txt", "€" * 3_000_000)["bytes"] == 9_000_000
    assert [(o, n) for o, n, _ in calls] == [(0, 8 * MIB), (8 * MIB, 9_000_000 - 8 * MIB)]


def test_a_sandbox_from_before_parts_gets_the_file_whole() -> None:
    sbx, calls = sandbox(old=True)
    assert sbx.files.write("big.bin", bytes(20 * MIB)) == {"path": "/home/sandbox/big.bin", "bytes": 20 * MIB}
    assert [(o, n) for o, n, _ in calls] == [(0, 8 * MIB), (8 * MIB, 8 * MIB), (None, 20 * MIB)]
