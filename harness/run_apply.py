"""Apply Run CLI: change only the settings the user approves, from an Audit Run report."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:  # allows `python harness/run_apply.py`
    sys.path.insert(0, str(REPO_ROOT))

from harness.parse_stream import _find_objects, parse_stream_jsonl  # noqa: E402
from harness.run_audit import (  # noqa: E402
    TIMEOUT_EXIT_CODE,
    build_allowed_tools,
    build_claude_command,
    load_checklist,
    run_claude,
    runs_dir_allowed,
    write_json,
)

PROMPT_TEMPLATE = REPO_ROOT / "harness" / "prompts" / "apply_system.md"
PLACEHOLDER = "{{APPROVED_ITEMS}}"
# Only checklist text reaches the prompt: report text comes from the phone screen.
PROMPT_FIELDS = ("settings_path", "what_to_read", "optimal_value", "impact_tier", "notes")
CONFIRM_WORD = "APPLY"


def clean(value: object, limit: int = 60) -> str:
    """One printable line, so report text cannot forge table rows or terminal codes."""
    text = " ".join(str(value).split())
    text = "".join(char for char in text if char.isprintable())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def load_candidates(report_path: Path, checklist: dict) -> list[dict]:
    """Checklist items the Audit Run marked suboptimal, in checklist order."""
    report = json.loads(report_path.read_text(encoding="utf-8"))
    result = report.get("result_json") if isinstance(report, dict) else None
    items = result.get("items") if isinstance(result, dict) else None
    if not isinstance(items, list) or not items:
        raise ValueError(f"{report_path.name}: no 'result_json.items'; not an Audit Run report.json")
    latest = {i["id"]: i for i in items if isinstance(i, dict) and isinstance(i.get("id"), str)}
    candidates = []
    for item in checklist["items"]:
        found = latest.get(item["id"])
        if found and str(found.get("status", "")).strip().lower() == "suboptimal":
            candidates.append({**item, "observed": found.get("observed_summary", "")})
    metadata = report.get("metadata")
    if isinstance(metadata, dict) and metadata.get("valid") is False:
        print("warning: this report is from an invalid Audit Run; check each value on the iPhone")
    return candidates


def format_table(candidates: list[dict]) -> str:
    rows = [("ID", "IMPACT", "APPLY SAFETY", "OBSERVED", "TARGET", "SETTINGS PATH")]
    for item in candidates:
        safety = (
            "apply_safe: true"
            if item.get("apply_safe") is True
            else "apply_safe: false (requires human review)"
        )
        rows.append((
            item["id"],
            clean(item["impact_tier"]),
            safety,
            clean(item["observed"], 40),
            clean(item["optimal_value"]),
            clean(item["settings_path"], 90),
        ))
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows
    )


def select_items(candidates: list[dict], answer: str) -> list[dict]:
    """Resolve the approval answer. Empty means cancel; unknown ids raise ValueError."""
    answer = answer.strip()
    if answer.lower() in ("", "q"):
        return []
    if answer.lower() == "safe":
        return [item for item in candidates if item.get("apply_safe") is True]
    wanted = [part.strip() for part in answer.split(",") if part.strip()]
    known = {item["id"] for item in candidates}
    unknown = [part for part in wanted if part not in known]
    if unknown:
        raise ValueError(f"not a suboptimal item id: {', '.join(clean(u) for u in unknown)}")
    return [item for item in candidates if item["id"] in wanted]


def render_prompt(items: list[dict], template_path: Path = PROMPT_TEMPLATE) -> str:
    template = template_path.read_text(encoding="utf-8")
    if PLACEHOLDER not in template:
        raise ValueError(f"{template_path}: missing {PLACEHOLDER}")
    blocks = []
    for item in items:
        lines = [f"### {item['id']}"]
        lines += [f"- {f}: {' '.join(str(item[f]).split())}" for f in PROMPT_FIELDS if item.get(f)]
        blocks.append("\n".join(lines))
    return template.replace(PLACEHOLDER, "\n\n".join(blocks))


def build_apply_config(backend: Path) -> dict:
    """The backend config with mutations enabled. Fails closed on a backend without --read-only."""
    config = json.loads(backend.read_text(encoding="utf-8"))
    servers = config.get("mcpServers") if isinstance(config, dict) else None
    if not isinstance(servers, dict) or not servers:
        raise ValueError(f"{backend}: 'mcpServers' must be a non-empty object")
    for name, server in servers.items():
        args = server.get("args") if isinstance(server, dict) else None
        if not isinstance(args, list) or "--read-only" not in args:
            raise ValueError(f"{backend}: server '{name}' has no --read-only argument to replace")
        server["args"] = ["--allow-mutations" if a == "--read-only" else a for a in args]
        server["env"] = {**server.get("env", {}), "ALLOW_MUTATIONS": "1"}
    return config


def add_approved_items(config: dict, approved: list[str]) -> None:
    """Hand the approved ids to the server, so it can enforce them itself."""
    joined = ",".join(approved)
    for server in config["mcpServers"].values():
        server["args"] += ["--approved-items", joined]
        server["env"]["APPROVED_ITEMS"] = joined


def find_apply_report(result_text: str) -> dict | None:
    reports = [obj for obj in _find_objects(result_text) if "applied_items" in obj]
    return reports[-1] if reports else None


def find_failures(summary: dict, report: dict | None, approved: list[str], server_names: list[str], exit_code: int) -> list[str]:
    """Reason codes for why this Apply Run must not count as clean."""
    report = report or {}
    applied = report.get("applied_items")
    entries = [e for e in applied if isinstance(e, dict)] if isinstance(applied, list) else []
    verified = {str(e.get("id")) for e in entries if e.get("verified") is True}
    prefixes = tuple(f"mcp__{name}__" for name in server_names)
    checks = {
        "subprocess_nonzero": exit_code != 0,
        "is_error": bool(summary.get("is_error")),
        "report_missing": not report,
        "status_not_pass": report.get("status") != "pass",
        "unapproved_item_reported": any(str(e.get("id")) not in approved for e in entries),
        "approved_item_unverified": any(item_id not in verified for item_id in approved),
        "not_returned_home": report.get("returned_home") is not True,
        "errors_reported": bool(report.get("errors")),
        "hook_events_detected": summary.get("hook_events_count", 0) > 0,
        "unexpected_mcp_tool": any(
            not str(tool).startswith(prefixes) for tool in summary.get("init_tools") or []
        ),
    }
    return [code for code, failed in checks.items() if failed]


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="run_apply", description=__doc__)
    parser.add_argument("--report", type=Path, required=True, help="Audit Run report.json")
    parser.add_argument("--checklist", type=Path, default=REPO_ROOT / "checklist" / "battery-v1.yaml")
    parser.add_argument("--backend", type=Path, default=REPO_ROOT / "configs" / "mcp-custom.json")
    parser.add_argument("--model", default="claude-sonnet-5-6")
    parser.add_argument("--max-turns", type=int, default=60)
    parser.add_argument("--runs-dir", type=Path, default=REPO_ROOT / "runs")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--timeout-seconds", type=int, default=600)
    return parser.parse_args(argv)


def stdin_is_tty() -> bool:
    return sys.stdin is not None and sys.stdin.isatty()


def main(
    argv: list[str] | None = None,
    input_fn: Callable[[str], str] = input,
    is_tty: Callable[[], bool] = stdin_is_tty,
) -> int:
    args = parse_args(argv)
    if not runs_dir_allowed(args.runs_dir):
        print("error: --runs-dir inside the repo must be under runs/ or tmp/", file=sys.stderr)
        return 2
    try:
        checklist = load_checklist(args.checklist)
        candidates = load_candidates(args.report, checklist)
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    if not candidates:
        print("No suboptimal items to apply.")
        return 0
    print(format_table(candidates))
    if args.dry_run:
        print("\nDry run: nothing was modified.")
        return 0
    if not is_tty():
        print("Refusing to apply settings: interactive TTY required for confirmation.", file=sys.stderr)
        return 2

    try:
        # Checked before prompting, so approval is never asked for a run that cannot start.
        config = build_apply_config(args.backend)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    cancelled = "Cancelled. No settings were modified."
    try:
        selected = select_items(
            candidates,
            input_fn("\nItem IDs to approve (comma-separated), 'safe', or q to cancel: "),
        )
        if not selected:
            print(cancelled)
            return 0
        print("\nThese settings will be modified on the iPhone:")
        print(format_table(selected))
        if input_fn(f"Type {CONFIRM_WORD} to proceed (anything else cancels): ") != CONFIRM_WORD:
            print(cancelled)
            return 0
    except (EOFError, KeyboardInterrupt):
        print(f"\n{cancelled}")
        return 0
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        print(cancelled)
        return 2

    approved = [item["id"] for item in selected]
    try:
        prompt = render_prompt(selected)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    started = datetime.now(timezone.utc)
    run_dir = args.runs_dir.resolve() / f"{started:%Y%m%dT%H%M%SZ}-apply"
    run_dir.mkdir(parents=True)
    mcp_config = run_dir / "mcp-apply.json"
    add_approved_items(config, approved)
    write_json(mcp_config, config)
    raw_path = run_dir / "raw.jsonl"

    server_names = list(config["mcpServers"])
    command = build_claude_command(
        mcp_config, args.model, build_allowed_tools(server_names), args.max_turns, prompt
    )
    try:
        exit_code = run_claude(command, raw_path, args.timeout_seconds)
    except OSError as error:
        print(f"error: could not run claude: {error}", file=sys.stderr)
        return 127
    except KeyboardInterrupt:
        print(f"\nInterrupted. Settings may be partly changed; check the iPhone. Log: {shlex.quote(str(raw_path))}")
        return 130

    summary = parse_stream_jsonl(raw_path)
    report = find_apply_report(summary["result_text"])
    failures = find_failures(summary, report, approved, server_names, exit_code)
    write_json(run_dir / "apply_report.json", {
        "result": report,
        "approved_item_ids": approved,
        "metadata": {
            "timestamp_utc": started.isoformat(timespec="seconds"),
            "model": args.model,
            "exit_code": exit_code,
            "total_cost_usd": summary.get("total_cost_usd"),
            "valid": not failures,
            "failure_reasons": failures,
        },
    })

    entries = (report or {}).get("applied_items")
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict):
            state = "verified" if entry.get("verified") is True else "NOT VERIFIED"
            print(
                f"{clean(entry.get('id'))}: {clean(entry.get('previous_state'), 40)} -> "
                f"{clean(entry.get('new_state'), 40)} [{state}]"
            )
    print(f"\nRun directory: {run_dir}")
    if failures:
        print(
            f"error: Apply Run not clean: {', '.join(failures)}. Check the iPhone; settings may be partly changed.",
            file=sys.stderr,
        )
    if exit_code == TIMEOUT_EXIT_CODE:
        print(f"error: claude timed out after {args.timeout_seconds}s", file=sys.stderr)
        return TIMEOUT_EXIT_CODE
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
