"""files.write sends a file over 8 MiB in parts, in order (?offset=).

    pip install -e python pytest && pytest python/tests
"""

import json
from typing import Any, List, Tuple

from quietrobot_sandboxes import Sandboxes
from quietrobot_sandboxes.client import FILE_PART_BYTES, Sandbox


def sandbox() -> Tuple[Sandbox, List[Tuple[str, str, int]]]:
    calls: List[Tuple[str, str, int]] = []
    qr = Sandboxes(api_key="qr_live_x", base_url="https://example.invalid")

    def request(method: str, path: str, body: Any = None, raw: bool = False, **_: Any) -> Any:
        calls.append((method, path, len(body or b"")))
        return json.dumps({"path": "/home/sandbox/f.bin", "bytes": len(body or b"")}).encode()

    qr.request = request  # type: ignore[method-assign]
    return Sandbox(qr, {"id": "sbx_1", "status": "running"}), calls


def test_small_file_is_one_request() -> None:
    sb, calls = sandbox()
    assert sb.files.write("f.bin", "hello")["bytes"] == 5
    assert [c[1] for c in calls] == ["/sandboxes/sbx_1/files?path=f.bin"]


def test_large_file_goes_in_parts_in_order() -> None:
    sb, calls = sandbox()
    n = 20 * 1024 * 1024
    r = sb.files.write("f.bin", b"\0" * n)
    assert r == {"path": "/home/sandbox/f.bin", "bytes": n}
    assert [(c[1].split("offset=")[1], c[2]) for c in calls] == [
        ("0", FILE_PART_BYTES),
        (str(FILE_PART_BYTES), FILE_PART_BYTES),
        (str(2 * FILE_PART_BYTES), n - 2 * FILE_PART_BYTES),
    ]
