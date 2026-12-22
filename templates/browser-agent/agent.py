"""Quiet Robot Browser Agent CLI.

Combines Quiet Robot's microVM Agent Browser (warm Chrome mode,
Watch live, saved logins, human help handoffs, and budget-gated Privacy cards),
Chrome DevTools-style a11y snapshots and debugging tools, and parallel isolated
browser subagents.

Examples:
    # Single task (uses the pre-built browser-agent template immediately)
    python agent.py "Find today's top three Rust stories on news.ycombinator.com"

    # Parallel browser subagents across marketplaces with domain allowlists
    python agent.py \
      --task 'Search cars.com for 2022 RAV4 Hybrid under $30,000' \
      --task 'Search autotrader.com for 2022 RAV4 Hybrid under $30,000' \
      --allow cars.com --allow www.cars.com --allow autotrader.com --allow www.autotrader.com

    # Funded $15 agent checkout via Doppler + Quiet Robot Privacy card governance
    doppler run -- python agent.py \
      --budget-usd 15 --merchant shop.example.com \
      --allow shop.example.com --live \
      'Buy one USB-C cable under $15 on shop.example.com'
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Mapping, Sequence

from orchestrator import BrowserTask, DEFAULT_MAX_CONCURRENCY, DEFAULT_MODEL, run_parallel_tasks
from policy import BudgetConfig, CardConfig, PolicyError, normalize_allowlist, parse_budget_usd, sanitize_task_id


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent.py",
        description="Run one or more parallel Quiet Robot browser subagents inside isolated microVMs.",
    )
    parser.add_argument("prompt", nargs="*", help="Single browsing task prompt (alternative to --task).")
    parser.add_argument(
        "--task",
        action="append",
        dest="tasks",
        default=[],
        help="Add a task to run in parallel (repeat --task for multiple isolated browser microVMs).",
    )
    parser.add_argument(
        "--tasks-file",
        help="JSON file containing a list of task strings or {id, prompt, allow_domains, ...} objects.",
    )
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        help="Allowlist domain (e.g. 'example.com' or '*.example.com'). Enforced by both microVM egress and URL guard.",
    )
    parser.add_argument("--login", help="Saved Quiet Robot browser login name to load at start.")
    parser.add_argument("--mode", choices=("chrome", "light"), default="chrome", help="Browser presentation mode.")
    parser.add_argument("--proxy", help="Saved Quiet Robot browser proxy name or id.")
    parser.add_argument("--residential", help="Two-letter country code for residential routing (e.g. 'us').")
    parser.add_argument("--signed", action="store_true", help="Sign HTTPS requests with Web Bot Auth.")
    parser.add_argument("--timezone", help="IANA timezone override (e.g. 'America/New_York').")
    parser.add_argument("--locale", help="BCP-47 locale override (e.g. 'en-US').")
    parser.add_argument("--screen", help="Desktop screen size (e.g. '1440x900').")
    parser.add_argument("--humanize", action="store_true", help="Enable host-planned human-like mouse/typing/scroll.")
    parser.add_argument(
        "--allow-unmanaged-browser",
        action="store_true",
        help="Allow launching plain headless Chromium if warm qr-browser is unreachable (light mode only, no managed options).",
    )
    parser.add_argument("--stage", action="append", default=[], help="Local file to stage for upload_file.")
    parser.add_argument("--live", action="store_true", help="Expose private Watch live URL (port 9300) at start.")
    parser.add_argument(
        "--budget-usd",
        help="Enable governed checkout with a single-session limit in USD (e.g. 15; every purchase waits for human approval).",
    )
    parser.add_argument(
        "--merchant",
        action="append",
        default=[],
        help="Allowed merchant domain for purchases (repeat for multiple).",
    )
    parser.add_argument(
        "--other-merchants",
        choices=("ask", "block"),
        default="ask",
        help="Behavior for merchants outside --merchant ('ask' or 'block').",
    )
    parser.add_argument(
        "--card-secret",
        help="Quiet Robot saved Privacy secret name (defaults to QR_CARD_SECRET env, e.g. from Doppler).",
    )
    parser.add_argument(
        "--card-token",
        help="Privacy virtual card token. Prefer the QR_CARD_TOKEN env (e.g. from Doppler): an argument shows in shell history and the process list.",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Claude model (default: {DEFAULT_MODEL}).")
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=40,
        help="Maximum model/tool loop iterations per task (default: 40).",
    )
    parser.add_argument("--max-concurrency", type=int, default=DEFAULT_MAX_CONCURRENCY)
    parser.add_argument("--output-dir", default="shots", help="Directory for screenshots and verification ledger.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print full JSON results to stdout.")
    return parser


def build_tasks_from_args(
    args: argparse.Namespace,
    env: Mapping[str, str],
) -> list[BrowserTask]:
    """Converts parsed CLI arguments and environment into validated BrowserTask definitions."""
    allow_domains = normalize_allowlist(args.allow)
    budget: BudgetConfig | None = None
    if args.budget_usd is not None:
        budget = parse_budget_usd(
            args.budget_usd,
            merchants=args.merchant,
            other_merchants=args.other_merchants,
        )

    card_secret = (args.card_secret or env.get("QR_CARD_SECRET") or "").strip()
    card_token = (args.card_token or env.get("QR_CARD_TOKEN") or "").strip()
    card: CardConfig | None = None
    if card_secret or card_token:
        if not (card_secret and card_token):
            raise PolicyError("Both QR_CARD_SECRET (--card-secret) and QR_CARD_TOKEN (--card-token) are required.")
        card = CardConfig(secret_name=card_secret, card_token=card_token)

    output_dir = Path(args.output_dir)
    raw_specs: list[dict[str, object]] = []

    if args.tasks_file:
        loaded = json.loads(Path(args.tasks_file).read_text(encoding="utf-8"))
        if not isinstance(loaded, list) or not loaded:
            raise PolicyError("--tasks-file must contain a non-empty JSON array.")
        for idx, item in enumerate(loaded, start=1):
            if isinstance(item, str):
                raw_specs.append({"id": f"task-{idx}", "prompt": item})
            elif isinstance(item, dict) and isinstance(item.get("prompt"), str):
                raw_specs.append(item)
            else:
                raise PolicyError(f"Invalid task entry at index {idx - 1} in --tasks-file.")

    for idx, text in enumerate(args.tasks, start=len(raw_specs) + 1):
        raw_specs.append({"id": f"task-{idx}", "prompt": text})

    positional = " ".join(args.prompt).strip()
    if positional:
        raw_specs.append({"id": f"task-{len(raw_specs) + 1}", "prompt": positional})

    if not raw_specs:
        raw_specs.append({"id": "task-1", "prompt": "Open example.com and tell me what the page says."})

    if args.max_concurrency < 1:
        raise PolicyError("--max-concurrency must be at least 1.")
    if args.max_iterations < 1:
        raise PolicyError("--max-iterations must be at least 1.")
    if budget is not None and len(raw_specs) > 1:
        raise PolicyError(
            "--budget-usd applies to a single browser session and cannot be combined with multiple parallel tasks."
        )

    tasks: list[BrowserTask] = []
    seen_ids: set[str] = set()
    for idx, spec in enumerate(raw_specs, start=1):
        task_id = sanitize_task_id(str(spec.get("id") or f"task-{idx}"))
        if task_id in seen_ids:
            raise PolicyError(f"Duplicate task id {task_id!r}.")
        seen_ids.add(task_id)

        spec_allow = spec.get("allow_domains")
        if spec_allow is not None:
            if not isinstance(spec_allow, list) or not all(isinstance(x, str) for x in spec_allow):
                raise PolicyError(f"Task {task_id!r} allow_domains must be a JSON array of domain strings.")
            if not spec_allow and allow_domains:
                raise PolicyError(
                    f"Task {task_id!r} allow_domains cannot be empty when --allow is set; "
                    "omit allow_domains to inherit the global allowlist."
                )
            task_allow = normalize_allowlist(spec_allow)
        else:
            task_allow = allow_domains

        spec_stage = spec.get("stage_files")
        if spec_stage is not None:
            if not isinstance(spec_stage, list) or not all(isinstance(x, str) for x in spec_stage):
                raise PolicyError(f"Task {task_id!r} stage_files must be a JSON array of file paths.")
            task_stage = tuple(spec_stage)
        else:
            task_stage = tuple(args.stage)

        task_mode = str(spec.get("browser_mode") or args.mode)
        if task_mode not in ("chrome", "light"):
            raise PolicyError(f"Task {task_id!r} browser_mode must be 'chrome' or 'light', got {task_mode!r}.")

        tasks.append(
            BrowserTask(
                task_id=task_id,
                prompt=str(spec["prompt"]),
                allow_domains=task_allow,
                browser_login=str(spec.get("browser_login") or args.login) if (spec.get("browser_login") or args.login) else None,
                browser_mode=task_mode,
                proxy=args.proxy,
                residential=args.residential,
                signed=bool(args.signed),
                timezone=args.timezone,
                locale=args.locale,
                screen=args.screen,
                stage_files=task_stage,
                budget=budget,
                card=card,
                expose_live=bool(args.live or budget is not None),
                allow_unmanaged_browser=bool(args.allow_unmanaged_browser),
                humanize=bool(args.humanize),
                output_dir=output_dir,
                model=args.model,
                max_iterations=args.max_iterations,
            )
        )
    return tasks


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        tasks = build_tasks_from_args(args, env if env is not None else os.environ)
    except (PolicyError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    import anthropic
    from quietrobot_sandboxes import Sandboxes

    qr = Sandboxes()
    client = anthropic.Anthropic()
    results = run_parallel_tasks(
        tasks,
        qr_client=qr,
        anthropic_client=client,
        max_concurrency=args.max_concurrency,
        log=lambda msg: print(msg, file=sys.stderr),
    )

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger_file = out_dir / "ledger.json"
    ledger_file.write_text(
        json.dumps([r.to_dict() for r in results], indent=2),
        encoding="utf-8",
    )

    if args.as_json:
        print(json.dumps([r.to_dict() for r in results], indent=2))
    else:
        for res in results:
            if len(results) > 1:
                print(f"=== {res.task_id} ({res.sandbox_id or 'no-sandbox'}) ===")
            if res.error:
                print(f"ERROR: {res.error}", file=sys.stderr)
            elif res.stop_reason == "refusal":
                print("The model declined this task.", file=sys.stderr)
            if res.answer:
                print(res.answer)
            origins = res.ledger.get("origins") or []
            print(
                f"[verified: {res.ledger.get('steps', 0)} steps, origins={origins or ['none']}, "
                f"ledger={ledger_file}]",
                file=sys.stderr,
            )

    return 1 if any(r.error for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
