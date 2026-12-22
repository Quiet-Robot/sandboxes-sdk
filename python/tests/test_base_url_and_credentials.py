import os
import stat

import pytest

from quietrobot_sandboxes import _credentials
from quietrobot_sandboxes.client import Sandboxes


def test_https_and_localhost_are_accepted():
    for url in ("https://api.example.test", "http://localhost:3000", "http://127.0.0.1:3000"):
        Sandboxes(api_key="qr_test_x", base_url=url)


def test_plain_http_elsewhere_is_refused_unless_allowed(monkeypatch):
    monkeypatch.delenv("QR_ALLOW_INSECURE_HTTP", raising=False)
    with pytest.raises(ValueError, match="https"):
        Sandboxes(api_key="qr_test_x", base_url="http://api.example.test")
    monkeypatch.setenv("QR_ALLOW_INSECURE_HTTP", "1")
    Sandboxes(api_key="qr_test_x", base_url="http://api.example.test")


@pytest.mark.skipif(os.name != "posix", reason="file modes")
def test_credentials_file_is_private_and_a_planted_link_is_not_followed(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    os.chmod(cfg, 0o777)
    monkeypatch.setenv("QR_CONFIG_DIR", str(cfg))
    victim = tmp_path / "victim"
    victim.write_text("keep")
    # A link at the old, guessable temp name must not be written through.
    os.symlink(victim, cfg / f"credentials.json.{os.getpid()}.tmp")
    _credentials.save_all({"profiles": {"x": {"k": 1}}})
    assert victim.read_text() == "keep"
    assert stat.S_IMODE(os.stat(_credentials.path()).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(cfg).st_mode) == 0o700
