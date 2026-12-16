"""qr docs and search_docs: the request they make and what they print (a stand-in for the site)."""
import io
import json
from contextlib import redirect_stdout
from unittest import mock

from quietrobot_sandboxes import cli
from quietrobot_sandboxes.docs import search_docs

HIT = {"title": "Pause and resume", "product": "Sandboxes", "heading": "Pause when idle", "url": "u", "markdown": "https://www.quietrobot.ai/docs/sandboxes/pause-and-resume.md", "snippet": "autoPauseSec"}


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


def fake(seen):
    def opener(req, timeout=0):
        seen.append(req.full_url)
        return Resp(json.dumps({"query": "q", "count": 1, "results": [HIT]}).encode())

    return opener


def test_search_docs_sends_query_product_limit():
    seen = []
    with mock.patch("urllib.request.urlopen", fake(seen)):
        r = search_docs("pause a sandbox", product="sandboxes", limit=3)
    assert "q=pause+a+sandbox" in seen[0] and "product=sandboxes" in seen[0] and "limit=3" in seen[0]
    assert r["results"][0]["heading"] == "Pause when idle"


def test_qr_docs_prints_without_a_key(monkeypatch):
    monkeypatch.delenv("QR_API_KEY", raising=False)
    out = io.StringIO()
    with mock.patch("urllib.request.urlopen", fake([])), redirect_stdout(out):
        assert cli.main(["docs", "pause", "a", "sandbox"]) == 0
    assert "pause-and-resume.md" in out.getvalue()
