"""Search the Quiet Robot docs. Needs no API key."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

DOCS_SITE = "https://www.quietrobot.ai"


def search_docs(query: str, product: Optional[str] = None, limit: int = 6, site: str = DOCS_SITE) -> Dict[str, Any]:
    """The best docs sections for a question: ``{"query", "count", "results": [{title, product, heading,
    url, markdown, snippet}]}``. ``product`` is sandboxes, runners, playground, kip, sithu or insights."""
    params = {"q": query, "limit": str(limit)}
    if product and product != "all":
        params["product"] = product
    req = urllib.request.Request(f"{site}/api/docs/search?{urllib.parse.urlencode(params)}", headers={"accept": "application/json", "user-agent": "quietrobot-sandboxes-python"})
    with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 (fixed https site)
        return json.loads(r.read().decode("utf-8"))
