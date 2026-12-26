"""Benchmark Harness CLI: run one read-only Audit Run against a Control Backend."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:  # allows `python harness/run_audit.py`
    sys.path.insert(0, str(REPO_ROOT))

PROMPT_TEMPLATE = REPO_ROOT / "harness" / "prompts" / "audit_system.md"
PLACEHOLDER = "{{CHECKLIST_ITEMS}}"
DISALLOWED_TOOLS = "Bash,Edit,Write,Read,Glob,Grep,WebFetch,WebSearch"
ITEM_FIELDS = ("id", "category", "settings_path", "what_to_read", "optimal_value", "impact_tier", "notes")
REQUIRED_ITEM_FIELDS = ("id", "settings_path", "what_to_read", "optimal_value", "impact_tier")
TIMEOUT_EXIT_CODE = 124


def load_server_names(backend: Path) -> list[str]:
    config = json.loads(backend.read_text(encoding="utf-8"))
    servers = config.get("mcpServers") if isinstance(config, dict) else None
    if not isinstance(servers, dict) or not servers:
        raise ValueError(f"{backend}: 'mcpServers' must be a non-empty object")
    return list(servers)


def build_allowed_tools(server_names: list[str]) -> str:
    return ",".join(f"mcp__{name}__*" for name in server_names)


def load_checklist(path: Path) -> dict:
    checklist = yaml.safe_load(path.read_text(encoding="utf-8"))
    items = checklist.get("items") if isinstance(checklist, dict) else None
    if not isinstance(items, list) or not items:
        raise ValueError(f"{path}: 'items' must be a non-empty list")
    for index, item in enumerate(items):
        missing = [f for f in REQUIRED_ITEM_FIELDS if not isinstance(item, dict) or not item.get(f)]
        if missing:
            raise ValueError(f"{path}: item {index} is missing {', '.join(missing)}")
    duplicates = [i for i, n in Counter(item["id"] for item in items).items() if n > 1]
    if duplicates:
        raise ValueError(f"{path}: duplicate item ids: {', '.join(duplicates)}")
    return checklist


def render_prompt(checklist: dict, template_path: Path = PROMPT_TEMPLATE) -> str:
    template = template_path.read_text(encoding="utf-8")
    if PLACEHOLDER not in template:
        raise ValueError(f"{template_path}: missing {PLACEHOLDER}")
    blocks = []
    for item in checklist["items"]:
        lines = [f"### {item['id']}"]
        lines += [f"- {f}: {' '.join(str(item[f]).split())}" for f in ITEM_FIELDS[1:] if item.get(f)]
        blocks.append("\n".join(lines))
    return template.replace(PLACEHOLDER, "\n\n".join(blocks))


def build_claude_command(backend: Path, model: str, allowed_tools: str, max_turns: int, prompt: str) -> list[str]:
    return [
        "claude", "-p",
        "--model", model,
        # Isolation: no user settings, hooks, plugins, built-in tools or saved
        # sessions, so nothing skews the benchmark or copies phone data out of runs/.
        "--setting-sources", "",
        "--settings", '{"disableAllHooks":true}',
        "--no-session-persistence",
        "--tools", "",
        "--permission-mode", "dontAsk",
        "--strict-mcp-config",
        "--mcp-config", str(backend),
        "--allowedTools", allowed_tools,
        "--disallowedTools", DISALLOWED_TOOLS,
        "--output-format", "stream-json",
        "--verbose",
        "--max-turns", str(max_turns),
        prompt,
    ]


def run_claude(command: list[str], raw_path: Path, timeout_seconds: int) -> int:
    """Stream stdout+stderr to raw_path. Kills the whole process group (MCP servers included)."""
    with raw_path.open("wb") as raw:
        # cwd matters: Control Backends read project-scoped config (.mirroir-mcp/).
        process = subprocess.Popen(
            command,
            cwd=REPO_ROOT,
            env={**os.environ, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"},
            stdin=subprocess.DEVNULL,
            stdout=raw,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            return process.wait(timeout=timeout_seconds)
        except BaseException as error:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            if isinstance(error, subprocess.TimeoutExpired):
                return TIMEOUT_EXIT_CODE
            raise


def public_path(path: Path) -> str:
    """Repo-relative path, or bare filename, so summaries never leak home directories."""
    resolved = path.resolve()
    if resolved.is_relative_to(REPO_ROOT):
        return resolved.relative_to(REPO_ROOT).as_posix()
    return resolved.name


def runs_dir_allowed(runs_dir: Path) -> bool:
    """Outside the repo, or under its gitignored runs/ or tmp/."""
    resolved = runs_dir.resolve()
    for parent in (resolved, *resolved.parents):
        # samefile, not string prefix: macOS paths are usually case-insensitive.
        if parent.exists() and parent.samefile(REPO_ROOT):
            return resolved.relative_to(parent).parts[:1] in (("runs",), ("tmp",))
    return True


def find_failures(report: dict, server_names: list[str], model: str, exit_code: int) -> list[str]:
    """Reason codes for why this run must not count as a valid Audit Run."""
    tools = report.get("init_tools") or []
    prefixes = tuple(f"mcp__{name}__" for name in server_names)
    statuses = {
        s.get("name"): s.get("status") for s in report.get("mcp_servers") or [] if isinstance(s, dict)
    }
    checks = {
        "subprocess_nonzero": exit_code != 0,
        "is_error": bool(report.get("is_error")),
        "report_missing": not report.get("report_found"),
        "invalid_report_status": report.get("report_status") not in ("pass", "partial"),
        "empty_or_invalid_items": report.get("items_is_nonempty_list") is not True,
        "settings_modified_not_false": report.get("settings_modified") is not False,
        "hook_events_detected": report.get("hook_events_count", 0) > 0,
        "no_tools_loaded": not tools,
        "unexpected_mcp_tool": any(not str(tool).startswith(prefixes) for tool in tools),
        "model_mismatch": report.get("init_model") != model,
        "unexpected_plugins": bool(report.get("non_builtin_plugins")),
        "mcp_server_not_connected": any(statuses.get(name) != "connected" for name in server_names),
    }
    return [code for code, failed in checks.items() if failed]


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")


def format_metrics(summary: dict) -> str:
    rows: list[tuple[str, object]] = []

    def add(prefix: str, value: object) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                add(f"{prefix}.{key}" if prefix else str(key), child)
        elif isinstance(value, list):
            rows.append((prefix, f"{len(value)} entries"))
        else:
            text = " ".join(str(value).split())
            rows.append((prefix, text if len(text) <= 80 else text[:77] + "..."))

    add("", summary)
    width = max((len(name) for name, _ in rows), default=0)
    return "\n".join(f"{name:<{width}}  {value}" for name, value in rows)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="run_audit", description=__doc__)
    parser.add_argument("--backend", type=Path, required=True, help="MCP config JSON")
    parser.add_argument("--checklist", type=Path, default=REPO_ROOT / "checklist" / "battery-v1.yaml")
    parser.add_argument("--model", default="claude-sonnet-5-6")
    parser.add_argument("--max-turns", type=int, default=80)
    parser.add_argument("--runs-dir", type=Path, default=REPO_ROOT / "runs")
    parser.add_argument("--out", type=Path, help="also write the sanitized summary JSON here")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--timeout-seconds", type=int, default=600)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        backend = args.backend.resolve()
        server_names = load_server_names(backend)
        checklist = load_checklist(args.checklist)
        prompt = render_prompt(checklist)
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    if not runs_dir_allowed(args.runs_dir):
        print("error: --runs-dir inside the repo must be under runs/ or tmp/", file=sys.stderr)
        return 2

    command = build_claude_command(backend, args.model, build_allowed_tools(server_names), args.max_turns, prompt)

    if args.dry_run:
        print(shlex.join(command[:-1]) + " '<rendered prompt>'")
        print(f"Rendered prompt length: {len(prompt)} chars")
        return 0

    # Imported before the run so a broken parser fails before the iPhone is touched.
    from harness.parse_stream import parse_stream_jsonl, sanitize_summary

    started = datetime.now(timezone.utc)
    run_dir = args.runs_dir / f"{started:%Y%m%dT%H%M%SZ}-{backend.stem}"
    run_dir.mkdir(parents=True)
    raw_path = run_dir / "raw.jsonl"

    clock = time.monotonic()
    try:
        exit_code = run_claude(command, raw_path, args.timeout_seconds)
    except OSError as error:
        print(f"error: could not run claude: {error}", file=sys.stderr)
        return 127

    wall_clock = round(time.monotonic() - clock, 1)

    report = parse_stream_jsonl(raw_path, [item["id"] for item in checklist["items"]])
    failures = find_failures(report, server_names, args.model, exit_code)
    metadata = {
        "timestamp_utc": started.isoformat(timespec="seconds"),
        "backend_name": ",".join(server_names),
        "backend_config": public_path(backend),
        "model": args.model,
        "checklist_path": public_path(args.checklist),
        "checklist_version": checklist.get("checklist_version"),
        "max_turns": args.max_turns,
        "exit_code": exit_code,
        "wall_clock_seconds": wall_clock,
        "valid": not failures,
        "failure_reasons": failures,
    }
    write_json(run_dir / "report.json", {**report, "metadata": metadata})
    public = sanitize_summary(report, checklist_path=args.checklist)
    metadata |= {key: public.get(key) for key in ("init_model", "total_cost_usd")}
    summary = {**public, "metadata": metadata}
    write_json(run_dir / "summary.json", summary)
    if args.out:
        write_json(args.out, summary)

    print(format_metrics(summary))
    print(f"\nRun directory: {run_dir}")
    if failures:
        print(f"error: invalid Audit Run: {', '.join(failures)}", file=sys.stderr)
    if exit_code == TIMEOUT_EXIT_CODE:
        print(f"error: claude timed out after {args.timeout_seconds}s", file=sys.stderr)
        return TIMEOUT_EXIT_CODE
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
