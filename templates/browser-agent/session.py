"""Governed browser session running inside one Quiet Robot Firecracker microVM.

Uses the official `browser-agent` template (warm qr-browser on CDP 127.0.0.1:9222,
qr-live on port 9300, Playwright + Chrome DevTools MCP) and enforces fail-closed
domain allowlists, sandboxed file staging, runtime-observed verification facts,
browser identity preflight, optional host-planned humanized input, saved logins,
human help handoffs, and budget-gated Privacy card checkout.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import json
from pathlib import Path
import time
from typing import Any, Callable, Sequence
from urllib.parse import urlsplit

from human_input import HumanInputPlanner, MAX_HUMANIZED_TEXT_LEN
from ledger import VerificationLedger, utc_now_iso
from policy import (
    BudgetConfig,
    CardConfig,
    MAX_SCREENSHOT_CHARS,
    PolicyError,
    contains_card_number,
    is_host_allowed,
    normalize_allowlist,
    normalize_local_staged_name,
    resolve_staged_remote_path,
    sanitize_staged_name,
    sanitize_task_id,
    validate_element_uid,
    validate_navigation_url,
    validate_purchase_request,
    validate_receipt_request,
)
from runtime_script import RUNTIME_BOOTSTRAP_CODE

_MAX_ERROR_CHARS = 500
_HUMANIZABLE_INPUT_TYPES = frozenset({"", "text", "search", "email", "tel", "url", "password"})
_IDENTITY_FIELDS = ("configured", "consistent", "presents", "leaves", "expected", "notes")
_NOTHING_TYPED_CARD_ERRORS = frozenset({
    "invalid_request",
    "not_found",
    "card_not_found",
    "card_service_error",
    "same_sandbox",
    "wrong_site",
    "spend_blocked",
    "approval_required",
})


@dataclass(frozen=True)
class SessionConfig:
    """Configuration for one isolated browser microVM session."""

    template: str = "browser-agent"
    cpus: int = 2
    memory_mb: int = 4096
    timeout_sec: int = 1800
    allow_domains: tuple[str, ...] = ()
    browser_login: str | None = None
    browser_mode: str = "chrome"
    proxy: str | None = None
    residential: str | None = None
    signed: bool = False
    timezone: str | None = None
    locale: str | None = None
    screen: str | None = None
    budget: BudgetConfig | None = None
    card: CardConfig | None = None
    expose_live: bool = False
    allow_unmanaged_browser: bool = False
    humanize: bool = False
    output_dir: Path = field(default_factory=lambda: Path("shots"))
    task_id: str = "task-1"

    def build_create_kwargs(self) -> dict[str, Any]:
        """Builds kwargs for Sandboxes.create() matching the Python SDK contract."""
        egress: dict[str, Any]
        if self.allow_domains:
            egress = {"mode": "allowlist", "allow": list(self.allow_domains)}
        else:
            egress = {"mode": "open"}

        browser_opts: dict[str, Any] = {"mode": self.browser_mode}
        if self.proxy:
            browser_opts["proxy"] = self.proxy
        if self.residential:
            browser_opts["residential"] = self.residential
        if self.signed:
            browser_opts["signed"] = True
        if self.timezone:
            browser_opts["timezone"] = self.timezone
        if self.locale:
            browser_opts["locale"] = self.locale
        if self.screen:
            browser_opts["screen"] = self.screen

        kwargs: dict[str, Any] = {
            "template": self.template,
            "timeout_sec": self.timeout_sec,
            "cpus": self.cpus,
            "memory_mb": self.memory_mb,
            "egress": egress,
            "browser": browser_opts,
            "metadata": {"template": "browser-agent", "task_id": self.task_id},
        }
        if self.browser_login:
            kwargs["browser_login"] = self.browser_login
        return kwargs


def _validate_unmanaged_opt_in(cfg: SessionConfig) -> None:
    if not cfg.allow_unmanaged_browser:
        return
    if cfg.browser_mode != "light":
        raise PolicyError("allow_unmanaged_browser is only permitted with browser_mode='light'.")
    disallowed = [
        name
        for name, val in (
            ("browser_login", cfg.browser_login),
            ("proxy", cfg.proxy),
            ("residential", cfg.residential),
            ("signed", cfg.signed),
            ("timezone", cfg.timezone),
            ("locale", cfg.locale),
            ("screen", cfg.screen),
            ("budget", cfg.budget),
            ("card", cfg.card),
        )
        if val
    ]
    if disallowed:
        raise PolicyError(
            "allow_unmanaged_browser cannot be combined with managed browser features: "
            + ", ".join(disallowed)
        )


_MAX_HELP_URL_CHARS = 2000
_MAX_EXEC_TIMEOUT_MS = 300_000


def _is_kernel_exec_timeout(res: Any) -> bool:
    if not isinstance(res, dict):
        return False
    execution = res.get("execution")
    if isinstance(execution, dict) and execution.get("timedOut") is True:
        return True
    err = res.get("error")
    if isinstance(err, dict):
        code = str(err.get("code") or "").lower()
        if code in ("timeout", "exec_timeout", "gateway_timeout"):
            return True
    return False


def _is_transport_timeout_exc(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    code = str(getattr(exc, "code", "") or "").lower()
    if code in ("timeout", "exec_timeout", "gateway_timeout"):
        return True
    status = getattr(exc, "status", None)
    return status in (408, 504)


def _planned_delay_ms(
    *,
    mouse_plan: Sequence[Sequence[Any]] | None = None,
    typing_plan: Sequence[Sequence[Any]] | None = None,
    scroll_plan: Sequence[Sequence[Any]] | None = None,
) -> int:
    total = 0.0
    for step in mouse_plan or ():
        if len(step) >= 3:
            total += max(0.0, float(step[2]))
    for step in typing_plan or ():
        if len(step) >= 3:
            total += max(0.0, float(step[2]))
    for step in scroll_plan or ():
        if len(step) >= 2:
            total += max(0.0, float(step[1]))
    return int(total)


def _timeout_for_delay_ms(planned_ms: int) -> int:
    return min(_MAX_EXEC_TIMEOUT_MS, max(45_000, int(planned_ms) + 30_000))


def _sanitize_help_url(raw_url: str) -> str | None:
    if not raw_url or len(raw_url) > _MAX_HELP_URL_CHARS:
        return None
    try:
        clean_url, _host = validate_navigation_url(raw_url)
    except PolicyError:
        return None
    return clean_url if len(clean_url) <= _MAX_HELP_URL_CHARS else None


class BrowserSession:
    """Lifecycle + governed action facade over one Quiet Robot browser sandbox."""

    def __init__(
        self,
        qr_client: Any,
        config: SessionConfig,
        *,
        clock: Callable[[], str] = utc_now_iso,
        log: Callable[[str], None] | None = None,
        planner: HumanInputPlanner | None = None,
    ) -> None:
        self._qr = qr_client
        self.config = SessionConfig(
            **{
                **config.__dict__,
                "allow_domains": normalize_allowlist(config.allow_domains),
                "task_id": sanitize_task_id(config.task_id),
            }
        )
        _validate_unmanaged_opt_in(self.config)
        self._log = log or (lambda _msg: None)
        self._planner: HumanInputPlanner | None = planner
        if self.config.humanize and self._planner is None:
            self._planner = HumanInputPlanner(seed=self.config.task_id)
        self.ledger = VerificationLedger(clock=clock)
        self._sbx: Any = None
        self._closed_sbx: Any = None
        self.live_url: str | None = None
        self._shot_seq = 0
        self._staged_files: dict[str, str] = {}
        self._approved_purchases: dict[str, dict[str, Any]] = {}
        self._card_filled_in_session = False
        self._sensitive_input_entered = False
        self._last_observed: dict[str, Any] = {}

    @property
    def sandbox_id(self) -> str:
        if self._sbx is None:
            raise RuntimeError("BrowserSession has not been started.")
        return str(self._sbx.id)

    @property
    def staged_files(self) -> tuple[str, ...]:
        return tuple(sorted(self._staged_files))

    def _run_code(self, code: str, *, timeout_ms: int) -> dict[str, Any]:
        if self._sbx is None:
            raise RuntimeError("BrowserSession is not running.")
        try:
            return self._sbx.run_code(code, timeout_ms=timeout_ms)
        except TypeError:
            return self._sbx.run_code(code)

    def _check_browser_identity(self) -> None:
        """Runs non-fatal preflight check comparing browser timezone/locale against its network exit."""
        probe = getattr(self._sbx, "browser_identity", None)
        if not callable(probe):
            self.ledger.browser_identity = {"status": "unavailable", "reason": "sdk"}
            return
        try:
            raw = probe()
        except Exception as exc:
            self.ledger.browser_identity = {
                "status": "unavailable",
                "reason": str(getattr(exc, "code", None) or type(exc).__name__),
            }
            return
        if not isinstance(raw, dict):
            self.ledger.browser_identity = {"status": "unavailable", "reason": "shape"}
            return
        facts = {k: raw[k] for k in _IDENTITY_FIELDS if k in raw}
        consistent = facts.get("consistent")
        status = "ok" if consistent is True else "mismatch" if consistent is False else "unknown"
        self.ledger.browser_identity = {"status": status, **facts}
        if consistent is False:
            notes = facts.get("notes") or []
            detail = "; ".join(str(n) for n in notes)[:_MAX_ERROR_CHARS] or json.dumps(facts, default=str)[:_MAX_ERROR_CHARS]
            self.ledger.record(action="browser_identity", status="warning", detail=detail)
            self._log(f"[{self.config.task_id}] WARNING: browser identity mismatch: {detail}")

    def _extend_timeout_for_wait(self) -> None:
        """Best-effort deadline extension before blocking human approval/help waits."""
        if self._sbx is None or self.config.timeout_sec >= 3600:
            return
        setter = getattr(self._sbx, "set_timeout", None)
        if not callable(setter):
            return
        try:
            setter(3600)
        except Exception as exc:
            self._log(f"[{self.config.task_id}] note: could not extend sandbox timeout: {str(exc)[:160]}")

    def start(self) -> "BrowserSession":
        """Starts the browser-agent microVM, applies budget, boots warm CDP controller, and checks identity."""
        self.config.output_dir.mkdir(parents=True, exist_ok=True)
        self._sbx = self._qr.create(**self.config.build_create_kwargs())
        self._log(f"[{self.config.task_id}] sandbox {self._sbx.id} started ({self.config.template})")

        # Context managers do not call __exit__ if __enter__/start raises, so clean up
        # the created microVM on any post-create setup failure.
        try:
            if self.config.budget is not None:
                setter = getattr(self._sbx, "set_browser_budget", None)
                if not callable(setter):
                    raise RuntimeError(
                        "quietrobot-sandboxes>=0.5.2 is required for purchase budgets and card fill "
                        "(run: pip install -U quietrobot-sandboxes, or pip install -e ../../python from a source checkout)."
                    )
                b = self.config.budget
                setter(
                    limit_cents=b.limit_cents,
                    merchants=list(b.merchants),
                    other_merchants=b.other_merchants,
                )
                self._log(
                    f"[{self.config.task_id}] purchase budget set: limit=${b.limit_cents / 100:.2f} "
                    "(every purchase waits for human approval)"
                )

            if self.config.expose_live:
                self.ensure_live_url()

            boot_prefix = (
                f"_QR_BOOT_ALLOW_UNMANAGED = {self.config.allow_unmanaged_browser!r}\n"
                f"_QR_BOOT_HAS_SAVED_LOGIN = {bool(self.config.browser_login)!r}\n"
            )
            boot = self._run_code(boot_prefix + RUNTIME_BOOTSTRAP_CODE, timeout_ms=90_000)
            if boot.get("error"):
                err = boot["error"]
                err_val = err.get("value") if isinstance(err, dict) else err
                raise RuntimeError(f"Browser controller failed to start: {str(err_val)[:_MAX_ERROR_CHARS]}")
            lines = [line for line in (boot.get("stdout") or "").splitlines() if line.strip()]
            if not lines:
                raise RuntimeError("Browser controller exited without printing a ready line.")
            try:
                ready = json.loads(lines[-1])
            except ValueError as exc:
                raise RuntimeError(f"Browser controller returned invalid ready JSON: {exc}") from exc
            if not isinstance(ready, dict) or not ready.get("ready"):
                raise RuntimeError(f"Browser controller did not report ready: {str(ready)[:200]}")
            warm_cdp = bool(ready.get("warm_cdp"))
            if not warm_cdp and not self.config.allow_unmanaged_browser:
                raise RuntimeError(
                    "Warm qr-browser CDP unavailable; refusing unmanaged fallback browser."
                )
            self.ledger.warm_cdp = warm_cdp
            self._check_browser_identity()
        except BaseException:
            self.close()
            raise
        return self

    def close(self) -> None:
        """Destroys the microVM if started. Safe to call multiple times."""
        if self._sbx is not None:
            sbx = self._sbx
            self._sbx = None
            self._closed_sbx = sbx
            try:
                sbx.destroy()
            except Exception as exc:
                self._log(
                    f"[{self.config.task_id}] warning: sandbox cleanup failed: "
                    f"{str(exc)[:_MAX_ERROR_CHARS]}"
                )

    def __enter__(self) -> "BrowserSession":
        return self.start()

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def ensure_live_url(self) -> str | None:
        """Exposes port 9300 (qr-live) privately so a person can Watch live and Take control."""
        if self.live_url:
            return self.live_url
        if self._sbx is None:
            return None
        exposed = self._sbx.ports.expose(9300, access="private")
        self.live_url = exposed.get("shareUrl") or exposed.get("url")
        if self.live_url:
            self._log(f"[{self.config.task_id}] watch live: {self.live_url}")
        return self.live_url

    def stage_file(self, local_path: str | Path, *, remote_name: str | None = None) -> str:
        """Copies a host file into the sandbox's restricted staging directory for upload_file."""
        if self._sbx is None:
            raise RuntimeError("BrowserSession must be started before staging files.")
        src = Path(local_path)
        if not src.is_file():
            raise PolicyError(f"Cannot stage {str(src)!r}: file does not exist.")
        max_bytes = 25 * 1024 * 1024
        size = src.stat().st_size
        if size > max_bytes:
            raise PolicyError(f"Cannot stage {src.name!r}: size {size} exceeds 25 MiB limit.")
        name = sanitize_staged_name(remote_name) if remote_name is not None else normalize_local_staged_name(src.name)
        if name in self._staged_files:
            raise PolicyError(f"Staged filename collision for {name!r}; pass a unique remote_name.")
        remote_path = resolve_staged_remote_path(name)
        # The sandbox files API creates parent directories automatically without needing exec.
        self._sbx.files.write(remote_path, src.read_bytes())
        self._staged_files[name] = remote_path
        self.ledger.record(action="stage_file", detail=f"staged {name}")
        return name

    # ---------- low-level dispatch to sandbox browser controller ----------

    def _remove_sandbox_file(self, path: str) -> None:
        if self._sbx is None:
            return
        remover = getattr(self._sbx.files, "remove", None)
        if callable(remover):
            try:
                remover(path)
            except Exception:
                pass

    def _read_sandbox_bytes(self, path: str) -> bytes:
        if self._sbx is None:
            raise RuntimeError("BrowserSession is not running.")
        return bytes(self._sbx.files.read(path))

    def _call(
        self,
        op: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_ms: int | None = None,
    ) -> dict[str, Any]:
        if self._sbx is None:
            raise RuntimeError("BrowserSession is not running.")
        params_dict = params or {}
        if timeout_ms is None:
            op_timeout = int(params_dict.get("timeout_ms") or 30_000)
            timeout_ms = max(45_000, op_timeout + 15_000)
        payload = json.dumps(params_dict)
        code = f"import json\n_qr_emit(_qr_dispatch({op!r}, json.loads({payload!r})))"
        try:
            res = self._run_code(code, timeout_ms=timeout_ms)
        except Exception as exc:
            err_msg = str(exc)[:_MAX_ERROR_CHARS]
            if _is_transport_timeout_exc(exc):
                self.close()
                return {"ok": False, "error": f"Browser kernel timed out ({err_msg}); session closed."}
            return {"ok": False, "error": err_msg}

        if _is_kernel_exec_timeout(res):
            raw_err = res.get("error")
            err_val = raw_err.get("value") if isinstance(raw_err, dict) else raw_err
            err_msg = str(err_val or "execution timed out")[:_MAX_ERROR_CHARS]
            self.close()
            return {"ok": False, "error": f"Browser kernel timed out ({err_msg}); session closed."}

        if res.get("error"):
            raw_err = res["error"]
            err_val = raw_err.get("value") if isinstance(raw_err, dict) else raw_err
            err_msg = str(err_val or raw_err)[:_MAX_ERROR_CHARS]
            return {"ok": False, "error": err_msg}

        lines = [line for line in (res.get("stdout") or "").splitlines() if line.strip()]
        if not lines:
            return {"ok": False, "error": "Browser controller returned no output."}
        try:
            data = json.loads(lines[-1])
        except ValueError as exc:
            return {"ok": False, "error": f"Invalid controller response: {str(exc)[:200]}"}

        if isinstance(data, dict) and isinstance(data.get("_overflow_path"), str):
            overflow_path = data["_overflow_path"]
            try:
                raw_json = self._read_sandbox_bytes(overflow_path).decode("utf-8")
                data = json.loads(raw_json)
            except Exception as exc:
                return {"ok": False, "error": f"Failed to read controller response file: {str(exc)[:200]}"}
            finally:
                self._remove_sandbox_file(overflow_path)

        if not isinstance(data, dict):
            return {"ok": False, "error": "Controller response was not a JSON object."}
        if isinstance(data.get("observed"), dict):
            self._last_observed = data["observed"]
        return data

    def _fetch_screenshot_bytes(self, res: dict[str, Any]) -> tuple[bytes | None, str | None]:
        """Reads raw screenshot bytes from the sandbox temp file and removes the sandbox copy."""
        if not res.get("ok"):
            return None, str(res.get("error") or "Screenshot capture failed.")
        image_path = res.get("image_path")
        if isinstance(image_path, str) and image_path:
            try:
                raw = self._read_sandbox_bytes(image_path)
            except Exception as exc:
                return None, f"Failed to read screenshot file: {str(exc)[:200]}"
            finally:
                self._remove_sandbox_file(image_path)
            if not raw:
                return None, "Captured screenshot file was empty."
            return raw, None
        return None, "Screenshot controller returned no image_path."

    def _plan_mouse_for_uid(
        self,
        uid: str,
        page_id: int | None,
    ) -> tuple[list[list[Any]] | None, dict[str, float] | None, str, str, str | None]:
        """Locates uid on the page and computes a humanized mouse path on the host."""
        if self._planner is None:
            return None, None, "", "", None
        loc_res = self._call("locate", {"uid": uid, "page_id": page_id})
        if not loc_res.get("ok") or not isinstance(loc_res.get("box"), dict):
            return None, None, "", "", "humanize_locate_fallback"
        box = loc_res["box"]
        mouse = loc_res.get("mouse") or [120.0, 120.0]
        try:
            mouse_plan, position = self._planner.plan_mouse(mouse, box)
        except Exception:
            return None, None, "", "", "humanize_plan_fallback"
        return mouse_plan, position, str(loc_res.get("tag") or ""), str(loc_res.get("input_type") or ""), None

    def _record_observed(
        self,
        action: str,
        result: dict[str, Any],
        *,
        screenshot_path: str | None = None,
        screenshot_bytes: bytes | None = None,
        detail: str | None = None,
    ) -> dict[str, Any]:
        obs = result.get("observed") or self._last_observed or {}
        url = str(obs.get("url") or "")
        title = str(obs.get("title") or "")
        page_id = obs.get("page_id")
        isolated_context = obs.get("isolated_context")
        off_allowlist = False
        if url and self.config.allow_domains:
            parsed = urlsplit(url)
            if parsed.scheme.lower() in ("http", "https") and parsed.hostname:
                off_allowlist = not is_host_allowed(parsed.hostname, self.config.allow_domains)
        status = "ok" if result.get("ok", True) else "error"
        self.ledger.record(
            action=action,
            url=url,
            title=title,
            status=status,
            page_id=page_id,
            isolated_context=isolated_context,
            off_allowlist=off_allowlist,
            screenshot_path=screenshot_path,
            screenshot_bytes=screenshot_bytes,
            detail=(detail or result.get("error") or "")[:_MAX_ERROR_CHARS] or None,
        )
        if off_allowlist:
            result = dict(result)
            result["policy_warning"] = (
                f"Host-observed URL {url!r} landed outside allowlist ({', '.join(self.config.allow_domains)})."
            )
        return result

    # ---------- navigation & DevTools-inspired page actions ----------

    def list_pages(self) -> dict[str, Any]:
        res = self._call("list_pages")
        self.ledger.record(
            action="list_pages",
            status="ok" if res.get("ok") else "error",
            detail=res.get("error"),
        )
        return res

    def new_page(
        self,
        url: str | None = None,
        *,
        isolated_context: str | None = None,
        include_snapshot: bool = True,
    ) -> dict[str, Any]:
        clean_url: str | None = None
        if url:
            try:
                clean_url, _host = validate_navigation_url(url, self.config.allow_domains)
            except PolicyError as exc:
                self.ledger.record(action="new_page", url=url, status="blocked", detail=str(exc))
                return {"ok": False, "error": str(exc), "blocked": True}
        res = self._call(
            "new_page",
            {
                "url": clean_url,
                "isolated_context": isolated_context,
                "include_snapshot": include_snapshot,
            },
        )
        return self._record_observed("new_page", res)

    def select_page(self, page_id: int) -> dict[str, Any]:
        res = self._call("select_page", {"page_id": page_id})
        return self._record_observed("select_page", res)

    def close_page(self, page_id: int) -> dict[str, Any]:
        res = self._call("close_page", {"page_id": page_id})
        self.ledger.record(
            action="close_page",
            page_id=page_id,
            status="ok" if res.get("ok") else "error",
            detail=res.get("error"),
        )
        return res

    def navigate_page(
        self,
        *,
        url: str | None = None,
        nav_type: str = "url",
        page_id: int | None = None,
        include_snapshot: bool = True,
    ) -> dict[str, Any]:
        if nav_type not in ("url", "reload", "back", "forward"):
            msg = f"Unsupported nav_type {nav_type!r}: use 'url', 'reload', 'back', or 'forward'."
            self.ledger.record(action="navigate_page", page_id=page_id, status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}
        clean_url: str | None = None
        if nav_type == "url":
            try:
                clean_url, _host = validate_navigation_url(url or "", self.config.allow_domains)
            except PolicyError as exc:
                self.ledger.record(
                    action="navigate_page",
                    url=url or "",
                    page_id=page_id,
                    status="blocked",
                    detail=str(exc),
                )
                return {"ok": False, "error": str(exc), "blocked": True}
        res = self._call(
            "navigate_page",
            {
                "type": nav_type,
                "url": clean_url,
                "page_id": page_id,
                "include_snapshot": include_snapshot,
            },
        )
        return self._record_observed("navigate_page", res)

    def take_snapshot(
        self,
        *,
        page_id: int | None = None,
        verbose: bool = False,
        max_nodes: int = 180,
    ) -> dict[str, Any]:
        res = self._call("take_snapshot", {"page_id": page_id, "verbose": verbose, "max_nodes": max_nodes})
        return self._record_observed("take_snapshot", res)

    def click(
        self,
        uid: str,
        *,
        page_id: int | None = None,
        dbl_click: bool = False,
        include_snapshot: bool = False,
    ) -> dict[str, Any]:
        try:
            clean_uid = validate_element_uid(uid)
        except PolicyError as exc:
            self.ledger.record(action="click", page_id=page_id, status="blocked", detail=str(exc))
            return {"ok": False, "error": str(exc), "blocked": True}
        params: dict[str, Any] = {
            "uid": clean_uid,
            "page_id": page_id,
            "dbl_click": dbl_click,
            "include_snapshot": include_snapshot,
        }
        note: str | None = None
        if self._planner is not None:
            mouse_plan, position, _tag, _itype, note = self._plan_mouse_for_uid(clean_uid, page_id)
            if mouse_plan:
                params["mouse_plan"] = mouse_plan
                params["position"] = position
        planned_ms = _planned_delay_ms(mouse_plan=params.get("mouse_plan"))
        res = self._call("click", params, timeout_ms=_timeout_for_delay_ms(planned_ms) if planned_ms else None)
        detail = f"uid={clean_uid}" + (f" ({note})" if note else "")
        return self._record_observed("click", res, detail=detail)

    def hover(self, uid: str, *, page_id: int | None = None, include_snapshot: bool = False) -> dict[str, Any]:
        try:
            clean_uid = validate_element_uid(uid)
        except PolicyError as exc:
            self.ledger.record(action="hover", page_id=page_id, status="blocked", detail=str(exc))
            return {"ok": False, "error": str(exc), "blocked": True}
        params: dict[str, Any] = {"uid": clean_uid, "page_id": page_id, "include_snapshot": include_snapshot}
        note: str | None = None
        if self._planner is not None:
            mouse_plan, position, _tag, _itype, note = self._plan_mouse_for_uid(clean_uid, page_id)
            if mouse_plan:
                params["mouse_plan"] = mouse_plan
                params["position"] = position
        planned_ms = _planned_delay_ms(mouse_plan=params.get("mouse_plan"))
        res = self._call("hover", params, timeout_ms=_timeout_for_delay_ms(planned_ms) if planned_ms else None)
        detail = f"uid={clean_uid}" + (f" ({note})" if note else "")
        return self._record_observed("hover", res, detail=detail)

    def scroll(
        self,
        delta_y: int = 500,
        *,
        page_id: int | None = None,
        include_snapshot: bool = False,
    ) -> dict[str, Any]:
        plan: list[list[int]]
        if self._planner is not None:
            try:
                plan = self._planner.plan_scroll(delta_y)
            except Exception:
                plan = [[int(delta_y), 0]]
        else:
            plan = [[int(delta_y), 0]]
        planned_ms = _planned_delay_ms(scroll_plan=plan)
        res = self._call(
            "scroll",
            {"plan": plan, "page_id": page_id, "include_snapshot": include_snapshot},
            timeout_ms=_timeout_for_delay_ms(planned_ms) if planned_ms else None,
        )
        return self._record_observed("scroll", res, detail=f"delta_y={int(delta_y)}")

    def fill(
        self,
        uid: str,
        value: str,
        *,
        page_id: int | None = None,
        include_snapshot: bool = False,
    ) -> dict[str, Any]:
        try:
            clean_uid = validate_element_uid(uid)
        except PolicyError as exc:
            self.ledger.record(action="fill", page_id=page_id, status="blocked", detail=str(exc))
            return {"ok": False, "error": str(exc), "blocked": True}
        text_val = str(value)
        if contains_card_number(text_val):
            msg = "Refused: fill value looks like a payment card number. Use fill_approved_card instead."
            self.ledger.record(action="fill", page_id=page_id, status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}
        params: dict[str, Any] = {
            "uid": clean_uid,
            "value": text_val,
            "page_id": page_id,
            "include_snapshot": include_snapshot,
        }
        note: str | None = None
        if self._planner is not None and 0 < len(text_val) <= MAX_HUMANIZED_TEXT_LEN:
            mouse_plan, position, tag, itype, note = self._plan_mouse_for_uid(clean_uid, page_id)
            if tag == "textarea" or (tag == "input" and itype in _HUMANIZABLE_INPUT_TYPES):
                try:
                    params["typing_plan"] = self._planner.plan_typing(text_val)
                    if mouse_plan:
                        params["mouse_plan"] = mouse_plan
                        params["position"] = position
                except Exception:
                    note = "humanize_type_fallback"
        planned_ms = _planned_delay_ms(
            mouse_plan=params.get("mouse_plan"),
            typing_plan=params.get("typing_plan"),
        )
        res = self._call("fill", params, timeout_ms=_timeout_for_delay_ms(planned_ms) if planned_ms else None)
        detail = f"uid={clean_uid}" + (f" ({note})" if note else "")
        return self._record_observed("fill", res, detail=detail)

    def fill_form(
        self,
        elements: Sequence[dict[str, str]],
        *,
        page_id: int | None = None,
        include_snapshot: bool = False,
    ) -> dict[str, Any]:
        cleaned: list[dict[str, Any]] = []
        total_planned_ms = 0
        for idx, item in enumerate(elements):
            if not isinstance(item, dict) or not isinstance(item.get("uid"), str) or "value" not in item:
                msg = f"fill_form element at index {idx} must be a dict with valid 'uid' and 'value'."
                self.ledger.record(action="fill_form", status="error", detail=msg)
                return {"ok": False, "error": msg}
            try:
                clean_uid = validate_element_uid(item["uid"])
            except PolicyError as exc:
                self.ledger.record(action="fill_form", status="blocked", detail=str(exc))
                return {"ok": False, "error": str(exc), "blocked": True}
            val = str(item["value"])
            if contains_card_number(val):
                msg = "Refused: fill_form value looks like a payment card number. Use fill_approved_card instead."
                self.ledger.record(action="fill_form", status="blocked", detail=msg)
                return {"ok": False, "error": msg, "blocked": True}
            entry: dict[str, Any] = {"uid": clean_uid, "value": val}
            if self._planner is not None and 0 < len(val) <= MAX_HUMANIZED_TEXT_LEN:
                mouse_plan, position, tag, itype, _note = self._plan_mouse_for_uid(clean_uid, page_id)
                if tag == "textarea" or (tag == "input" and itype in _HUMANIZABLE_INPUT_TYPES):
                    try:
                        entry["typing_plan"] = self._planner.plan_typing(val)
                        if mouse_plan:
                            entry["mouse_plan"] = mouse_plan
                            entry["position"] = position
                    except Exception:
                        pass
            total_planned_ms += _planned_delay_ms(
                mouse_plan=entry.get("mouse_plan"),
                typing_plan=entry.get("typing_plan"),
            )
            cleaned.append(entry)
        field_budget_ms = max(30_000, len(cleaned) * 12_000)
        form_timeout_ms = min(_MAX_EXEC_TIMEOUT_MS, max(45_000, total_planned_ms + field_budget_ms))
        res = self._call(
            "fill_form",
            {"elements": cleaned, "page_id": page_id, "include_snapshot": include_snapshot},
            timeout_ms=form_timeout_ms,
        )
        return self._record_observed("fill_form", res, detail=f"fields={len(cleaned)}")

    def press_key(
        self,
        key: str,
        *,
        page_id: int | None = None,
        include_snapshot: bool = False,
    ) -> dict[str, Any]:
        res = self._call("press_key", {"key": key, "page_id": page_id, "include_snapshot": include_snapshot})
        return self._record_observed("press_key", res, detail=f"key={key}")

    def wait_for(
        self,
        texts: Sequence[str] = (),
        *,
        page_id: int | None = None,
        timeout_ms: int = 10000,
    ) -> dict[str, Any]:
        res = self._call("wait_for", {"texts": list(texts), "page_id": page_id, "timeout_ms": timeout_ms})
        return self._record_observed("wait_for", res)

    def handle_dialog(
        self,
        action: str = "accept",
        *,
        prompt_text: str | None = None,
        page_id: int | None = None,
    ) -> dict[str, Any]:
        res = self._call(
            "handle_dialog",
            {"action": action, "prompt_text": prompt_text, "page_id": page_id},
        )
        return self._record_observed("handle_dialog", res, detail=action)

    def upload_file(self, uid: str, filename: str, *, page_id: int | None = None) -> dict[str, Any]:
        """Uploads a previously host-staged file into a file input element (fail-closed)."""
        try:
            clean_uid = validate_element_uid(uid)
            safe = sanitize_staged_name(filename)
        except PolicyError as exc:
            self.ledger.record(action="upload_file", status="blocked", detail=str(exc))
            return {"ok": False, "error": str(exc), "blocked": True}
        remote_path = self._staged_files.get(safe)
        if not remote_path:
            msg = (
                f"File {safe!r} is not staged. Staged files: {list(self._staged_files) or 'none'}."
            )
            self.ledger.record(action="upload_file", status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}
        res = self._call("upload_file", {"uid": clean_uid, "remote_path": remote_path, "page_id": page_id})
        return self._record_observed("upload_file", res, detail=safe)

    def list_network_requests(
        self,
        *,
        page_id: int | None = None,
        resource_types: Sequence[str] = (),
        limit: int = 40,
    ) -> dict[str, Any]:
        res = self._call(
            "list_network_requests",
            {"page_id": page_id, "resource_types": list(resource_types), "limit": limit},
        )
        return self._record_observed("list_network_requests", res)

    def get_network_request(self, reqid: int, *, page_id: int | None = None) -> dict[str, Any]:
        res = self._call("get_network_request", {"reqid": reqid, "page_id": page_id})
        return self._record_observed("get_network_request", res, detail=f"reqid={reqid}")

    def list_console_messages(
        self,
        *,
        page_id: int | None = None,
        types: Sequence[str] = (),
        limit: int = 40,
    ) -> dict[str, Any]:
        res = self._call(
            "list_console_messages",
            {"page_id": page_id, "types": list(types), "limit": limit},
        )
        return self._record_observed("list_console_messages", res)

    def get_css_styles(
        self,
        uid: str,
        *,
        properties: Sequence[str] = (),
        page_id: int | None = None,
    ) -> dict[str, Any]:
        try:
            clean_uid = validate_element_uid(uid)
        except PolicyError as exc:
            self.ledger.record(action="get_css_styles", page_id=page_id, status="blocked", detail=str(exc))
            return {"ok": False, "error": str(exc), "blocked": True}
        res = self._call(
            "get_css_styles",
            {"uid": clean_uid, "properties": list(properties), "page_id": page_id},
        )
        return self._record_observed("get_css_styles", res, detail=f"uid={clean_uid}")

    def evaluate_script(self, function: str, *, page_id: int | None = None) -> dict[str, Any]:
        if (
            self.config.card is not None
            or self.config.budget is not None
            or self.config.browser_login is not None
            or self.config.expose_live
        ):
            msg = "evaluate_script is disabled in sessions configured with Watch live, saved logins, purchase budgets, or payment cards."
            self.ledger.record(action="evaluate_script", page_id=page_id, status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}
        if self._card_filled_in_session or self._sensitive_input_entered:
            msg = "evaluate_script is disabled after a credential fill, human handoff, or card fill in this session."
            self.ledger.record(action="evaluate_script", page_id=page_id, status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}
        res = self._call("evaluate_script", {"function": function, "page_id": page_id, "timeout_ms": 10_000})
        if res.get("ok") and "result" in res:
            serialized = json.dumps(res["result"], ensure_ascii=False)
            if contains_card_number(serialized):
                msg = "Refused: evaluate_script output looked like it contained a payment card number."
                self.ledger.record(action="evaluate_script", page_id=page_id, status="blocked", detail=msg)
                return {"ok": False, "error": msg, "blocked": True}
        return self._record_observed("evaluate_script", res)

    def take_screenshot(
        self,
        *,
        page_id: int | None = None,
        uid: str | None = None,
        full_page: bool = False,
        fmt: str = "jpeg",
        quality: int = 80,
    ) -> dict[str, Any]:
        clean_uid: str | None = None
        if uid is not None:
            try:
                clean_uid = validate_element_uid(uid)
            except PolicyError as exc:
                self.ledger.record(action="take_screenshot", page_id=page_id, status="blocked", detail=str(exc))
                return {"ok": False, "error": str(exc), "blocked": True}
        res = self._call(
            "take_screenshot",
            {"page_id": page_id, "uid": clean_uid, "full_page": full_page, "format": fmt, "quality": quality},
        )
        raw_bytes, err = self._fetch_screenshot_bytes(res)
        if err or raw_bytes is None:
            return self._record_observed("take_screenshot", {"ok": False, "error": err, "observed": res.get("observed", {})})
        ext = "jpg" if res.get("format") == "jpeg" else "png"
        self._shot_seq += 1
        shot_path = self.config.output_dir / f"{self.config.task_id}-{self._shot_seq:02d}.{ext}"
        shot_path.write_bytes(raw_bytes)
        # Never return raw base64 into LLM text context; return host path + digest.
        compact = {
            "ok": True,
            "path": str(shot_path),
            "bytes": len(raw_bytes),
            "observed": res.get("observed", {}),
        }
        return self._record_observed(
            "take_screenshot",
            compact,
            screenshot_path=str(shot_path),
            screenshot_bytes=raw_bytes,
        )

    # ---------- governed Quiet Robot handoffs (vault, help, funded checkout) ----------

    def fill_login(self, login: str, *, submit: bool = True) -> dict[str, Any]:
        """Server-side credential vault fill: types username/password/TOTP without exposing secrets."""
        if self._sbx is None:
            raise RuntimeError("BrowserSession is not running.")
        # Lock out evaluate_script before attempting fill so a failed or partial fill cannot leak credentials.
        self._sensitive_input_entered = True
        try:
            res = self._sbx.fill_login(login, submit=submit)
        except Exception as exc:
            self.ledger.record(
                action="fill_login",
                url=str(self._last_observed.get("url") or ""),
                status="error",
                detail=str(exc)[:_MAX_ERROR_CHARS],
            )
            return {"ok": False, "error": str(exc)[:_MAX_ERROR_CHARS], "code": getattr(exc, "code", None)}
        self.ledger.record(
            action="fill_login",
            url=str(self._last_observed.get("url") or ""),
            title=str(self._last_observed.get("title") or ""),
            status="handoff",
            detail=f"login={login} filled={res.get('filled', [])}",
        )
        return {"ok": True, "result": res, "observed": self._last_observed}

    def ask_for_help(
        self,
        *,
        reason: str = "captcha",
        message: str,
        wait_sec: float = 1800,
    ) -> dict[str, Any]:
        """Pauses for human Take control in Watch live (CAPTCHA, sign-in, 2FA, or native payment)."""
        if self._sbx is None:
            raise RuntimeError("BrowserSession is not running.")
        # A person taking control in Watch live may enter passwords, 2FA, or card numbers.
        self._sensitive_input_entered = True
        self._extend_timeout_for_wait()
        live = self.ensure_live_url()
        observed_url = str(self._last_observed.get("url") or "")
        help_url = _sanitize_help_url(observed_url)
        for approved in self._approved_purchases.values():
            approved["help_ran"] = True
        try:
            res = self._sbx.ask_for_help(reason=reason, message=message, url=help_url, wait_sec=wait_sec)
        except Exception as exc:
            self.ledger.record(
                action="ask_for_help",
                url=observed_url,
                status="error",
                detail=str(exc)[:_MAX_ERROR_CHARS],
            )
            return {
                "ok": False,
                "error": str(exc)[:_MAX_ERROR_CHARS],
                "code": getattr(exc, "code", None),
                "live_url": live,
            }
        self.ledger.record(
            action="ask_for_help",
            url=observed_url,
            title=str(self._last_observed.get("title") or ""),
            status="handoff",
            detail=f"reason={reason} status={res.get('status')}",
        )
        return {"ok": True, "help": res, "live_url": live, "observed": self._last_observed}

    def browser_budget(self) -> dict[str, Any]:
        """Returns the sandbox's active spending budget and remaining cents."""
        if self._sbx is None:
            raise RuntimeError("BrowserSession is not running.")
        return {"ok": True, "budget": self._sbx.browser_budget(), "has_card": self.config.card is not None}

    def request_purchase(
        self,
        *,
        items: Sequence[dict[str, Any]],
        total_cents: int,
        currency: str = "USD",
        merchant: str | None = None,
        note: str | None = None,
        page_id: int | None = None,
        wait_sec: float = 1800,
    ) -> dict[str, Any]:
        """Step 1 of checkout: submits cart + live checkout screenshot for human approval."""
        if self._sbx is None:
            raise RuntimeError("BrowserSession is not running.")
        if self.config.budget is None:
            msg = "Purchases are disabled for this session (no --budget-usd configured)."
            self.ledger.record(action="request_purchase", status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}

        self._extend_timeout_for_wait()
        shot = self._call(
            "take_screenshot",
            {"page_id": page_id, "format": "jpeg", "quality": 80, "full_page": False},
        )
        shot_bytes, shot_err = self._fetch_screenshot_bytes(shot)
        observed = shot.get("observed") if isinstance(shot.get("observed"), dict) else {}
        current_url = str(observed.get("url") or "")
        if shot_err or shot_bytes is None or not current_url:
            msg = f"Refused purchase request: could not capture live checkout screenshot/URL ({shot_err or 'missing URL'})."
            self.ledger.record(action="request_purchase", url=current_url, status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}

        try:
            checked = validate_purchase_request(
                url=current_url,
                items=items,
                total_cents=total_cents,
                currency=currency,
                merchant=merchant,
                note=note,
                allow_domains=self.config.allow_domains,
            )
        except PolicyError as exc:
            self.ledger.record(action="request_purchase", url=current_url, status="blocked", detail=str(exc))
            return {"ok": False, "error": str(exc), "blocked": True}

        shot_b64 = base64.b64encode(shot_bytes).decode("ascii")
        if len(shot_b64) > MAX_SCREENSHOT_CHARS:
            for lower_q in (50, 30):
                retry = self._call(
                    "take_screenshot",
                    {"page_id": page_id, "format": "jpeg", "quality": lower_q, "full_page": False},
                )
                retry_bytes, retry_err = self._fetch_screenshot_bytes(retry)
                if not retry_err and retry_bytes:
                    cand = base64.b64encode(retry_bytes).decode("ascii")
                    shot_bytes = retry_bytes
                    shot_b64 = cand
                    if len(shot_b64) <= MAX_SCREENSHOT_CHARS:
                        break
        self._shot_seq += 1
        shot_path = self.config.output_dir / f"{self.config.task_id}-checkout-{self._shot_seq:02d}.jpg"
        shot_path.write_bytes(shot_bytes)
        shot_path_str = str(shot_path)
        api_screenshot = shot_b64 if len(shot_b64) <= MAX_SCREENSHOT_CHARS else None

        purchase_poller = getattr(self._sbx, "purchase", None)
        use_resilient_poll = callable(purchase_poller) and wait_sec > 0
        try:
            res = self._sbx.request_purchase(
                url=checked["url"],
                items=checked["items"],
                total_cents=checked["total_cents"],
                currency=checked["currency"],
                merchant=checked["merchant"],
                note=checked["note"],
                screenshot=api_screenshot,
                wait_sec=0 if use_resilient_poll else wait_sec,
            )
        except Exception as exc:
            self.ledger.record(
                action="request_purchase",
                url=checked["url"],
                status="error",
                detail=str(exc)[:_MAX_ERROR_CHARS],
            )
            return {"ok": False, "error": str(exc)[:_MAX_ERROR_CHARS], "code": getattr(exc, "code", None)}

        purchase_id = str(res.get("id") or "")
        status = str(res.get("status") or "")
        poll_error: Exception | None = None
        if use_resilient_poll and status == "pending" and purchase_id:
            until = time.monotonic() + float(wait_sec)
            consecutive_errors = 0
            while status == "pending" and time.monotonic() < until:
                wait = max(1, min(55, int(until - time.monotonic() + 0.999)))
                try:
                    res = purchase_poller(purchase_id, wait)
                    status = str(res.get("status") or "")
                    consecutive_errors = 0
                except Exception as exc:
                    consecutive_errors += 1
                    poll_error = exc
                    if consecutive_errors >= 5 or time.monotonic() >= until:
                        break
                    time.sleep(min(2.0, max(0.0, until - time.monotonic())))

        if status == "pending" and purchase_id:
            # Wait expired or polling failed while still pending: cancel so it cannot be approved after the agent moved on.
            cancel_fn = getattr(self._sbx, "cancel_purchase", None)
            if callable(cancel_fn):
                try:
                    cancel_fn(purchase_id)
                except Exception:
                    pass
        if poll_error is not None and status == "pending":
            self.ledger.record(
                action="request_purchase",
                url=checked["url"],
                status="error",
                detail=f"purchase={purchase_id} poll_error={str(poll_error)[:_MAX_ERROR_CHARS]}",
            )
            return {
                "ok": False,
                "error": str(poll_error)[:_MAX_ERROR_CHARS],
                "code": getattr(poll_error, "code", None),
                "purchase_id": purchase_id,
            }
        if status == "approved" and purchase_id:
            self._approved_purchases[purchase_id] = {
                "host": checked["host"],
                "total_cents": checked["total_cents"],
                "currency": checked["currency"],
                "filled": False,
                "maybe_typed": False,
                "help_ran": False,
            }
        self.ledger.record(
            action="request_purchase",
            url=checked["url"],
            title=str(observed.get("title") or ""),
            status="handoff" if status == "approved" else "blocked",
            screenshot_path=shot_path_str,
            screenshot_bytes=shot_bytes,
            detail=f"purchase={purchase_id} status={status} total_cents={checked['total_cents']}",
        )
        return {"ok": status == "approved", "purchase": res, "observed": observed}

    def cancel_purchase(self, purchase_id: str) -> dict[str, Any]:
        """Cancels an unused approved purchase in this session to release its reserved budget."""
        if self._sbx is None:
            raise RuntimeError("BrowserSession is not running.")
        approved = self._approved_purchases.get(purchase_id)
        if not approved:
            msg = f"Purchase {purchase_id!r} is not an active unconsumed approval in this session."
            self.ledger.record(action="cancel_purchase", status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}
        if approved.get("filled") or approved.get("maybe_typed") or approved.get("help_ran"):
            msg = (
                f"Refused to cancel {purchase_id!r}: a card fill attempt or human handoff already ran after approval. "
                "Record the receipt if payment completed."
            )
            self.ledger.record(action="cancel_purchase", status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}
        try:
            res = self._sbx.cancel_purchase(purchase_id)
        except Exception as exc:
            self.ledger.record(action="cancel_purchase", status="error", detail=str(exc)[:_MAX_ERROR_CHARS])
            return {"ok": False, "error": str(exc)[:_MAX_ERROR_CHARS], "code": getattr(exc, "code", None)}
        self._approved_purchases.pop(purchase_id, None)
        self.ledger.record(action="cancel_purchase", status="ok", detail=f"purchase={purchase_id}")
        return {"ok": True, "purchase": res}

    def fill_approved_card(self, purchase_id: str, *, submit: bool = False) -> dict[str, Any]:
        """Step 2 of checkout: server-side Privacy card fill for an approved purchase only."""
        if self._sbx is None:
            raise RuntimeError("BrowserSession is not running.")
        approved = self._approved_purchases.get(purchase_id)
        if not approved:
            msg = f"Purchase {purchase_id!r} is not approved in this session. Call request_purchase first."
            self.ledger.record(action="fill_card", status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}
        if approved.get("filled"):
            msg = f"Purchase {purchase_id!r} already filled a card. Record the receipt instead of filling twice."
            self.ledger.record(action="fill_card", status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}
        if self.config.card is None:
            msg = (
                "No Privacy card configured (set QR_CARD_SECRET and QR_CARD_TOKEN, e.g. via doppler run). "
                "Use ask_for_help so a person can complete payment via Watch live."
            )
            self.ledger.record(action="fill_card", status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}

        # Read the active page directly via observe (without wiping data-qr-uid attributes)
        # and verify no duplicate tab on the approved host could receive the server-side fill.
        live = self._call("observe")
        observed = live.get("observed") if isinstance(live.get("observed"), dict) else {}
        current_url = str(observed.get("url") or "")
        if not live.get("ok") or not current_url:
            msg = "Refused to fill card: the current checkout page URL could not be verified."
            self.ledger.record(action="fill_card", status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}

        parsed = urlsplit(current_url)
        current_host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme.lower() != "https" or current_host != approved["host"]:
            msg = (
                f"Refused to fill card: browser is on {current_url!r}, expected https://{approved['host']}. "
                "Call cancel_purchase and request_purchase again on the new checkout host."
            )
            self.ledger.record(action="fill_card", url=current_url, status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}

        pages_res = self._call("list_pages")
        if not pages_res.get("ok") or not isinstance(pages_res.get("pages"), list):
            msg = (
                "Refused to fill card: could not list open tabs to verify only one tab matches "
                f"https://{approved['host']} ({pages_res.get('error') or 'unknown error'})."
            )
            self.ledger.record(action="fill_card", url=current_url, status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}
        matching_tabs = 0
        for pg_info in pages_res["pages"]:
            p_url = urlsplit(str(pg_info.get("url") or ""))
            p_host = (p_url.hostname or "").lower().rstrip(".")
            if p_url.scheme.lower() == "https" and p_host == approved["host"]:
                matching_tabs += 1
        if matching_tabs > 1:
            msg = (
                f"Refused to fill card: {matching_tabs} open tabs match https://{approved['host']}. "
                "Close extra tabs on that host so only the checkout page remains open."
            )
            self.ledger.record(action="fill_card", url=current_url, status="blocked", detail=msg)
            return {"ok": False, "error": msg, "blocked": True}

        try:
            res = self._sbx.fill_card(
                self.config.card.secret_name,
                self.config.card.card_token,
                sites=[approved["host"]],
                submit=submit,
            )
        except Exception as exc:
            code = getattr(exc, "code", None)
            if code not in _NOTHING_TYPED_CARD_ERRORS:
                self._card_filled_in_session = True
                approved["maybe_typed"] = True
                if submit:
                    approved["filled"] = True
            self.ledger.record(
                action="fill_card",
                url=current_url,
                status="error",
                detail=str(exc)[:_MAX_ERROR_CHARS],
            )
            return {"ok": False, "error": str(exc)[:_MAX_ERROR_CHARS], "code": code}
        approved["filled"] = True
        self._card_filled_in_session = True
        self.ledger.record(
            action="fill_card",
            url=current_url,
            title=str(observed.get("title") or ""),
            status="handoff",
            detail=f"purchase={purchase_id} last4={res.get('last4')} filled={res.get('filled', [])}",
        )
        return {"ok": True, "fill": res, "observed": observed}

    def record_receipt(
        self,
        purchase_id: str,
        *,
        total_cents: int,
        currency: str = "USD",
        order_id: str | None = None,
        last4: str | None = None,
        confirmation_url: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Step 3 of checkout: records the merchant receipt so Quiet Robot flags any overcharge."""
        # The receipt API operates on the server-side purchase record and works even if the VM closed
        # after a post-payment kernel timeout, so fall back to _closed_sbx when available.
        sbx = self._sbx or self._closed_sbx
        if sbx is None:
            raise RuntimeError("BrowserSession is not running.")
        try:
            checked = validate_receipt_request(
                total_cents=total_cents,
                currency=currency,
                order_id=order_id,
                last4=last4,
                confirmation_url=confirmation_url or str(self._last_observed.get("url") or "") or None,
                note=note,
            )
        except PolicyError as exc:
            self.ledger.record(action="purchase_receipt", status="blocked", detail=str(exc))
            return {"ok": False, "error": str(exc), "blocked": True}
        try:
            res = sbx.purchase_receipt(
                purchase_id,
                total_cents=checked["total_cents"],
                currency=checked["currency"],
                order_id=checked["order_id"],
                last4=checked["last4"],
                confirmation_url=checked["confirmation_url"],
                note=checked["note"],
            )
        except Exception as exc:
            self.ledger.record(
                action="purchase_receipt",
                status="error",
                detail=str(exc)[:_MAX_ERROR_CHARS],
            )
            return {"ok": False, "error": str(exc)[:_MAX_ERROR_CHARS], "code": getattr(exc, "code", None)}
        self._approved_purchases.pop(purchase_id, None)
        mismatch = res.get("mismatch")
        self.ledger.record(
            action="purchase_receipt",
            url=str(self._last_observed.get("url") or ""),
            title=str(self._last_observed.get("title") or ""),
            status="warning" if mismatch else "ok",
            detail=f"purchase={purchase_id} order_id={checked['order_id']} mismatch={mismatch}",
        )
        out: dict[str, Any] = {"ok": True, "purchase": res, "observed": self._last_observed}
        if mismatch:
            out["warning"] = str(mismatch)
        return out
