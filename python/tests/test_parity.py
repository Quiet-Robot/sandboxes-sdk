"""Flow triggers, GitHub runner pools, the organization's rules, the outbound
check, the organization audit log and live clones in the Python SDK: each call
goes to the API route the OpenAPI spec names, with only the fields given.

    pip install -e python pytest && pytest python/tests
"""

import io
from datetime import datetime, timezone
from typing import Any, List, Tuple

import pytest

from quietrobot_sandboxes import Sandboxes
from quietrobot_sandboxes.cli import main
from quietrobot_sandboxes.client import Sandbox


def client() -> Tuple[Sandboxes, List[Tuple[str, str, Any]]]:
    calls: List[Tuple[str, str, Any]] = []
    qr = Sandboxes(api_key="qr_live_x", base_url="https://example.invalid")

    def request(method: str, path: str, body: Any = None, **_: Any) -> Any:
        calls.append((method, path, {k: v for k, v in (body or {}).items() if v is not None}))
        return {"triggers": [{"id": "trg_1"}], "pools": [{"id": "ghr_1"}], "jobs": [], "events": [], "sandboxes": [{"id": "sbx_c1", "status": "running"}]}

    qr.request = request  # type: ignore[method-assign]
    return qr, calls


def test_flow_triggers() -> None:
    qr, calls = client()
    assert qr.flows.triggers("flw_1")[0]["id"] == "trg_1"
    qr.flows.add_trigger("flw_1", "schedule", schedule={"every": "day", "hour": 9, "minute": 0})
    qr.flows.update_trigger("flw_1", "trg_1", enabled=False)
    qr.flows.delete_trigger("flw_1", "trg_1")
    assert calls == [
        ("GET", "/flows/flw_1/triggers", {}),
        ("POST", "/flows/flw_1/triggers", {"kind": "schedule", "schedule": {"every": "day", "hour": 9, "minute": 0}}),
        ("PATCH", "/flows/flw_1/triggers/trg_1", {"enabled": False}),
        ("DELETE", "/flows/flw_1/triggers/trg_1", {}),
    ]


def test_flow_memory() -> None:
    qr, calls = client()
    qr.request = (lambda m, p, b=None, **_: (calls.append((m, p, {k: v for k, v in (b or {}).items() if v is not None})), {"changes": []})[1])  # type: ignore[method-assign]
    qr.flows.memory("flw_1")
    qr.flows.update_memory("flw_1", content="- notes")
    qr.flows.memory_changes("flw_1", status="pending")
    qr.flows.decide_memory_change("flw_1", "mem_1", "approve", force=True)
    assert calls == [
        ("GET", "/flows/flw_1/memory", {}),
        ("PUT", "/flows/flw_1/memory", {"content": "- notes"}),
        ("GET", "/flows/flw_1/memory-changes?status=pending", {}),
        ("POST", "/flows/flw_1/memory-changes/mem_1", {"decision": "approve", "force": True}),
    ]


def test_github_runners() -> None:
    qr, calls = client()
    assert qr.github_runners.list()[0]["id"] == "ghr_1"
    qr.github_runners.create("tok", repository="acme/app", cpus=2)
    qr.github_runners.get("ghr_1", limit=5)
    qr.github_runners.update("ghr_1", enabled=False)
    qr.github_runners.rotate_secret("ghr_1")
    qr.github_runners.delete("ghr_1")
    qr.github_runners.jobs(limit=5, repo="acme/app")
    qr.github_runners.jobs(q="unit tests", failed=True, before="ghj_9")
    qr.github_runners.cache("ghr_1", repository="acme/app")
    qr.github_runners.purge_cache("ghr_1", "acme/app")
    qr.github_runners.job("ghj_1")
    qr.github_runners.job_log("ghj_1", sections=True)
    qr.github_runners.search_logs("not found", repo="acme/app", failed=True, from_time=datetime(2027, 1, 15, 9, tzinfo=timezone.utc), before="ghj_9")
    qr.github_runners.rerun_job("ghj_1", debug=True)
    qr.github_runners.summary(days=7)
    qr.github_runners.setup(size="eco-2")
    qr.github_runners.app()
    qr.github_runners.repos("ghr_1")
    assert [(m, p) for m, p, _ in calls] == [
        ("GET", "/github-runners"),
        ("POST", "/github-runners"),
        ("GET", "/github-runners/ghr_1?limit=5"),
        ("PATCH", "/github-runners/ghr_1"),
        ("POST", "/github-runners/ghr_1/rotate-secret"),
        ("DELETE", "/github-runners/ghr_1"),
        ("GET", "/github-runners/jobs?limit=5&repo=acme%2Fapp"),
        ("GET", "/github-runners/jobs?q=unit+tests&failed=true&before=ghj_9"),
        ("GET", "/github-runners/ghr_1/cache?repository=acme%2Fapp"),
        ("DELETE", "/github-runners/ghr_1/cache?repository=acme%2Fapp"),
        ("GET", "/github-runners/jobs/ghj_1"),
        ("GET", "/github-runners/jobs/ghj_1/logs?sections=1"),
        ("GET", "/github-runners/logs?q=not+found&repo=acme%2Fapp&failed=true&from=2027-01-15T09%3A00%3A00%2B00%3A00&before=ghj_9"),
        ("POST", "/github-runners/jobs/ghj_1/rerun"),
        ("GET", "/github-runners/summary?days=7"),
        ("GET", "/github-runners/setup?size=eco-2"),
        ("GET", "/github-runners/app"),
        ("GET", "/github-runners/ghr_1/repos"),
    ]
    assert calls[1][2] == {"token": "tok", "repository": "acme/app", "cpus": 2}


def test_policy_outbound_audit_clone() -> None:
    qr, calls = client()
    qr.policy()
    qr.outbound_check()
    assert qr.audit(limit=3) == []
    r = Sandbox(qr, {"id": "sbx_1", "status": "running"}).clone(2, name="try")
    assert r["sandboxes"][0].id == "sbx_c1" and r["errors"] == []
    assert calls == [
        ("GET", "/policy", {}),
        ("GET", "/outbound-check", {}),
        ("GET", "/audit?limit=3", {}),
        ("POST", "/sandboxes/sbx_1/clone", {"count": 2, "name": "try"}),
    ]


def test_audit_by_time_and_whole() -> None:
    qr, calls = client()
    at = datetime(2027, 1, 15, 9, tzinfo=timezone.utc)
    assert qr.audit(action="exec.run", from_time=at) == []
    assert Sandbox(qr, {"id": "sbx_1", "status": "running"}).audit(limit=2) == []
    assert qr.export_audit(sandbox_id="my box", to_time="2027-01-16T00:00:00Z") == []
    assert [c[1] for c in calls] == [
        "/audit?action=exec.run&from=2027-01-15T09%3A00%3A00%2B00%3A00",
        "/sandboxes/sbx_1/audit?limit=2",
        "/audit/export?sandboxId=my+box&to=2027-01-16T00%3A00%3A00Z",
    ]


def test_memory_snapshot() -> None:
    qr, calls = client()
    sbx = Sandbox(qr, {"id": "sbx_1", "status": "running"})
    sbx.snapshot("ready")
    sbx.snapshot("ready", memory=True)
    r = qr.start_snapshot("snp_1", 3, name="try")
    assert r["errors"] == [] and isinstance(r["sandboxes"], list)
    assert calls == [
        ("POST", "/sandboxes/sbx_1/snapshots", {"name": "ready"}),
        ("POST", "/sandboxes/sbx_1/snapshots", {"name": "ready", "memory": True}),
        ("POST", "/snapshots/snp_1/start", {"count": 3, "name": "try"}),
    ]


def test_disk_snapshot() -> None:
    qr, calls = client()
    Sandbox(qr, {"id": "sbx_1", "status": "running"}).snapshot("tools", disk=True)
    qr.create(snapshot_id="dsk_1", cpus=4)
    assert calls == [
        ("POST", "/sandboxes/sbx_1/snapshots", {"name": "tools", "disk": True}),
        ("POST", "/sandboxes", {"snapshotId": "dsk_1", "cpus": 4}),
    ]


def test_browser_logins() -> None:
    qr, calls = client()
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, {k: v for k, v in (b or {}).items() if v is not None})), {"logins": [], "id": "sbx_1", "status": "running"})[1]  # type: ignore[method-assign]
    qr.browser_logins()
    qr.create_browser_login("acme-crm", ["app.acme.com"])
    qr.update_browser_login("acme-crm", ["app.acme.com", "login.acme.com"])
    qr.start_browser_login_sign_in("acme-crm", url="https://app.acme.com/login")
    qr.save_browser_login("acme-crm", "sbx_1")
    qr.delete_browser_login("acme-crm")
    qr.create(template="browser-agent", browser_login="acme-crm")
    qr.create(template="browser-agent", browser={"mode": "chrome", "timezone": "Europe/Berlin"})
    assert calls == [
        ("GET", "/browser-logins", {}),
        ("POST", "/browser-logins", {"name": "acme-crm", "sites": ["app.acme.com"]}),
        ("PATCH", "/browser-logins/acme-crm", {"sites": ["app.acme.com", "login.acme.com"]}),
        ("POST", "/browser-logins/acme-crm/sign-in", {"url": "https://app.acme.com/login"}),
        ("POST", "/browser-logins/acme-crm/save", {"sandboxId": "sbx_1"}),
        ("DELETE", "/browser-logins/acme-crm", {}),
        ("POST", "/sandboxes", {"template": "browser-agent", "browserLogin": "acme-crm"}),
        ("POST", "/sandboxes", {"template": "browser-agent", "browser": {"mode": "chrome", "timezone": "Europe/Berlin"}}),
    ]


def test_browser_login_vault() -> None:
    qr, calls = client()
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), {"id": "sbx_1", "status": "running"})[1]  # type: ignore[method-assign]
    qr.set_browser_login_credentials("acme-crm", username="dana@acme.com", password="hunter2", totp_secret="")
    qr.clear_browser_login_credentials("acme-crm")
    sbx = qr.get("sbx_1")
    sbx.fill_login("acme-crm")
    sbx.fill_login("acme-crm", submit=False)
    assert calls == [
        ("PUT", "/browser-logins/acme-crm/credentials", {"username": "dana@acme.com", "password": "hunter2", "totpSecret": None}),
        ("DELETE", "/browser-logins/acme-crm/credentials", None),
        ("GET", "/sandboxes/sbx_1", None),
        ("POST", "/sandboxes/sbx_1/browser-fill", {"login": "acme-crm", "submit": True}),
        ("POST", "/sandboxes/sbx_1/browser-fill", {"login": "acme-crm", "submit": False}),
    ]


def test_cli_chrome_flags() -> None:
    from quietrobot_sandboxes.cli import _browser
    import argparse

    ns = lambda **k: argparse.Namespace(**{"chrome": False, "browser_timezone": None, "browser_locale": None, "browser_screen": None, "browser_proxy": None, "browser_signed": False, "browser_residential": None, **k})
    assert _browser(ns()) is None
    assert _browser(ns(chrome=True)) == {"mode": "chrome"}
    assert _browser(ns(browser_locale="de-DE", browser_screen="1440x900")) == {"mode": "chrome", "locale": "de-DE", "screen": "1440x900"}
    assert _browser(ns(browser_proxy="office-de")) == {"mode": "chrome", "proxy": "office-de"}
    assert _browser(ns(browser_signed=True)) == {"mode": "chrome", "signed": True}
    assert _browser(ns(browser_residential="de")) == {"mode": "chrome", "residential": "de"}
    assert _browser(ns(light=True)) == {"mode": "light"}
    assert _browser(ns(light=True, browser_proxy="office-de")) == {"mode": "light", "proxy": "office-de"}


def test_browser_proxies() -> None:
    qr, calls = client()
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), {"proxies": []})[1]  # type: ignore[method-assign]
    qr.browser_proxies()
    qr.put_browser_proxy("office-de", "http://u:p@proxy.example.com:8080", country="de")
    qr.get_browser_proxy("office-de")
    qr.delete_browser_proxy("office-de")
    assert calls == [
        ("GET", "/browser-proxies", None),
        ("POST", "/browser-proxies", {"name": "office-de", "url": "http://u:p@proxy.example.com:8080", "country": "de"}),
        ("GET", "/browser-proxies/office-de", None),
        ("DELETE", "/browser-proxies/office-de", None),
    ]



def test_browser_login_vault() -> None:
    qr, calls = client()
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), {"id": "sbx_1", "status": "running"})[1]  # type: ignore[method-assign]
    qr.set_browser_login_credentials("acme-crm", username="dana@acme.com", password="hunter2", totp_secret="")
    qr.clear_browser_login_credentials("acme-crm")
    sbx = qr.get("sbx_1")
    sbx.fill_login("acme-crm")
    sbx.fill_login("acme-crm", submit=False)
    assert calls == [
        ("PUT", "/browser-logins/acme-crm/credentials", {"username": "dana@acme.com", "password": "hunter2", "totpSecret": None}),
        ("DELETE", "/browser-logins/acme-crm/credentials", None),
        ("GET", "/sandboxes/sbx_1", None),
        ("POST", "/sandboxes/sbx_1/browser-fill", {"login": "acme-crm", "submit": True}),
        ("POST", "/sandboxes/sbx_1/browser-fill", {"login": "acme-crm", "submit": False}),
    ]


def test_cli_chrome_flags() -> None:
    from quietrobot_sandboxes.cli import _browser
    import argparse

    ns = lambda **k: argparse.Namespace(**{"chrome": False, "browser_timezone": None, "browser_locale": None, "browser_screen": None, "browser_proxy": None, "browser_signed": False, "browser_residential": None, **k})
    assert _browser(ns()) is None
    assert _browser(ns(chrome=True)) == {"mode": "chrome"}
    assert _browser(ns(browser_locale="de-DE", browser_screen="1440x900")) == {"mode": "chrome", "locale": "de-DE", "screen": "1440x900"}
    assert _browser(ns(browser_proxy="office-de")) == {"mode": "chrome", "proxy": "office-de"}
    assert _browser(ns(browser_signed=True)) == {"mode": "chrome", "signed": True}
    assert _browser(ns(browser_residential="de")) == {"mode": "chrome", "residential": "de"}
    assert _browser(ns(light=True)) == {"mode": "light"}
    assert _browser(ns(light=True, browser_proxy="office-de")) == {"mode": "light", "proxy": "office-de"}


def test_browser_proxies() -> None:
    qr, calls = client()
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), {"proxies": []})[1]  # type: ignore[method-assign]
    qr.browser_proxies()
    qr.put_browser_proxy("office-de", "http://u:p@proxy.example.com:8080", country="de")
    qr.get_browser_proxy("office-de")
    qr.delete_browser_proxy("office-de")
    assert calls == [
        ("GET", "/browser-proxies", None),
        ("POST", "/browser-proxies", {"name": "office-de", "url": "http://u:p@proxy.example.com:8080", "country": "de"}),
        ("GET", "/browser-proxies/office-de", None),
        ("DELETE", "/browser-proxies/office-de", None),
    ]


def test_ask_for_help() -> None:
    qr, calls = client()
    answers = iter([{"id": "sbx_1", "status": "running"}, {"id": "hlp_1", "status": "open"}, {"id": "hlp_1", "status": "open"}, {"id": "hlp_1", "status": "done", "note": "solved"}])
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), next(answers))[1]  # type: ignore[method-assign]
    sbx = qr.get("sbx_1")
    h = sbx.ask_for_help("captcha", url="https://shop.example.com/", wait_sec=600)
    assert h["status"] == "done"
    assert calls[1] == ("POST", "/sandboxes/sbx_1/browser-help", {"reason": "captcha", "url": "https://shop.example.com/"})
    assert calls[2][0] == "GET" and calls[2][1] == "/sandboxes/sbx_1/browser-help/hlp_1?wait=55"
    calls.clear()
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), {"id": "hlp_1", "status": "cancelled"})[1]  # type: ignore[method-assign]
    sbx.finish_help("hlp_1", cancel=True)
    assert calls == [("POST", "/sandboxes/sbx_1/browser-help/hlp_1/done", {"cancel": True})]


def test_request_purchase() -> None:
    qr, calls = client()
    answers = iter([{"id": "sbx_1", "status": "running"}, {"id": "pur_1", "status": "pending"}, {"id": "pur_1", "status": "approved"}])
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), next(answers))[1]  # type: ignore[method-assign]
    sbx = qr.get("sbx_1")
    p = sbx.request_purchase("https://shop.example.com/checkout", [{"name": "USB cable", "quantity": 1, "priceCents": 899}], 899, wait_sec=600)
    assert p["status"] == "approved"
    assert calls[1] == ("POST", "/sandboxes/sbx_1/browser-purchase", {"url": "https://shop.example.com/checkout", "items": [{"name": "USB cable", "quantity": 1, "priceCents": 899}], "totalCents": 899, "currency": "USD"})
    assert calls[2][0] == "GET" and calls[2][1] == "/sandboxes/sbx_1/browser-purchase/pur_1?wait=55"
    calls.clear()
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), {"id": "pur_1", "status": "completed"})[1]  # type: ignore[method-assign]
    sbx.purchase_receipt("pur_1", 899, order_id="112-9", last4="4242")
    sbx.cancel_purchase("pur_1")
    sbx.set_browser_budget(limit_cents=5000, auto_under_cents=1500, merchants=["shop.example.com"])
    assert calls == [
        ("POST", "/sandboxes/sbx_1/browser-purchase/pur_1/receipt", {"totalCents": 899, "currency": "USD", "orderId": "112-9", "last4": "4242"}),
        ("POST", "/sandboxes/sbx_1/browser-purchase/pur_1/cancel", {}),
        ("PUT", "/sandboxes/sbx_1/browser-budget", {"limitCents": 5000, "autoUnderCents": 1500, "merchants": ["shop.example.com"], "otherMerchants": "ask"}),
    ]
    calls.clear()
    sbx.browser_identity()
    assert calls == [("GET", "/sandboxes/sbx_1/browser-identity", None)]
    calls.clear()
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), {"configured": False})[1]  # type: ignore[method-assign]
    qr.captcha_solver()
    assert calls == [("GET", "/captcha-solver", None)]
    calls.clear()
    answers2 = iter([{"id": "cap_1", "status": "pending"}, {"id": "cap_1", "status": "solved", "token": "t"}])
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), next(answers2))[1]  # type: ignore[method-assign]
    r = sbx.solve_captcha("turnstile", "0x4AAAAAAABkMYinukE8nzYS", "https://example.com/contact", wait_sec=60)
    assert r["token"] == "t"
    assert calls[0] == ("POST", "/sandboxes/sbx_1/browser-captcha", {"kind": "turnstile", "siteKey": "0x4AAAAAAABkMYinukE8nzYS", "url": "https://example.com/contact"})
    assert calls[1] == ("GET", "/sandboxes/sbx_1/browser-captcha/cap_1?wait=55", None)


def test_fill_card() -> None:
    qr, calls = client()
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), {"id": "sbx_1", "status": "running"})[1]  # type: ignore[method-assign]
    sbx = qr.get("sbx_1")
    sbx.fill_card("privacy", "tok_1", sites=["shop.example.com"])
    assert calls[-1] == ("POST", "/sandboxes/sbx_1/browser-fill-card", {"secret": "privacy", "card": "tok_1", "submit": False, "sites": ["shop.example.com"]})


def test_browser_look_and_act() -> None:
    qr, calls = client()
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), {"id": "sbx_1", "status": "running"})[1]  # type: ignore[method-assign]
    sbx = qr.get("sbx_1")
    sbx.browser_look(max_chars=500)
    assert calls[-1] == ("POST", "/sandboxes/sbx_1/browser-look", {"maxChars": 500})
    sbx.browser_look(screenshot=True)
    assert calls[-1] == ("POST", "/sandboxes/sbx_1/browser-look", {"screenshot": True})
    sbx.browser_act("click", id=12)
    assert calls[-1] == ("POST", "/sandboxes/sbx_1/browser-act", {"action": "click", "id": 12})


def test_continue_a_paused_run() -> None:
    paused = {"id": "run_1", "status": "paused", "paused": {"kind": "budget", "why": "budget ($2.00)"}, "steps": []}
    qr, calls = client()
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), paused)[1]  # type: ignore[method-assign]
    assert qr.runs.wait("run_1")["status"] == "paused", "a paused run waits for a person, so wait() returns it"
    qr.runs.continue_("run_1", guards={"budgetUsd": 4}, note="Use pnpm")
    qr.runs.continue_("run_1")
    assert calls == [
        ("GET", "/runs/run_1", None),
        ("POST", "/runs/run_1/continue", {"guards": {"budgetUsd": 4}, "note": "Use pnpm"}),
        ("POST", "/runs/run_1/continue", {}),
    ]
    from quietrobot_sandboxes._cli_runs import _run_line, cmd_graph_run, run_parser

    assert "budget ($2.00): qr run continue run_1" in _run_line(paused)
    calls.clear()
    assert cmd_graph_run(qr, run_parser().parse_args(["continue", "run_1", "--budget", "4", "--max-loops", "9"])) == 0
    assert calls == [("POST", "/runs/run_1/continue", {"guards": {"maxLoops": 9, "budgetUsd": 4.0}})]


def test_alerts() -> None:
    qr, calls = client()
    qr.alerts()
    qr.alerts(state="muted", run="run_1", limit=5)
    qr.mute_alert("alr_1")
    qr.mute_alert("alr_1", minutes=60)
    qr.unmute_alert("alr_1")
    qr.alert_settings()
    assert [c[:3] for c in calls] == [
        ("GET", "/alerts", {}),
        ("GET", "/alerts?state=muted&run=run_1&limit=5", {}),
        ("POST", "/alerts/alr_1/mute", {}),
        ("POST", "/alerts/alr_1/mute", {"minutes": 60}),
        ("DELETE", "/alerts/alr_1/mute", {}),
        ("GET", "/alerts/settings", {}),
    ]
    # None turns a rule off, so it has to be sent.
    sent: List[Any] = []
    qr.request = lambda *a, **kw: sent.append((a, kw))  # type: ignore[method-assign]
    qr.update_alert_settings({"stalledMinutes": None})
    assert sent == [(("PATCH", "/alerts/settings", {"stalledMinutes": None}), {"keep_none": True})]


def test_logs() -> None:
    qr, calls = client()
    qr.search_logs()
    qr.search_logs("not found", sandbox_id="sbx_1", failed=True, from_time=datetime(2027, 1, 15, 9, tzinfo=timezone.utc), before=7, output_chars=0)
    qr.search_all_logs()
    qr.search_all_logs("not found", source="jobs", failed=True, from_time=datetime(2027, 1, 15, 9, tzinfo=timezone.utc), before="abc", limit=5)
    qr.trace("my box")
    qr.trace("run_1", before="2027-01-15T09:00:00.000Z")
    assert [c[1] for c in calls] == [
        "/logs",
        "/logs?q=not+found&sandboxId=sbx_1&failed=true&from=2027-01-15T09%3A00%3A00%2B00%3A00&before=7&outputChars=0",
        "/logs/all",
        "/logs/all?q=not+found&source=jobs&failed=true&from=2027-01-15T09%3A00%3A00%2B00%3A00&before=abc&limit=5",
        "/traces/my%20box",
        "/traces/run_1?before=2027-01-15T09%3A00%3A00.000Z",
    ]


def test_domains() -> None:
    qr = Sandboxes(api_key="qr_live_x", base_url="https://example.invalid")
    calls: List[Tuple[str, str, Any]] = []
    qr.request = lambda m, p, b=None, **_: (calls.append((m, p, b)), {"domains": []})[1]  # type: ignore[method-assign]
    qr.domains()
    qr.domains("sbx_1")
    qr.add_domain("demo.example.com", "sbx_1", 3000)
    qr.verify_domain("demo.example.com")
    qr.point_domain("demo.example.com", None, None)
    qr.get_domain("demo.example.com")
    qr.remove_domain("demo.example.com")
    assert calls == [
        ("GET", "/domains", None),
        ("GET", "/domains?sandboxId=sbx_1", None),
        ("POST", "/domains", {"hostname": "demo.example.com", "sandboxId": "sbx_1", "port": 3000}),
        ("POST", "/domains/demo.example.com/verify", None),
        ("PATCH", "/domains/demo.example.com", {"sandboxId": None, "port": None}),
        ("GET", "/domains/demo.example.com", None),
        ("DELETE", "/domains/demo.example.com", None),
    ]


def test_domains_cli(capsys: Any, monkeypatch: Any) -> None:
    from quietrobot_sandboxes import cli

    waiting = {"hostname": "demo.example.com", "status": "pending", "sandboxId": "sbx_1", "port": 3000, "shareUrl": None, "problem": "no record yet",
               "dns": {"cname": [{"type": "CNAME", "name": "demo.example.com", "value": "abc.domains.example.dev"}], "txt": [{"type": "TXT", "name": "_quietrobot.demo.example.com", "value": "quietrobot-domain=abc"}]}}
    answers = [waiting, {**waiting, "status": "verified", "problem": None, "shareUrl": "https://demo.example.com"}]
    monkeypatch.setenv("QR_API_KEY", "qr_live_x")
    monkeypatch.setattr(cli.Sandboxes, "request", lambda self, m, p, b=None, **_: answers.pop(0))
    assert cli.main(["domains", "verify", "demo.example.com"]) == 1
    out = capsys.readouterr().out
    assert "no record yet" in out and "abc.domains.example.dev" in out and "quietrobot-domain=abc" in out
    assert cli.main(["domains", "verify", "demo.example.com"]) == 0
    assert "opens port 3000 of sbx_1\nhttps://demo.example.com" in capsys.readouterr().out
    assert cli.main(["domains", "add", "demo.example.com", "sbx_1"]) == 2


def test_registry_logins_and_a_template_of_an_image() -> None:
    qr, calls = client()
    send = qr.request
    qr.request = lambda *a, **kw: {**send(*a, **kw), "registries": [{"id": "rgl_1"}]}  # type: ignore[method-assign]
    qr.add_registry("ghcr.io/acme", "me", "p")
    assert qr.registries() == [{"id": "rgl_1"}]
    qr.delete_registry("rgl_1")
    qr.create_template("app", image="ghcr.io/acme/app:1", wait=False)
    qr.rebuild_template("app", image="ghcr.io/acme/app:2")
    assert calls == [
        ("POST", "/registries", {"address": "ghcr.io/acme", "username": "me", "password": "p"}),
        ("GET", "/registries", {}),
        ("DELETE", "/registries/rgl_1", {}),
        ("POST", "/templates", {"name": "app", "image": "ghcr.io/acme/app:1"}),
        ("POST", "/templates/app/builds", {"image": "ghcr.io/acme/app:2"}),
    ]


def test_cli_registries_reads_the_password_from_stdin(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    sent: List[Any] = []

    def request(_: Any, method: str, path: str, body: Any = None, **__: Any) -> Any:
        sent.append((method, path, body))
        return {"address": "ghcr.io/acme"} if method == "POST" else {"registries": []}

    monkeypatch.setattr(Sandboxes, "request", request)
    monkeypatch.setattr("sys.stdin", io.StringIO("s3cret\n"))
    assert main(["registries", "add", "ghcr.io/acme", "--username", "me", "--stdin", "--api-key", "qr_live_x"]) == 0
    assert sent == [("POST", "/registries", {"address": "ghcr.io/acme", "username": "me", "password": "s3cret"})]
    assert main(["registries", "--api-key", "qr_live_x"]) == 0
    out = capsys.readouterr().out
    assert "ghcr.io/acme saved" in out and "no registry logins yet" in out and "s3cret" not in out
    with pytest.raises(SystemExit):
        main(["build", "app", "--api-key", "qr_live_x"])
