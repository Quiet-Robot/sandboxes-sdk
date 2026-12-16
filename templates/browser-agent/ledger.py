"""Runtime-observed verification ledger for browser subagents.

Every navigation, interaction, screenshot, and handoff records structured
facts observed from the browser runtime (actual final URL, origin, title,
timestamp, screenshot SHA-256, warm CDP status, and browser identity report)
separately from untrusted page body text.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
from typing import Any, Callable
from urllib.parse import urlsplit


def utc_now_iso() -> str:
    """Returns the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256_bytes(data: bytes) -> str:
    """Computes lowercase hex SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def origin_of(url: str) -> str:
    """Extracts scheme://host[:port] from a URL, or empty string for non-HTTP(S) URLs."""
    if not url:
        return ""
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        return ""
    host = parsed.hostname.lower().rstrip(".")
    port = parsed.port
    default_port = 443 if scheme == "https" else 80
    if port and port != default_port:
        return f"{scheme}://{host}:{port}"
    return f"{scheme}://{host}"


@dataclass(frozen=True)
class Observation:
    """One host-observed fact emitted by the browser session."""

    step: int
    action: str
    url: str
    origin: str
    title: str
    status: str
    timestamp: str
    page_id: int | None = None
    isolated_context: str | None = None
    off_allowlist: bool = False
    screenshot_path: str | None = None
    screenshot_sha256: str | None = None
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class VerificationLedger:
    """Append-only sequence of host-observed browser facts for one task."""

    def __init__(self, *, clock: Callable[[], str] = utc_now_iso) -> None:
        self._clock = clock
        self._entries: list[Observation] = []
        self.warm_cdp: bool | None = None
        self.browser_identity: dict[str, Any] | None = None

    @property
    def entries(self) -> tuple[Observation, ...]:
        return tuple(self._entries)

    def record(
        self,
        *,
        action: str,
        url: str = "",
        title: str = "",
        status: str = "ok",
        page_id: int | None = None,
        isolated_context: str | None = None,
        off_allowlist: bool = False,
        screenshot_path: str | None = None,
        screenshot_bytes: bytes | None = None,
        detail: str | None = None,
    ) -> Observation:
        digest = sha256_bytes(screenshot_bytes) if screenshot_bytes is not None else None
        obs = Observation(
            step=len(self._entries) + 1,
            action=action,
            url=url,
            origin=origin_of(url),
            title=title,
            status=status,
            timestamp=self._clock(),
            page_id=page_id,
            isolated_context=isolated_context,
            off_allowlist=off_allowlist,
            screenshot_path=screenshot_path,
            screenshot_sha256=digest,
            detail=detail,
        )
        self._entries.append(obs)
        return obs

    def origins(self) -> list[str]:
        """Returns unique non-empty observed origins in first-seen order."""
        seen: list[str] = []
        for entry in self._entries:
            if entry.origin and entry.origin not in seen:
                seen.append(entry.origin)
        return seen

    def screenshots(self) -> list[dict[str, str]]:
        """Returns recorded screenshot paths and SHA-256 digests."""
        out: list[dict[str, str]] = []
        for entry in self._entries:
            if entry.screenshot_path:
                out.append(
                    {
                        "path": entry.screenshot_path,
                        "sha256": entry.screenshot_sha256 or "",
                        "origin": entry.origin,
                        "url": entry.url,
                    }
                )
        return out

    def off_allowlist_events(self) -> list[Observation]:
        """Returns any observations where the browser landed off-allowlist (e.g. via redirect)."""
        return [entry for entry in self._entries if entry.off_allowlist]

    def to_dict(self) -> dict[str, Any]:
        return {
            "steps": len(self._entries),
            "warmCdp": self.warm_cdp,
            "browserIdentity": self.browser_identity,
            "origins": self.origins(),
            "offAllowlistCount": len(self.off_allowlist_events()),
            "screenshots": self.screenshots(),
            "entries": [entry.to_dict() for entry in self._entries],
        }

    def format_summary(self) -> str:
        """Formats a concise human-readable verification footer separate from page content."""
        if not self._entries:
            return "Runtime-observed verification: 0 browser actions recorded."
        lines = [
            f"Runtime-observed verification ({len(self._entries)} steps):",
            f"  Origins visited: {', '.join(self.origins()) or '(none)'}",
        ]
        shots = self.screenshots()
        if shots:
            lines.append(f"  Screenshots ({len(shots)}):")
            for s in shots:
                lines.append(f"    - {s['path']} sha256={s['sha256'][:16]} ({s['origin'] or 'blank'})")
        off = self.off_allowlist_events()
        if off:
            lines.append(f"  WARNING: {len(off)} off-allowlist navigation/redirect event(s) observed.")
        if isinstance(self.browser_identity, dict) and self.browser_identity.get("consistent") is False:
            lines.append("  WARNING: browser timezone/locale did not match its network exit.")
        return "\n".join(lines)
