"""Parse `claude -p --output-format stream-json --verbose` output from an Audit Run.

`parse_stream_jsonl` returns the full summary, which holds personal device data.
Only the output of `sanitize_summary` may be written outside `runs/` or `tmp/`.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

import yaml

DEFAULT_CHECKLIST = Path(__file__).resolve().parent.parent / "checklist" / "battery-v1.yaml"

VERIFIED_STATUSES = ("optimal", "suboptimal")
KNOWN_STATUSES = (*VERIFIED_STATUSES, "skipped", "error")
REPORT_STATUSES = ("pass", "partial", "fail")
REDACTED = "[redacted]"
UNLISTED = "_unlisted"

_USAGE_KEYS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)
_TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,128}")
# Model ids, MCP server names and server statuses, e.g. "claude.ai Google Drive".
_LABEL = re.compile(r"[A-Za-z0-9_.:\[\] -]{1,64}")


def _as_dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _as_list(value: object) -> list:
    return value if isinstance(value, list) else []


def _as_number(value: object) -> int | float | None:
    """Return finite numbers only; `json` accepts NaN and Infinity."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _as_int(value: object) -> int | None:
    number = _as_number(value)
    return None if number is None else int(number)


def _find_objects(text: str) -> list[dict]:
    """Return the top-level JSON objects embedded in `text`, in order."""
    decoder = json.JSONDecoder()
    found: list[dict] = []
    start = text.find("{")
    while start != -1:
        try:
            value, end = decoder.raw_decode(text, start)
        except (ValueError, RecursionError):
            end = start + 1
        else:
            found.append(value)
        start = text.find("{", end)
    return found


def _extract_json(text: str) -> dict | None:
    """Return the last object with `items` (the final report), else the last object."""
    candidates = _find_objects(text)
    reports = [obj for obj in candidates if "items" in obj]
    return (reports or candidates or [None])[-1]


def _item_statuses(result_json: object) -> dict[str, str]:
    """Map each reported item id to its normalised status; the last entry wins."""
    statuses: dict[str, str] = {}
    for item in _as_list(_as_dict(result_json).get("items")):
        item = _as_dict(item)
        if isinstance(item.get("id"), str):
            statuses[item["id"]] = str(item.get("status", "")).strip().lower()
    return statuses


def _checklist_metrics(result_json: dict | None, expected_item_ids: list[str] | None) -> dict:
    statuses = _item_statuses(result_json)
    expected = list(dict.fromkeys(expected_item_ids or []))
    # Ids outside the checklist must not inflate accuracy.
    counted = [statuses[i] for i in expected if i in statuses] if expected else list(statuses.values())
    verified = sum(status in VERIFIED_STATUSES for status in counted)
    skipped = counted.count("skipped")
    return {
        "expected_items": len(expected),
        "reported_items": len(statuses),
        "verified_items": verified,
        "skipped_items": skipped,
        "error_items": counted.count("error"),
        "missing_item_ids": [i for i in expected if i not in statuses],
        "verified_rate": verified / len(expected) if expected else 0.0,
        "completion_rate": (verified + skipped) / len(expected) if expected else 0.0,
    }


def _non_builtin_plugins(plugins: object) -> list[str]:
    """Name the loaded plugins that do not ship with Claude Code."""
    names = []
    for plugin in _as_list(plugins):
        entry = _as_dict(plugin) or {"name": plugin}
        identifiers = (entry.get("name"), entry.get("source"))
        if entry.get("path") == "builtin" or any(
            isinstance(i, str) and i.endswith("@builtin") for i in identifiers
        ):
            continue
        names.append(next((i for i in identifiers if isinstance(i, str)), "unknown"))
    return names


def parse_stream_jsonl(path: Path, expected_item_ids: list[str] | None = None) -> dict:
    """Summarise a stream-json transcript. Non-JSON and blank lines are ignored."""
    loaded_tools_count = None
    init_model = None
    init_tools: list[str] = []
    mcp_servers: list[dict] = []
    non_builtin_plugins: list[str] = []
    hook_events_count = 0
    tool_names: dict[object, str] = {}
    result: dict | None = None

    with Path(path).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                event = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(event, dict):
                continue

            kind = event.get("type")
            if kind == "system":
                subtype = str(event.get("subtype", ""))
                if subtype.startswith("hook_"):
                    hook_events_count += 1
                elif subtype == "init":
                    tools = _as_list(event.get("tools"))
                    loaded_tools_count = len(tools)
                    init_tools = [tool for tool in tools if isinstance(tool, str)]
                    model = event.get("model")
                    init_model = model if isinstance(model, str) else None
                    non_builtin_plugins = _non_builtin_plugins(event.get("plugins"))
                    mcp_servers = [
                        {"name": server.get("name"), "status": server.get("status")}
                        for server in map(_as_dict, _as_list(event.get("mcp_servers")))
                        if isinstance(server.get("name"), str)
                    ]
            elif kind == "assistant":
                for block in _as_list(_as_dict(event.get("message")).get("content")):
                    block = _as_dict(block)
                    if block.get("type") == "tool_use":
                        # Keyed by block id so a re-emitted block counts once.
                        block_id, name = block.get("id"), block.get("name")
                        key = block_id if isinstance(block_id, str) else len(tool_names)
                        tool_names[key] = name if isinstance(name, str) and name else "unknown"
            elif kind == "result":
                result = event

    by_name: dict[str, int] = {}
    for name in tool_names.values():
        by_name[name] = by_name.get(name, 0) + 1

    final = result or {}
    raw_usage = _as_dict(final.get("usage"))
    usage = {key: _as_int(raw_usage.get(key)) or 0 for key in _USAGE_KEYS}
    usage["thinking_tokens"] = (
        _as_int(_as_dict(raw_usage.get("output_tokens_details")).get("thinking_tokens")) or 0
    )
    usage["total_context_tokens"] = (
        usage["input_tokens"]
        + usage["cache_creation_input_tokens"]
        + usage["cache_read_input_tokens"]
    )
    if result is None:
        # A killed run has unknown usage, not zero usage.
        usage = dict.fromkeys(usage)

    result_text = final.get("result") if isinstance(final.get("result"), str) else ""
    result_json = _extract_json(result_text)
    report = _as_dict(result_json)
    status = report.get("status")
    modified = report.get("settings_modified")
    duration_ms = _as_int(final.get("duration_ms"))

    return {
        "loaded_tools_count": loaded_tools_count,
        "init_model": init_model,
        "init_tools": init_tools,
        "non_mcp_tools": [tool for tool in init_tools if not tool.startswith("mcp__")],
        "mcp_servers": mcp_servers,
        "non_builtin_plugins": non_builtin_plugins,
        "hook_events_count": hook_events_count,
        "tool_calls_total": len(tool_names),
        "tool_calls_by_name": by_name,
        "duration_ms": duration_ms,
        "duration_s": None if duration_ms is None else duration_ms / 1000,
        "num_turns": _as_int(final.get("num_turns")),
        "total_cost_usd": _as_number(final.get("total_cost_usd")),
        # A missing result (killed run) and `error_*` subtypes are failures too.
        "is_error": result is None
        or bool(final.get("is_error"))
        or str(final.get("subtype", "")).startswith("error"),
        "usage": usage,
        "result_text": result_text,
        "result_json": result_json,
        "report_found": "items" in report,
        "items_is_nonempty_list": bool(_as_list(report.get("items"))),
        "report_status": status if status in REPORT_STATUSES else None,
        "settings_modified": modified if isinstance(modified, bool) else None,
        "checklist_metrics": _checklist_metrics(result_json, expected_item_ids),
        "errors": [str(e) for e in _as_list(report.get("errors"))],
    }


def sanitize_summary(summary: dict, checklist_path: Path = DEFAULT_CHECKLIST) -> dict:
    """Build a public-repo-safe copy of a `parse_stream_jsonl` summary.

    Allowlist-based: only numbers, booleans, checklist ids and constrained
    harness labels survive. Item results are published as aggregate counts so no
    individual device setting is revealed. Raises if the checklist cannot be read.
    """
    checklist = yaml.safe_load(Path(checklist_path).read_text(encoding="utf-8"))
    known = {item["id"] for item in checklist["items"]}

    def label(value: object, pattern: re.Pattern = _LABEL) -> str | None:
        if not isinstance(value, str):
            return None
        return value if pattern.fullmatch(value) else REDACTED

    init_tools = set(_as_list(summary.get("init_tools")))
    by_name: dict[str, int] = {}
    for name, count in _as_dict(summary.get("tool_calls_by_name")).items():
        if name not in init_tools:
            safe_name = UNLISTED
        else:
            safe_name = label(name, _TOOL_NAME)
        by_name[safe_name] = by_name.get(safe_name, 0) + int(count)

    statuses = [s for i, s in _item_statuses(summary.get("result_json")).items() if i in known]

    metrics = _as_dict(summary.get("checklist_metrics"))
    public_metrics = {
        key: _as_number(metrics.get(key))
        for key in (
            "expected_items",
            "reported_items",
            "verified_items",
            "skipped_items",
            "error_items",
            "verified_rate",
            "completion_rate",
        )
    }
    # A count only: the ids would show which items an incomplete run did report.
    public_metrics["missing_items_count"] = len(_as_list(metrics.get("missing_item_ids")))

    report_status = summary.get("report_status")
    modified = summary.get("settings_modified")
    usage = _as_dict(summary.get("usage"))

    return {
        **{
            key: _as_number(summary.get(key))
            for key in (
                "loaded_tools_count",
                "hook_events_count",
                "tool_calls_total",
                "duration_ms",
                "duration_s",
                "num_turns",
                "total_cost_usd",
            )
        },
        "is_error": bool(summary.get("is_error")),
        "init_model": label(summary.get("init_model")),
        "mcp_servers": [
            {"name": label(server.get("name")), "status": label(server.get("status"))}
            for server in map(_as_dict, _as_list(summary.get("mcp_servers")))
        ],
        "non_mcp_tools": [label(t, _TOOL_NAME) for t in _as_list(summary.get("non_mcp_tools"))],
        "non_builtin_plugins": [label(n) for n in _as_list(summary.get("non_builtin_plugins"))],
        "tool_calls_by_name": by_name,
        "usage": {
            key: _as_number(usage.get(key))
            for key in (*_USAGE_KEYS, "thinking_tokens", "total_context_tokens")
        },
        "report_found": bool(summary.get("report_found")),
        "report_status": report_status if report_status in REPORT_STATUSES else None,
        "settings_modified": modified if isinstance(modified, bool) else None,
        "checklist_metrics": public_metrics,
        "status_counts": {status: statuses.count(status) for status in KNOWN_STATUSES},
        "errors": [REDACTED] * len(_as_list(summary.get("errors"))),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print a sanitized summary of a stream-json file.")
    parser.add_argument("path", type=Path)
    parser.add_argument("--checklist", type=Path, default=DEFAULT_CHECKLIST)
    args = parser.parse_args(argv)

    checklist = yaml.safe_load(args.checklist.read_text(encoding="utf-8"))
    ids = [item["id"] for item in checklist["items"]]
    summary = parse_stream_jsonl(args.path, ids)
    print(json.dumps(sanitize_summary(summary, args.checklist), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
