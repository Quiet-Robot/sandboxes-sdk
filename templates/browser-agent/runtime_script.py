"""Persistent in-sandbox browser controller loaded once into the sandbox kernel.

Connects to Quiet Robot's warm qr-browser over CDP (BROWSER_CDP_URL) with retry
and fail-closed attachment (unless unmanaged fallback is explicitly enabled) and
exposes Chrome DevTools-style primitives:
- explicit pageId targeting and clean-slate isolatedContext contexts,
- accessibility/interactive tree snapshots (including open Shadow DOM) with
  ephemeral element uids (e1, e2, ...), redacting password, cc-*, data-qr-masked,
  and Luhn PAN values,
- batched fill_form, click, fill, hover, press_key, scroll, wait_for,
  handle_dialog, upload_file, observe, and locate,
- file-backed screenshots and overflow-safe JSON replies (never truncated by the
  64 KiB stdout cap),
- network request log and redacted header inspection, console capture status
  reporting (aware of Chrome mode's CDP filter), CSS computed styles, and
  timeout-bounded evaluate_script.
"""

from __future__ import annotations

RUNTIME_BOOTSTRAP_CODE = r"""
import json
import os
import re
import subprocess
import time
from collections import deque
from playwright.sync_api import sync_playwright

_QR_PW = sync_playwright().start()
_QR_CDP = os.environ.get("BROWSER_CDP_URL", "http://127.0.0.1:9222")
_QR_ALLOW_UNMANAGED = bool(globals().get("_QR_BOOT_ALLOW_UNMANAGED", False))
_QR_HAS_SAVED_LOGIN = bool(globals().get("_QR_BOOT_HAS_SAVED_LOGIN", False))
_QR_WARM = False


def _qr_connect_warm():
    errs = []
    schedule = ((8000, 0.5), (8000, 1.0), (10000, 0.0))
    for attempt, (timeout_ms, pause_s) in enumerate(schedule, start=1):
        try:
            browser = _QR_PW.chromium.connect_over_cdp(_QR_CDP, timeout=timeout_ms)
            if not browser.contexts:
                try:
                    browser.close()
                except Exception:
                    pass
                raise RuntimeError("no default browser context")
            return browser
        except Exception as exc:
            errs.append(f"attempt {attempt}: {type(exc).__name__}: {str(exc)[:200]}")
        if attempt == 1 and not _QR_HAS_SAVED_LOGIN:
            try:
                subprocess.run(
                    ["qr-browser", "start"],
                    timeout=25,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            except Exception as exc:
                errs.append(f"qr-browser start: {type(exc).__name__}: {str(exc)[:120]}")
        if pause_s > 0:
            time.sleep(pause_s)
    raise RuntimeError("warm_browser_unavailable: " + " | ".join(errs))


try:
    _QR_BROWSER = _qr_connect_warm()
    _QR_WARM = True
except Exception:
    if not _QR_ALLOW_UNMANAGED:
        try:
            _QR_PW.stop()
        except Exception:
            pass
        raise
    _QR_BROWSER = _QR_PW.chromium.launch(headless=True)
    _QR_WARM = False

if _QR_BROWSER.contexts:
    _QR_DEFAULT_CTX = _QR_BROWSER.contexts[0]
elif _QR_WARM:
    _QR_DEFAULT_CTX = _QR_BROWSER.new_context(no_viewport=True)
else:
    _QR_DEFAULT_CTX = _QR_BROWSER.new_context(viewport={"width": 1280, "height": 900})

_QR_ISOLATED_CTXS = {}
_QR_PAGES = {}
_QR_PAGE_META = {}
_QR_MOUSE = {}
_QR_NEXT_PAGE_ID = 1
_QR_ACTIVE_PAGE_ID = None
_QR_NET_LOGS = {}
_QR_CONSOLE_LOGS = {}
_QR_DIALOG_POLICY = {}
_QR_LAST_DIALOG = {}
_QR_REQ_SEQ = 0
_QR_FILE_SEQ = 0
_QR_MAX_INLINE_JSON_CHARS = 16000
_QR_UID_RE = re.compile(r"^e[1-9][0-9]*$")
_QR_FILTER_PID_PATH = os.path.expanduser("~/.local/state/qr-browser/filter.pid")
_QR_SENSITIVE_HEADERS = frozenset({
    "authorization",
    "proxy-authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "x-auth-token",
    "x-csrf-token",
    "x-xsrf-token",
})


def _qr_cdp_filter_active():
    if not _QR_WARM:
        return False
    try:
        return os.path.isfile(_QR_FILTER_PID_PATH) and os.path.getsize(_QR_FILTER_PID_PATH) > 0
    except OSError:
        return False


def _qr_console_capture_info():
    if _qr_cdp_filter_active():
        return {
            "status": "suppressed_by_cdp_filter",
            "js_errors_observable": False,
            "note": (
                "Runtime.enable is filtered in Chrome mode (QR_CDP_FILTER=1), so console.log "
                "and uncaught pageerror events are suppressed. An empty list does NOT mean zero "
                "JS errors occurred; inspect list_network_requests and take_snapshot instead."
            ),
        }
    return {
        "status": "available",
        "js_errors_observable": True,
        "note": "Console messages and uncaught page errors are captured normally.",
    }


def _qr_redact_headers(headers):
    out = {}
    for k, v in (headers or {}).items():
        if str(k).lower() in _QR_SENSITIVE_HEADERS:
            out[k] = "[redacted]"
        else:
            out[k] = str(v)[:512]
    return out


def _qr_check_uid(uid):
    if not isinstance(uid, str) or not _QR_UID_RE.match(uid):
        raise ValueError(f"Invalid element uid: {uid!r}")
    return uid


def _qr_write_temp_file(prefix, ext, data_bytes):
    global _QR_FILE_SEQ
    _QR_FILE_SEQ += 1
    path = f"/tmp/.qr-browser-{prefix}-{os.getpid()}-{_QR_FILE_SEQ}.{ext}"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data_bytes)
    finally:
        os.close(fd)
    return path


def _qr_scrub_surrogates(obj):
    if isinstance(obj, str):
        return obj.encode("utf-8", errors="replace").decode("utf-8")
    if isinstance(obj, list):
        return [_qr_scrub_surrogates(v) for v in obj]
    if isinstance(obj, tuple):
        return [_qr_scrub_surrogates(v) for v in obj]
    if isinstance(obj, dict):
        return {_qr_scrub_surrogates(k): _qr_scrub_surrogates(v) for k, v in obj.items()}
    return obj


def _qr_emit(payload):
    clean = _qr_scrub_surrogates(payload)
    encoded_ascii = json.dumps(clean, ensure_ascii=True)
    if len(encoded_ascii) > _QR_MAX_INLINE_JSON_CHARS:
        raw = json.dumps(clean, ensure_ascii=False).encode("utf-8", errors="replace")
        path = _qr_write_temp_file("resp", "json", raw)
        print(json.dumps({"_overflow_path": path}))
        return
    print(encoded_ascii)


def _qr_cleanup_page(pid):
    _QR_PAGES.pop(pid, None)
    _QR_PAGE_META.pop(pid, None)
    _QR_MOUSE.pop(pid, None)
    _QR_NET_LOGS.pop(pid, None)
    _QR_CONSOLE_LOGS.pop(pid, None)
    _QR_DIALOG_POLICY.pop(pid, None)
    _QR_LAST_DIALOG.pop(pid, None)


def _qr_attach_page(page, isolated_context=None, make_active=True):
    global _QR_NEXT_PAGE_ID, _QR_ACTIVE_PAGE_ID
    pid = _QR_NEXT_PAGE_ID
    _QR_NEXT_PAGE_ID += 1
    _QR_PAGES[pid] = page
    _QR_PAGE_META[pid] = {"isolated_context": isolated_context}
    _QR_MOUSE[pid] = [120.0, 120.0]
    _QR_NET_LOGS[pid] = deque(maxlen=200)
    _QR_CONSOLE_LOGS[pid] = deque(maxlen=200)
    _QR_DIALOG_POLICY[pid] = None
    _QR_LAST_DIALOG[pid] = None
    if make_active or _QR_ACTIVE_PAGE_ID is None:
        _QR_ACTIVE_PAGE_ID = pid

    def on_request(req):
        global _QR_REQ_SEQ
        _QR_REQ_SEQ += 1
        entry = {
            "_req_obj_id": id(req),
            "reqid": _QR_REQ_SEQ,
            "method": req.method,
            "url": req.url,
            "resource_type": req.resource_type,
            "status": None,
            "request_headers": {},
            "response_headers": {},
        }
        try:
            entry["request_headers"] = _qr_redact_headers(req.headers)
        except Exception:
            pass
        if pid in _QR_NET_LOGS:
            _QR_NET_LOGS[pid].append(entry)

    def on_response(res):
        logs = _QR_NET_LOGS.get(pid)
        if not logs:
            return
        target_id = None
        try:
            target_id = id(res.request)
        except Exception:
            pass
        matched = None
        if target_id is not None:
            for entry in reversed(logs):
                if entry.get("_req_obj_id") == target_id:
                    matched = entry
                    break
        if matched is None:
            for entry in reversed(logs):
                if entry["url"] == res.url and entry["status"] is None:
                    matched = entry
                    break
        if matched is not None:
            matched["status"] = res.status
            try:
                matched["response_headers"] = _qr_redact_headers(res.headers)
            except Exception:
                pass

    def on_console(msg):
        if pid in _QR_CONSOLE_LOGS:
            _QR_CONSOLE_LOGS[pid].append({
                "type": msg.type,
                "text": msg.text[:1000],
            })

    def on_pageerror(err):
        if pid in _QR_CONSOLE_LOGS:
            _QR_CONSOLE_LOGS[pid].append({
                "type": "pageerror",
                "text": str(err)[:1000],
            })

    def on_dialog(dialog):
        # Playwright stalls actions indefinitely if a dialog listener does not handle
        # the dialog synchronously. Apply the armed policy if one was set; otherwise
        # accept beforeunload (matching Playwright's default so "Leave site?" prompts
        # do not block navigation) and dismiss alert/confirm/prompt dialogs.
        armed = _QR_DIALOG_POLICY.get(pid)
        _QR_DIALOG_POLICY[pid] = None
        if armed is not None:
            action = armed.get("action", "dismiss")
            prompt_text = armed.get("prompt_text")
        else:
            action = "accept" if dialog.type == "beforeunload" else "dismiss"
            prompt_text = None
        _QR_LAST_DIALOG[pid] = {
            "type": dialog.type,
            "message": dialog.message[:500],
            "default_value": dialog.default_value[:200],
            "action_taken": action,
        }
        try:
            if action == "accept":
                if prompt_text is not None:
                    dialog.accept(str(prompt_text))
                else:
                    dialog.accept()
            else:
                dialog.dismiss()
        except Exception:
            pass

    page.on("request", on_request)
    page.on("response", on_response)
    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    page.on("dialog", on_dialog)
    return pid


def _qr_sync_existing_pages():
    tracked = set(_QR_PAGES.values())
    seen_ctxs = set()

    def _sync_ctx(ctx, iso_name):
        if ctx is None or id(ctx) in seen_ctxs:
            return
        seen_ctxs.add(id(ctx))
        try:
            pages = list(ctx.pages)
        except Exception:
            return
        for existing in pages:
            if not existing.is_closed() and existing not in tracked:
                _qr_attach_page(existing, iso_name, make_active=(_QR_ACTIVE_PAGE_ID is None))
                tracked.add(existing)

    _sync_ctx(_QR_DEFAULT_CTX, None)
    for iso_name, ctx in list(_QR_ISOLATED_CTXS.items()):
        _sync_ctx(ctx, iso_name)
    try:
        for ctx in list(_QR_BROWSER.contexts):
            _sync_ctx(ctx, None)
    except Exception:
        pass


def _qr_get_page(page_id=None):
    global _QR_ACTIVE_PAGE_ID
    if page_id is not None:
        pid = int(page_id)
        if pid not in _QR_PAGES or _QR_PAGES[pid].is_closed():
            if pid in _QR_PAGES and _QR_PAGES[pid].is_closed():
                _qr_cleanup_page(pid)
                if _QR_ACTIVE_PAGE_ID == pid:
                    _QR_ACTIVE_PAGE_ID = next(iter(_QR_PAGES), None)
            raise KeyError(f"No open page with page_id={pid}.")
        _QR_ACTIVE_PAGE_ID = pid
        return pid, _QR_PAGES[pid]

    pid = _QR_ACTIVE_PAGE_ID
    if pid is None or pid not in _QR_PAGES or _QR_PAGES[pid].is_closed():
        if pid is not None and pid in _QR_PAGES and _QR_PAGES[pid].is_closed():
            _qr_cleanup_page(pid)
        _qr_sync_existing_pages()
        if _QR_PAGES:
            pid = next(iter(_QR_PAGES))
        else:
            pid = _qr_attach_page(_QR_DEFAULT_CTX.new_page(), None)
    _QR_ACTIVE_PAGE_ID = pid
    return pid, _QR_PAGES[pid]


def _qr_observed(pid, page):
    try:
        title = page.title()
    except Exception:
        title = ""
    return {
        "page_id": pid,
        "isolated_context": _QR_PAGE_META.get(pid, {}).get("isolated_context"),
        "url": page.url,
        "title": title,
        "last_dialog": _QR_LAST_DIALOG.get(pid),
        "warm_cdp": _QR_WARM,
    }


def _qr_pause(pg, ms):
    delay = float(ms or 0)
    if delay > 0:
        pg.wait_for_timeout(min(delay, 1000.0))


def _qr_run_mouse_plan(pid, pg, plan):
    for step in plan:
        x, y, ms = float(step[0]), float(step[1]), float(step[2])
        _qr_pause(pg, ms)
        pg.mouse.move(x, y)
        _QR_MOUSE[pid] = [x, y]


def _qr_type_humanized(pg, loc, val, plan):
    loc.fill("", timeout=10000)
    loc.focus(timeout=10000)
    for step in plan:
        kind, key, ms = str(step[0]), str(step[1]), float(step[2])
        _qr_pause(pg, ms)
        if kind == "press":
            pg.keyboard.press(key)
        else:
            pg.keyboard.type(key)
    try:
        if loc.input_value(timeout=3000) != val:
            loc.fill(val, timeout=10000)
    except Exception:
        pass


def _qr_apply_field_value(pid, pg, loc, val, mouse_plan=None, position=None, typing_plan=None):
    tag = loc.evaluate("el => el.tagName.toLowerCase()")
    if tag == "select":
        idx = loc.evaluate(
            "(el, wanted) => {"
            " const opts = Array.from(el.options || []);"
            " const w = String(wanted), wt = w.trim(), wl = wt.toLowerCase();"
            " let i = opts.findIndex(o => o.value === w);"
            " if (i >= 0) return i;"
            " i = opts.findIndex(o => (o.text || '').trim() === wt);"
            " if (i >= 0) return i;"
            " return opts.findIndex(o => (o.value || '').trim().toLowerCase() === wl || (o.text || '').trim().toLowerCase() === wl);"
            " }",
            val,
        )
        if isinstance(idx, int) and idx >= 0:
            loc.select_option(index=idx, timeout=10000)
        else:
            loc.select_option(label=val, timeout=3000)
        return
    itype = loc.evaluate("el => (el.getAttribute('type') || '').toLowerCase()")
    if itype == "checkbox":
        if val.lower() in ("true", "1", "yes", "on"):
            loc.check(timeout=10000)
        else:
            loc.uncheck(timeout=10000)
    elif itype == "radio":
        if val.lower() in ("true", "1", "yes", "on"):
            loc.check(timeout=10000)
        else:
            raise ValueError("Radio buttons cannot be unchecked directly; select another radio option instead.")
    elif typing_plan:
        if mouse_plan:
            _qr_run_mouse_plan(pid, pg, mouse_plan)
            if position:
                loc.click(position=position, timeout=10000)
        _qr_type_humanized(pg, loc, val, typing_plan)
    else:
        loc.fill(val, timeout=10000)


_QR_SNAPSHOT_JS = r'''
({ verbose, maxNodes }) => {
  const clearUids = (root) => {
    for (const el of root.querySelectorAll('[data-qr-uid]')) {
      el.removeAttribute('data-qr-uid');
    }
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) clearUids(el.shadowRoot);
    }
  };
  clearUids(document);

  const luhnValid = (digits) => {
    let sum = 0;
    let dbl = false;
    for (let i = digits.length - 1; i >= 0; i--) {
      let d = digits.charCodeAt(i) - 48;
      if (dbl) { d *= 2; if (d > 9) d -= 9; }
      sum += d;
      dbl = !dbl;
    }
    return sum % 10 === 0;
  };
  const safeSlice = (text, maxLen) => {
    const sliced = String(text || '').slice(0, maxLen);
    if (typeof sliced.toWellFormed === 'function') return sliced.toWellFormed();
    return sliced.replace(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, '\uFFFD');
  };
  const redactCards = (text) => {
    if (!text) return text;
    return String(text).replace(/(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)/g, (m) => {
      const digits = m.replace(/\D/g, '');
      return digits.length >= 13 && digits.length <= 19 && luhnValid(digits) ? '[redacted-card]' : m;
    });
  };

  // Deliberately exclude <option>: <select> already reports its options array, and including
  // <option> causes a single country/state dropdown to consume the entire maxNodes budget.
  const interactiveSelector = [
    'a[href]', 'button', 'input', 'textarea', 'select',
    '[role="button"]', '[role="link"]', '[role="textbox"]', '[role="combobox"]',
    '[role="checkbox"]', '[role="radio"]', '[role="tab"]', '[role="menuitem"]',
    '[contenteditable="true"]', 'summary'
  ].join(',');
  const semanticSelector = [
    interactiveSelector,
    'h1', 'h2', 'h3', 'h4', 'nav', 'main', 'form', 'dialog', '[role="alert"]', '[role="dialog"]'
  ].join(',');
  const selector = verbose ? (semanticSelector + ',p,li,td,th,img[alt],label') : semanticSelector;

  const raw = [];
  const collect = (root) => {
    for (const el of root.querySelectorAll('*')) {
      if (el.matches && el.matches(selector)) raw.push(el);
      if (el.shadowRoot) collect(el.shadowRoot);
    }
  };
  collect(document);

  const nodes = [];
  let seq = 0;

  const isVisible = (el) => {
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 || r.height > 0;
  };

  const labelFor = (el) => {
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim();
    const rootNode = el.getRootNode && el.getRootNode();
    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      const text = labelledBy.split(/\s+/).map(id => {
        const target = (rootNode && rootNode.getElementById && rootNode.getElementById(id)) || document.getElementById(id);
        return target?.innerText || '';
      }).join(' ').trim();
      if (text) return text;
    }
    if (el.id) {
      const scope = (rootNode && rootNode.querySelector) ? rootNode : document;
      const lbl = scope.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText) return lbl.innerText.trim();
    }
    const parentLabel = el.closest('label');
    if (parentLabel && parentLabel.innerText) return parentLabel.innerText.trim();
    if (el.getAttribute('placeholder')) return el.getAttribute('placeholder').trim();
    if (el.getAttribute('alt')) return el.getAttribute('alt').trim();
    if (el.getAttribute('title')) return el.getAttribute('title').trim();
    return (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
  };

  const isSensitiveField = (el) => {
    if (el.getAttribute('data-qr-masked') === '1') return true;
    const t = (el.getAttribute('type') || 'text').toLowerCase();
    if (t === 'password') return true;
    const cs = window.getComputedStyle(el);
    if (cs && cs.webkitTextSecurity && cs.webkitTextSecurity !== 'none') return true;
    const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
    if (/(?:^|\s)(?:cc-|current-password|new-password|one-time-code)/.test(ac)) return true;
    const rawIdent = [
      el.getAttribute('name') || '',
      el.id || '',
      el.getAttribute('aria-label') || '',
      el.getAttribute('placeholder') || '',
    ].join(' ');
    const tokens = rawIdent
      .replace(/([a-z])([A-Z])/g, '$1 $2')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, ' ')
      .trim();
    if (/(?:^|\s)(?:card|cardnum|cardnumber|cardno|ccnum|ccnumber|cvv\d?|cvc\d?|csc\d?|cvn\d?|cid|pan|ssn|secret|token|passcode|password|security\s+code|verification\s+code|card\s+pin|atm\s+pin|cc\s+(?:num|no|number|code|cvv|cvc|exp))(?:\s|$)/.test(tokens)) {
      return true;
    }
    return false;
  };

  const isHiddenFileInput = (el) =>
    el.tagName.toLowerCase() === 'input' &&
    (el.getAttribute('type') || '').toLowerCase() === 'file' &&
    !el.disabled;

  for (const el of raw) {
    if (nodes.length >= maxNodes) break;
    const visible = isVisible(el);
    if (!visible && !isHiddenFileInput(el)) continue;
    seq += 1;
    const uid = `e${seq}`;
    el.setAttribute('data-qr-uid', uid);
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || tag;
    const item = {
      uid,
      role,
      name: safeSlice(redactCards(labelFor(el)), 120),
    };
    if (!visible) item.hidden = true;
    if (tag === 'input') {
      const t = (el.getAttribute('type') || 'text').toLowerCase();
      item.inputType = t;
      if (isSensitiveField(el)) {
        item.value = el.value ? '***' : '';
      } else if (t === 'checkbox' || t === 'radio') {
        item.checked = !!el.checked;
      } else if (el.value) {
        item.value = safeSlice(redactCards(el.value), 80);
      }
    } else if (tag === 'textarea' && el.value) {
      item.value = isSensitiveField(el) ? '***' : safeSlice(redactCards(el.value), 80);
    } else if (tag === 'select') {
      item.value = safeSlice(el.value, 120);
      item.options = Array.from(el.options).slice(0, 25).map(o => ({ value: safeSlice(o.value, 60), text: safeSlice(o.text.trim(), 60) }));
      if (el.options.length > 25) item.totalOptions = el.options.length;
    } else if (tag === 'a' && el.href) {
      item.href = safeSlice(el.href, 200);
    }
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') item.disabled = true;
    if (document.activeElement === el) item.focused = true;
    nodes.push(item);
  }

  const bodyText = safeSlice(redactCards((document.body?.innerText || '').replace(/\n{3,}/g, '\n\n').trim()), verbose ? 8000 : 3500);
  return { nodes, text: bodyText, totalMatched: raw.length };
}
'''


def _qr_snapshot(pid, page, verbose=False, max_nodes=180):
    capped = max(1, min(int(max_nodes), 250))
    snap = page.evaluate(_QR_SNAPSHOT_JS, {"verbose": bool(verbose), "maxNodes": capped})
    child_frames = []
    try:
        for fr in page.frames[1:]:
            u = getattr(fr, "url", "") or ""
            if u and u != "about:blank":
                child_frames.append(u[:200])
    except Exception:
        pass
    if child_frames:
        snap["unsnapshotted_frames"] = child_frames[:15]
    return snap


def _qr_has_masked_fields(page):
    try:
        for fr in page.frames:
            if fr.locator('[data-qr-masked="1"]').count() > 0:
                return True
    except Exception:
        pass
    return False


def _qr_dispatch(op, params):
    try:
        return _qr_dispatch_inner(op, params)
    except Exception as exc:
        out = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:400]}"}
        try:
            pid = params.get("page_id") if isinstance(params, dict) else None
            resolved_pid = int(pid) if pid is not None else _QR_ACTIVE_PAGE_ID
            pg = _QR_PAGES.get(resolved_pid) if resolved_pid is not None else None
            if pg is not None and not pg.is_closed():
                out["observed"] = _qr_observed(resolved_pid, pg)
        except Exception:
            pass
        return out


def _qr_dispatch_inner(op, params):
    global _QR_ACTIVE_PAGE_ID
    if not _QR_BROWSER.is_connected():
        return {"ok": False, "error": "Browser CDP connection closed."}

    if op == "list_pages":
        _qr_sync_existing_pages()
        items = []
        for pid, pg in list(_QR_PAGES.items()):
            if pg.is_closed():
                _qr_cleanup_page(pid)
                continue
            items.append(_qr_observed(pid, pg))
        if _QR_ACTIVE_PAGE_ID not in _QR_PAGES:
            _QR_ACTIVE_PAGE_ID = next(iter(_QR_PAGES), None)
        return {"ok": True, "pages": items, "active_page_id": _QR_ACTIVE_PAGE_ID}

    if op == "new_page":
        iso = params.get("isolated_context")
        if iso:
            ctx = _QR_ISOLATED_CTXS.get(iso)
            if ctx is None:
                if _QR_WARM:
                    ctx = _QR_BROWSER.new_context(no_viewport=True)
                else:
                    ctx = _QR_BROWSER.new_context(viewport={"width": 1280, "height": 900})
                _QR_ISOLATED_CTXS[iso] = ctx
        else:
            ctx = _QR_DEFAULT_CTX
        pg = ctx.new_page()
        pid = _qr_attach_page(pg, iso)
        url = params.get("url")
        if url:
            pg.goto(url, wait_until="domcontentloaded", timeout=int(params.get("timeout_ms", 30000)))
        out = {"ok": True, "observed": _qr_observed(pid, pg)}
        if params.get("include_snapshot", True):
            out["snapshot"] = _qr_snapshot(pid, pg, verbose=params.get("verbose", False))
        return out

    if op == "select_page":
        pid = int(params["page_id"])
        if pid not in _QR_PAGES or _QR_PAGES[pid].is_closed():
            return {"ok": False, "error": f"No open page with page_id={pid}."}
        _QR_ACTIVE_PAGE_ID = pid
        pg = _QR_PAGES[pid]
        try:
            pg.bring_to_front()
        except Exception:
            pass
        return {"ok": True, "observed": _qr_observed(pid, pg)}

    if op == "close_page":
        pid = int(params["page_id"])
        pg = _QR_PAGES.get(pid)
        meta = _QR_PAGE_META.get(pid, {})
        if pg is None:
            return {"ok": False, "error": f"No open page with page_id={pid}."}
        _qr_cleanup_page(pid)
        if not pg.is_closed():
            pg.close()
        iso = meta.get("isolated_context")
        if iso and iso in _QR_ISOLATED_CTXS:
            ctx = _QR_ISOLATED_CTXS[iso]
            if not ctx.pages:
                ctx.close()
                _QR_ISOLATED_CTXS.pop(iso, None)
        if _QR_ACTIVE_PAGE_ID == pid:
            _QR_ACTIVE_PAGE_ID = next(iter(_QR_PAGES), None)
        return {"ok": True, "closed_page_id": pid, "active_page_id": _QR_ACTIVE_PAGE_ID}

    try:
        pid, pg = _qr_get_page(params.get("page_id"))
    except KeyError as exc:
        return {"ok": False, "error": str(exc.args[0])}

    if op == "observe":
        return {"ok": True, "observed": _qr_observed(pid, pg)}

    if op == "locate":
        uid = _qr_check_uid(params["uid"])
        loc = pg.locator(f'[data-qr-uid="{uid}"]').first
        loc.scroll_into_view_if_needed(timeout=10000)
        box = loc.bounding_box(timeout=5000)
        meta = loc.evaluate("el => ({tag: el.tagName.toLowerCase(), input_type: (el.getAttribute('type') || '').toLowerCase()})")
        return {
            "ok": True,
            "box": box,
            "mouse": _QR_MOUSE.get(pid, [120.0, 120.0]),
            "tag": meta.get("tag", ""),
            "input_type": meta.get("input_type", ""),
            "observed": _qr_observed(pid, pg),
        }

    if op == "scroll":
        plan = params.get("plan") or [[500, 0]]
        for step in plan:
            dy, ms = float(step[0]), float(step[1])
            pg.mouse.wheel(0, dy)
            _qr_pause(pg, ms)
        out = {"ok": True, "observed": _qr_observed(pid, pg)}
        if params.get("include_snapshot", False):
            out["snapshot"] = _qr_snapshot(pid, pg)
        return out

    if op == "navigate_page":
        nav_type = params.get("type", "url")
        timeout = int(params.get("timeout_ms", 30000))
        if nav_type == "reload":
            pg.reload(wait_until="domcontentloaded", timeout=timeout)
        elif nav_type == "back":
            pg.go_back(wait_until="domcontentloaded", timeout=timeout)
        elif nav_type == "forward":
            pg.go_forward(wait_until="domcontentloaded", timeout=timeout)
        elif nav_type == "url":
            pg.goto(params["url"], wait_until="domcontentloaded", timeout=timeout)
        else:
            return {"ok": False, "error": f"Unsupported nav_type {nav_type!r}.", "observed": _qr_observed(pid, pg)}
        out = {"ok": True, "observed": _qr_observed(pid, pg)}
        if params.get("include_snapshot", True):
            out["snapshot"] = _qr_snapshot(pid, pg, verbose=params.get("verbose", False))
        return out

    if op == "take_snapshot":
        return {
            "ok": True,
            "observed": _qr_observed(pid, pg),
            "snapshot": _qr_snapshot(pid, pg, verbose=params.get("verbose", False), max_nodes=params.get("max_nodes", 180)),
        }

    if op == "click":
        uid = _qr_check_uid(params["uid"])
        loc = pg.locator(f'[data-qr-uid="{uid}"]').first
        if params.get("mouse_plan"):
            _qr_run_mouse_plan(pid, pg, params["mouse_plan"])
        click_kwargs = {"timeout": 10000}
        if isinstance(params.get("position"), dict):
            click_kwargs["position"] = params["position"]
        if params.get("dbl_click"):
            loc.dblclick(**click_kwargs)
        else:
            loc.click(**click_kwargs)
        try:
            pg.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            pass
        out = {"ok": True, "observed": _qr_observed(pid, pg)}
        if params.get("include_snapshot", False):
            out["snapshot"] = _qr_snapshot(pid, pg)
        return out

    if op == "hover":
        uid = _qr_check_uid(params["uid"])
        loc = pg.locator(f'[data-qr-uid="{uid}"]').first
        if params.get("mouse_plan"):
            _qr_run_mouse_plan(pid, pg, params["mouse_plan"])
        hover_kwargs = {"timeout": 10000}
        if isinstance(params.get("position"), dict):
            hover_kwargs["position"] = params["position"]
        loc.hover(**hover_kwargs)
        out = {"ok": True, "observed": _qr_observed(pid, pg)}
        if params.get("include_snapshot", False):
            out["snapshot"] = _qr_snapshot(pid, pg)
        return out

    if op == "fill":
        uid = _qr_check_uid(params["uid"])
        val = str(params["value"])
        loc = pg.locator(f'[data-qr-uid="{uid}"]').first
        _qr_apply_field_value(
            pid,
            pg,
            loc,
            val,
            mouse_plan=params.get("mouse_plan"),
            position=params.get("position"),
            typing_plan=params.get("typing_plan"),
        )
        out = {"ok": True, "observed": _qr_observed(pid, pg)}
        if params.get("include_snapshot", False):
            out["snapshot"] = _qr_snapshot(pid, pg)
        return out

    if op == "fill_form":
        filled = []
        for field in params["elements"]:
            uid = _qr_check_uid(field["uid"])
            val = str(field["value"])
            loc = pg.locator(f'[data-qr-uid="{uid}"]').first
            _qr_apply_field_value(
                pid,
                pg,
                loc,
                val,
                mouse_plan=field.get("mouse_plan"),
                position=field.get("position"),
                typing_plan=field.get("typing_plan"),
            )
            filled.append(uid)
        out = {"ok": True, "filled": filled, "observed": _qr_observed(pid, pg)}
        if params.get("include_snapshot", False):
            out["snapshot"] = _qr_snapshot(pid, pg)
        return out

    if op == "press_key":
        pg.keyboard.press(params["key"])
        try:
            pg.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            pass
        out = {"ok": True, "observed": _qr_observed(pid, pg)}
        if params.get("include_snapshot", False):
            out["snapshot"] = _qr_snapshot(pid, pg)
        return out

    if op == "wait_for":
        texts = params.get("texts") or []
        timeout_ms = int(params.get("timeout_ms", 10000))
        if texts:
            loc = pg.get_by_text(texts[0], exact=False).first
            for extra in texts[1:]:
                loc = loc.or_(pg.get_by_text(extra, exact=False).first)
            loc.wait_for(state="visible", timeout=timeout_ms)
        else:
            pg.wait_for_load_state("networkidle", timeout=timeout_ms)
        return {"ok": True, "observed": _qr_observed(pid, pg)}

    if op == "handle_dialog":
        action = params.get("action", "accept")
        if action not in ("accept", "dismiss"):
            return {"ok": False, "error": "action must be 'accept' or 'dismiss'.", "observed": _qr_observed(pid, pg)}
        prompt_text = params.get("prompt_text")
        _QR_DIALOG_POLICY[pid] = {"action": action, "prompt_text": prompt_text}
        return {
            "ok": True,
            "armed": {"action": action, "has_prompt_text": prompt_text is not None},
            "last_dialog": _QR_LAST_DIALOG.get(pid),
            "observed": _qr_observed(pid, pg),
        }

    if op == "upload_file":
        uid = _qr_check_uid(params["uid"])
        remote_path = params["remote_path"]
        pg.locator(f'[data-qr-uid="{uid}"]').first.set_input_files(remote_path, timeout=10000)
        return {"ok": True, "uploaded": os.path.basename(remote_path), "observed": _qr_observed(pid, pg)}

    if op == "list_network_requests":
        obs = _qr_observed(pid, pg)
        rtypes = set(params.get("resource_types") or [])
        limit = int(params.get("limit", 40))
        rows = list(_QR_NET_LOGS.get(pid, []))
        if rtypes:
            rows = [r for r in rows if r["resource_type"] in rtypes]
        slim = [
            {"reqid": r["reqid"], "method": r["method"], "status": r["status"], "type": r["resource_type"], "url": r["url"][:220]}
            for r in rows[-limit:]
        ]
        return {"ok": True, "requests": slim, "observed": obs}

    if op == "get_network_request":
        obs = _qr_observed(pid, pg)
        reqid = int(params["reqid"])
        for r in _QR_NET_LOGS.get(pid, []):
            if r["reqid"] == reqid:
                clean = {k: v for k, v in r.items() if not k.startswith("_")}
                return {"ok": True, "request": clean, "observed": obs}
        return {"ok": False, "error": f"No recorded request with reqid={reqid}.", "observed": obs}

    if op == "list_console_messages":
        obs = _qr_observed(pid, pg)
        types = set(params.get("types") or [])
        limit = int(params.get("limit", 40))
        rows = list(_QR_CONSOLE_LOGS.get(pid, []))
        if types:
            rows = [r for r in rows if r["type"] in types]
        return {
            "ok": True,
            "messages": rows[-limit:],
            "console_capture": _qr_console_capture_info(),
            "observed": obs,
        }

    if op == "get_css_styles":
        uid = _qr_check_uid(params["uid"])
        props = params.get("properties") or ["display", "visibility", "opacity", "color", "backgroundColor", "fontSize", "width", "height"]
        styles = pg.locator(f'[data-qr-uid="{uid}"]').first.evaluate(
            "(el, props) => { const cs = window.getComputedStyle(el); const out = {}; for (const p of props) out[p] = cs[p] ?? cs.getPropertyValue(p); return out; }",
            props,
        )
        return {"ok": True, "uid": uid, "styles": styles, "observed": _qr_observed(pid, pg)}

    if op == "evaluate_script":
        if _qr_has_masked_fields(pg):
            return {
                "ok": False,
                "error": "evaluate_script is disabled while masked payment fields are present on the page.",
                "observed": _qr_observed(pid, pg),
            }
        timeout_ms = max(500, min(int(params.get("timeout_ms", 10000)), 30000))
        fn_src = str(params["function"]).strip()
        wrapped = (
            "async () => {\n"
            f"  const __fn = ({fn_src});\n"
            "  if (typeof __fn !== 'function') throw new Error('evaluate_script requires a JS function expression.');\n"
            "  let __timer;\n"
            "  try {\n"
            "    return await Promise.race([\n"
            "      Promise.resolve().then(() => __fn()),\n"
            f"      new Promise((_, rej) => {{ __timer = setTimeout(() => rej(new Error('evaluate_script timed out after {timeout_ms}ms')), {timeout_ms}); }}),\n"
            "    ]);\n"
            "  } finally {\n"
            "    clearTimeout(__timer);\n"
            "  }\n"
            "}"
        )
        result = pg.evaluate(wrapped)
        return {"ok": True, "result": result, "observed": _qr_observed(pid, pg)}

    if op == "take_screenshot":
        fmt = params.get("format", "png")
        full_page = bool(params.get("full_page", False))
        uid = params.get("uid")
        kwargs = {"type": "jpeg" if fmt in ("jpeg", "jpg") else "png"}
        if kwargs["type"] == "jpeg":
            kwargs["quality"] = int(params.get("quality", 80))
        if uid:
            uid = _qr_check_uid(uid)
            raw = pg.locator(f'[data-qr-uid="{uid}"]').first.screenshot(**kwargs)
        else:
            raw = pg.screenshot(full_page=full_page, **kwargs)
        ext = "jpg" if kwargs["type"] == "jpeg" else "png"
        shot_file = _qr_write_temp_file("shot", ext, raw)
        return {
            "ok": True,
            "format": kwargs["type"],
            "image_path": shot_file,
            "byte_length": len(raw),
            "observed": _qr_observed(pid, pg),
        }

    return {"ok": False, "error": f"Unknown operation {op!r}."}


print(json.dumps({"ready": True, "warm_cdp": _QR_WARM, "cdp_filter": _qr_cdp_filter_active()}))
"""
