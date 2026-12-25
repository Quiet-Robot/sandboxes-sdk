"""qr browser-look --screenshot: the picture goes to the file, and --json doesn't print it."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

import pytest
from quietrobot_sandboxes._cli_browser import cmd_browser_look


def look(answer: Dict[str, Any], **args: Any) -> int:
    sandbox = SimpleNamespace(browser_look=lambda **_: answer)
    a = SimpleNamespace(**{"id": "sbx_1", "max_chars": None, "all": False, "screenshot": None, "json": False, **args})
    return cmd_browser_look(SimpleNamespace(get=lambda _id: sandbox), a)  # type: ignore[arg-type]


def test_the_picture_is_saved(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = tmp_path / "page.jpg"
    shot = {"data": base64.b64encode(b"jpeg").decode(), "mimeType": "image/jpeg", "width": 8, "height": 6}
    assert look({"snapshot": "[1] link", "screenshot": shot}, screenshot=str(file), json=True) == 0
    assert file.read_bytes() == b"jpeg"
    assert json.loads(capsys.readouterr().out)["screenshot"] == {"mimeType": "image/jpeg", "width": 8, "height": 6, "path": str(file)}


def test_no_picture_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = tmp_path / "page.jpg"
    assert look({"snapshot": "A pop-up is open", "screenshot": None, "screenshotError": "a pop-up is open"}, screenshot=str(file)) == 1
    said = capsys.readouterr()
    assert "A pop-up is open" in said.out and "no screenshot: a pop-up is open" in said.err
    assert not file.exists()
