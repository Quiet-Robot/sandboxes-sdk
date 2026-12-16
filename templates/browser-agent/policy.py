"""Fail-closed policy checks for URLs, domain allowlists, file staging, and spending budgets.

Pure logic with no I/O so every invariant is unit-tested directly.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
from typing import Any, Iterable, Sequence
from urllib.parse import urlsplit, urlunsplit

STAGING_DIR = "/home/sandbox/.qr-browser-staging"
ALLOWED_SCHEMES = frozenset({"http", "https"})
MAX_STAGED_NAME_LEN = 180
MAX_TASK_ID_LEN = 64
MAX_PURCHASE_ITEMS = 50
MAX_PURCHASE_CENTS = 1_000_000_00
MAX_ITEM_QUANTITY = 10_000
MAX_PURCHASE_URL_LEN = 2000
MAX_MERCHANT_LEN = 100
MAX_SCREENSHOT_CHARS = 700_000
_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*$")
_STAGED_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,179}$")
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ELEMENT_UID_RE = re.compile(r"^e[1-9][0-9]*$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_LAST4_RE = re.compile(r"^\d{4}$")
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")


class PolicyError(ValueError):
    """Raised when an input or browser action violates fail-closed policy."""


@dataclass(frozen=True)
class BudgetConfig:
    """Validated purchase budget in integer cents (never floating-point dollars).

    Every purchase waits for human approval on the Approvals page because API
    keys cannot grant themselves auto-approval.
    """

    limit_cents: int
    merchants: tuple[str, ...] = ()
    other_merchants: str = "ask"


@dataclass(frozen=True)
class CardConfig:
    """Host-side Privacy card reference (never exposed to the LLM prompt or tool args)."""

    secret_name: str
    card_token: str


def normalize_domain_rule(raw: str) -> str:
    """Validates and normalizes a domain allowlist entry ('example.com' or '*.example.com')."""
    if not isinstance(raw, str):
        raise PolicyError("Domain rule must be a string.")
    text = raw.strip().lower()
    if not text:
        raise PolicyError("Domain rule cannot be empty.")
    if "://" in text or "/" in text or "?" in text or "#" in text or "@" in text or ":" in text:
        raise PolicyError(f"Domain rule must be a bare host or *.host, got {raw!r}.")
    wildcard = text.startswith("*.")
    bare = text[2:] if wildcard else text
    bare = bare.rstrip(".")
    if not bare or len(bare) > 253 or not _HOST_RE.match(bare):
        raise PolicyError(f"Invalid domain rule {raw!r}.")
    if wildcard and "." not in bare:
        raise PolicyError(f"Wildcard domain rule must include a registrable suffix, got {raw!r}.")
    return f"*.{bare}" if wildcard else bare


def normalize_allowlist(rules: Iterable[str]) -> tuple[str, ...]:
    """Deduplicates and normalizes a sequence of domain allowlist rules."""
    seen: list[str] = []
    for raw in rules:
        norm = normalize_domain_rule(raw)
        if norm not in seen:
            seen.append(norm)
    return tuple(seen)


def host_matches(host: str, rule: str) -> bool:
    """Returns True if a normalized hostname matches a normalized domain rule."""
    clean_host = host.strip().lower().rstrip(".")
    clean_rule = rule.strip().lower().rstrip(".")
    if not clean_host or not clean_rule:
        return False
    if clean_rule.startswith("*."):
        suffix = clean_rule[1:]  # ".example.com"
        return clean_host.endswith(suffix) and len(clean_host) > len(suffix)
    return clean_host == clean_rule


def is_host_allowed(host: str, allow_domains: Sequence[str]) -> bool:
    """Returns True when allow_domains is empty (open) or host matches at least one rule."""
    if not allow_domains:
        return True
    return any(host_matches(host, rule) for rule in allow_domains)


def validate_navigation_url(url: str, allow_domains: Sequence[str] = ()) -> tuple[str, str]:
    """Fail-closed URL check for navigation. Returns (clean_url, normalized_host)."""
    if not isinstance(url, str) or not url.strip():
        raise PolicyError("URL must be a non-empty http:// or https:// address.")
    clean = url.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in clean):
        raise PolicyError("URL contains control characters.")
    parsed = urlsplit(clean)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise PolicyError(
            f"Blocked URL scheme {scheme or '(none)'!r}: only http:// and https:// are permitted."
        )
    if parsed.username is not None or parsed.password is not None:
        raise PolicyError("URLs with embedded credentials (user:pass@host) are blocked.")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise PolicyError(f"URL is missing a hostname: {clean!r}.")
    if allow_domains and not is_host_allowed(host, allow_domains):
        allowed = ", ".join(allow_domains)
        raise PolicyError(f"Host {host!r} is outside the configured allowlist ({allowed}).")
    return clean, host


def sanitize_staged_name(filename: str) -> str:
    """Validates a staged file basename, rejecting traversal, separators, and dotfiles."""
    if not isinstance(filename, str) or not filename:
        raise PolicyError("Staged filename must be a non-empty string.")
    if len(filename) > MAX_STAGED_NAME_LEN:
        raise PolicyError(f"Staged filename exceeds {MAX_STAGED_NAME_LEN} characters.")
    if "/" in filename or "\\" in filename or "\x00" in filename or ".." in filename:
        raise PolicyError(f"Invalid staged filename {filename!r}: path separators and '..' are forbidden.")
    if not _STAGED_NAME_RE.match(filename):
        raise PolicyError(
            f"Invalid staged filename {filename!r}: use letters, digits, dots, underscores, or hyphens."
        )
    return filename


def normalize_local_staged_name(filename: str) -> str:
    """Normalizes a local file's basename (e.g. spaces -> underscores) into a safe staged name."""
    if not isinstance(filename, str) or not filename.strip():
        raise PolicyError("Staged filename must be a non-empty string.")
    if "/" in filename or "\\" in filename or "\x00" in filename or ".." in filename:
        raise PolicyError(f"Invalid staged filename {filename!r}: path separators and '..' are forbidden.")
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", filename.strip()).lstrip(".")
    return sanitize_staged_name(cleaned)


def resolve_staged_remote_path(filename: str) -> str:
    """Returns the canonical sandbox path inside STAGING_DIR for a validated staged filename."""
    safe = sanitize_staged_name(filename)
    return f"{STAGING_DIR}/{safe}"


def sanitize_task_id(task_id: str) -> str:
    """Validates a task identifier used in screenshot filenames, blocking path traversal."""
    if not isinstance(task_id, str) or not task_id.strip():
        raise PolicyError("Task id must be a non-empty string.")
    clean = task_id.strip()
    if len(clean) > MAX_TASK_ID_LEN or "/" in clean or "\\" in clean or "\x00" in clean or ".." in clean:
        raise PolicyError(f"Invalid task id {task_id!r}: path separators and '..' are forbidden.")
    if not _TASK_ID_RE.match(clean):
        raise PolicyError(
            f"Invalid task id {task_id!r}: use letters, digits, dots, underscores, or hyphens."
        )
    return clean


def validate_element_uid(uid: str) -> str:
    """Validates a snapshot element uid ('e1', 'e2', ...) to prevent CSS selector injection."""
    if not isinstance(uid, str):
        raise PolicyError("Element uid must be a string.")
    clean = uid.strip()
    if not _ELEMENT_UID_RE.match(clean):
        raise PolicyError(f"Invalid element uid {uid!r}: expected 'e1', 'e2', etc. from take_snapshot.")
    return clean


def dollars_to_cents(amount: str | int | Decimal) -> int:
    """Converts a positive USD amount to integer cents without float rounding drift."""
    if isinstance(amount, bool):
        raise PolicyError("Dollar amount cannot be a boolean.")
    try:
        dec = Decimal(str(amount).strip())
    except InvalidOperation as exc:
        raise PolicyError(f"Invalid dollar amount {amount!r}.") from exc
    if not dec.is_finite() or dec <= 0:
        raise PolicyError(f"Dollar amount must be positive, got {amount!r}.")
    cents = int((dec * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if cents <= 0:
        raise PolicyError(f"Dollar amount rounds to zero cents: {amount!r}.")
    return cents


def parse_budget_usd(
    limit_usd: str | int | Decimal,
    *,
    merchants: Iterable[str] = (),
    other_merchants: str = "ask",
) -> BudgetConfig:
    """Parses and validates a session spending budget (e.g. $15.00 -> 1500 cents)."""
    limit_cents = dollars_to_cents(limit_usd)
    if other_merchants not in ("ask", "block"):
        raise PolicyError("other_merchants must be 'ask' or 'block'.")
    norm_merchants = normalize_allowlist(merchants)
    return BudgetConfig(
        limit_cents=limit_cents,
        merchants=norm_merchants,
        other_merchants=other_merchants,
    )


def _luhn_valid(digits: str) -> bool:
    total = 0
    parity = len(digits) % 2
    for idx, ch in enumerate(digits):
        d = int(ch)
        if idx % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def contains_card_number(text: str) -> bool:
    """Detects Luhn-valid 13-19 digit payment card numbers so none leak into purchase metadata."""
    if not text:
        return False
    for match in _CARD_CANDIDATE_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn_valid(digits):
            return True
    return False


def redact_card_numbers(text: str) -> str:
    """Replaces any Luhn-valid 13-19 digit card number sequence in text with '[redacted-card]'."""
    if not text:
        return text

    def _replace(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn_valid(digits):
            return "[redacted-card]"
        return match.group(0)

    return _CARD_CANDIDATE_RE.sub(_replace, text)


def _sanitize_url_for_card_numbers(url: str) -> str:
    """Strips query/fragment or redacts Luhn-matching numeric runs in URLs (e.g. order IDs or ms timestamps)."""
    if not contains_card_number(url):
        return url
    parsed = urlsplit(url)
    stripped = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    if not contains_card_number(stripped):
        return stripped
    redacted_path = _CARD_CANDIDATE_RE.sub(
        lambda m: "redacted" if (13 <= len(re.sub(r"\D", "", m.group(0))) <= 19 and _luhn_valid(re.sub(r"\D", "", m.group(0)))) else m.group(0),
        parsed.path,
    )
    return urlunsplit((parsed.scheme, parsed.netloc, redacted_path, "", ""))


def validate_purchase_request(
    *,
    url: str,
    items: Sequence[dict[str, Any]],
    total_cents: int,
    currency: str = "USD",
    merchant: str | None = None,
    note: str | None = None,
    allow_domains: Sequence[str] = (),
) -> dict[str, Any]:
    """Validates a checkout purchase request before calling the Quiet Robot approval API."""
    clean_url, host = validate_navigation_url(url, allow_domains=allow_domains)
    if urlsplit(clean_url).scheme.lower() != "https":
        raise PolicyError("Purchases are only allowed on https:// checkout pages.")
    if len(clean_url) > MAX_PURCHASE_URL_LEN:
        raise PolicyError(f"Checkout URL exceeds {MAX_PURCHASE_URL_LEN} characters.")
    if isinstance(total_cents, bool) or not isinstance(total_cents, int) or total_cents <= 0 or total_cents > MAX_PURCHASE_CENTS:
        raise PolicyError(f"total_cents must be an integer between 1 and {MAX_PURCHASE_CENTS}.")
    norm_currency = (currency or "USD").strip().upper()
    if not _CURRENCY_RE.match(norm_currency):
        raise PolicyError(f"currency must be a 3-letter ISO code, got {currency!r}.")
    if not items or len(items) > MAX_PURCHASE_ITEMS:
        raise PolicyError(f"items must contain between 1 and {MAX_PURCHASE_ITEMS} entries.")

    clean_items: list[dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, dict):
            raise PolicyError("Each item must be a dict with name, quantity, and priceCents.")
        name = str(raw.get("name") or "").strip()
        if not name or len(name) > 200:
            raise PolicyError("Each item must have a non-empty name (max 200 chars).")
        if contains_card_number(name):
            raise PolicyError("Refused: item text looks like a payment card number.")
        qty = raw.get("quantity", 1)
        price = raw.get("priceCents", raw.get("price_cents"))
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0 or qty > MAX_ITEM_QUANTITY:
            raise PolicyError(f"Item {name!r} quantity must be an integer between 1 and {MAX_ITEM_QUANTITY}.")
        item_out: dict[str, Any] = {"name": name, "quantity": qty}
        if price is not None:
            if isinstance(price, bool) or not isinstance(price, int) or price < 0 or price > MAX_PURCHASE_CENTS:
                raise PolicyError(f"Item {name!r} priceCents must be an integer between 0 and {MAX_PURCHASE_CENTS}.")
            item_out["priceCents"] = price
        clean_items.append(item_out)

    for label, text in (("merchant", merchant), ("note", note)):
        if text and contains_card_number(text):
            raise PolicyError(f"Refused: {label} looks like it contains a payment card number.")

    safe_url = _sanitize_url_for_card_numbers(clean_url)

    return {
        "url": safe_url,
        "host": host,
        "items": clean_items,
        "total_cents": total_cents,
        "currency": norm_currency,
        "merchant": merchant.strip()[:MAX_MERCHANT_LEN] if merchant and merchant.strip() else None,
        "note": note.strip()[:500] if note and note.strip() else None,
    }


def validate_receipt_request(
    *,
    total_cents: int,
    currency: str = "USD",
    order_id: str | None = None,
    last4: str | None = None,
    confirmation_url: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Validates a purchase receipt matching Quiet Robot's server-side receipt contract."""
    if isinstance(total_cents, bool) or not isinstance(total_cents, int) or total_cents < 0 or total_cents > MAX_PURCHASE_CENTS:
        raise PolicyError(f"total_cents must be an integer between 0 and {MAX_PURCHASE_CENTS}.")
    norm_currency = (currency or "USD").strip().upper()
    if not _CURRENCY_RE.match(norm_currency):
        raise PolicyError(f"currency must be a 3-letter ISO code, got {currency!r}.")
    clean_order = order_id.strip()[:120] if isinstance(order_id, str) and order_id.strip() else None
    clean_note = note.strip()[:500] if isinstance(note, str) and note.strip() else None

    clean_last4: str | None = None
    if last4 is not None and str(last4).strip():
        candidate = str(last4).strip()
        if not _LAST4_RE.match(candidate):
            raise PolicyError("last4 must be exactly four digits (e.g. '4242').")
        clean_last4 = candidate

    clean_conf_url: str | None = None
    if confirmation_url is not None and str(confirmation_url).strip():
        raw_url = str(confirmation_url).strip()
        parsed = urlsplit(raw_url)
        if parsed.scheme.lower() in ALLOWED_SCHEMES and parsed.hostname and len(raw_url) <= MAX_PURCHASE_URL_LEN:
            if parsed.username is None and parsed.password is None:
                clean_conf_url = raw_url

    if clean_conf_url is not None and contains_card_number(clean_conf_url):
        clean_conf_url = _sanitize_url_for_card_numbers(clean_conf_url)

    for label, text in (("order_id", clean_order), ("note", clean_note)):
        if text and contains_card_number(text):
            raise PolicyError(f"Refused: {label} looks like it contains a payment card number.")

    return {
        "total_cents": total_cents,
        "currency": norm_currency,
        "order_id": clean_order,
        "last4": clean_last4,
        "confirmation_url": clean_conf_url,
        "note": clean_note,
    }
