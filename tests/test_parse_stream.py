import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.parse_stream import main, parse_stream_jsonl, sanitize_summary  # noqa: E402

IDS = ["battery_health", "auto_lock", "true_tone", "power_mode"]
SECRET = "SECRET-87%-Instagram-SN123"


def report(items=None, **extra):
    if items is None:
        items = [
            {"id": "battery_health", "status": "optimal", "observed_summary": SECRET},
            {"id": "auto_lock", "status": "suboptimal", "notes": SECRET},
            {"id": "true_tone", "status": "skipped"},
            {"id": "power_mode", "status": "error"},
        ]
    return {"items": items, **extra}


def init(tools=("a", "b", "c")):
    return {"type": "system", "subtype": "init", "tools": list(tools)}


def tool_use(block_id, name):
    block = {"type": "tool_use", "id": block_id, "name": name, "input": {}}
    return {"type": "assistant", "message": {"content": [block]}}


def result(text, **extra):
    return {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "duration_ms": 12500,
        "num_turns": 7,
        "result": text,
        "usage": {
            "input_tokens": 10,
            "output_tokens": 20,
            "cache_creation_input_tokens": 30,
            "cache_read_input_tokens": 40,
            "output_tokens_details": {"thinking_tokens": 5},
        },
        **extra,
    }


def write(tmp_path, *events):
    path = tmp_path / "raw.jsonl"
    path.write_text(
        "\n".join(e if isinstance(e, str) else json.dumps(e) for e in events),
        encoding="utf-8",
    )
    return path


def parse(tmp_path, text, ids=IDS):
    return parse_stream_jsonl(write(tmp_path, result(text)), ids)


def test_valid_stream(tmp_path):
    path = write(
        tmp_path,
        init(),
        tool_use("t1", "mcp__mirroir__tap"),
        tool_use("t2", "mcp__mirroir__tap"),
        tool_use("t2", "mcp__mirroir__tap"),
        tool_use("t3", "mcp__mirroir__describe_screen"),
        result(json.dumps(report(errors=["boom"]))),
    )
    summary = parse_stream_jsonl(path, IDS)

    assert summary["loaded_tools_count"] == 3
    assert summary["tool_calls_total"] == 3
    assert summary["tool_calls_by_name"] == {
        "mcp__mirroir__tap": 2,
        "mcp__mirroir__describe_screen": 1,
    }
    assert (summary["duration_ms"], summary["duration_s"]) == (12500, 12.5)
    assert summary["num_turns"] == 7
    assert summary["is_error"] is False
    assert summary["usage"] == {
        "input_tokens": 10,
        "output_tokens": 20,
        "thinking_tokens": 5,
        "cache_creation_input_tokens": 30,
        "cache_read_input_tokens": 40,
        "total_context_tokens": 80,
    }
    assert summary["checklist_metrics"] == {
        "expected_items": 4,
        "reported_items": 4,
        "verified_items": 2,
        "skipped_items": 1,
        "error_items": 1,
        "missing_item_ids": [],
        "verified_rate": 0.5,
        "completion_rate": 0.75,
    }
    assert summary["errors"] == ["boom"]


@pytest.mark.parametrize(
    "template",
    [
        "{}",
        "Here is the report:\n```json\n{}\n```\nDone.",
        "```\n{}\n```",
        "Report {{not json}} follows: {} thanks",
        'Example {{"a": 1}} first.\n```json\n{}\n```',
    ],
)
def test_json_extraction(tmp_path, template):
    summary = parse(tmp_path, template.format(json.dumps(report())))
    assert summary["result_json"] == report()


@pytest.mark.parametrize("text", ["", "no json here", "{broken", "[1, 2]"])
def test_no_json(tmp_path, text):
    summary = parse(tmp_path, text)
    assert summary["result_json"] is None
    assert summary["result_text"] == text
    assert summary["checklist_metrics"]["completion_rate"] == 0.0
    assert summary["checklist_metrics"]["missing_item_ids"] == IDS


def test_malformed_lines_and_shapes_ignored(tmp_path):
    path = write(
        tmp_path,
        "",
        "not json",
        '{"type": "assistant"',
        "[1, 2]",
        "42",
        {"type": "assistant", "message": "text"},
        {"type": "assistant", "message": {"content": "text"}},
        init(),
        result("{}"),
    )
    summary = parse_stream_jsonl(path)
    assert summary["loaded_tools_count"] == 3
    assert summary["tool_calls_total"] == 0
    assert summary["is_error"] is False


def test_missing_and_unexpected_items(tmp_path):
    items = [
        {"id": "battery_health", "status": "optimal"},
        {"id": "battery_health", "status": "optimal"},
        {"id": "invented", "status": "optimal"},
    ]
    metrics = parse(tmp_path, json.dumps(report(items)))["checklist_metrics"]
    assert metrics["reported_items"] == 2
    assert metrics["verified_items"] == 1
    assert metrics["missing_item_ids"] == ["auto_lock", "true_tone", "power_mode"]
    assert metrics["completion_rate"] == 0.25


def test_no_expected_ids(tmp_path):
    metrics = parse(tmp_path, json.dumps(report()), None)["checklist_metrics"]
    assert metrics["expected_items"] == 0
    assert metrics["completion_rate"] == 0.0


@pytest.mark.parametrize(
    "extra",
    [{"is_error": True}, {"subtype": "error_max_turns", "result": None}],
)
def test_error_result(tmp_path, extra):
    path = write(tmp_path, init(), result("", **extra))
    assert parse_stream_jsonl(path, IDS)["is_error"] is True


def test_truncated_run(tmp_path):
    summary = parse_stream_jsonl(write(tmp_path, init(), tool_use("t1", "tap")), IDS)
    assert summary["is_error"] is True
    assert summary["duration_ms"] is None
    assert summary["duration_s"] is None
    assert summary["num_turns"] is None
    assert summary["loaded_tools_count"] == 3
    assert summary["tool_calls_total"] == 1
    assert set(summary["usage"].values()) == {None}
    assert summary["total_cost_usd"] is None
    assert summary["report_found"] is False
    public = sanitize_summary(summary)
    assert set(public["usage"].values()) == {None}
    assert public["num_turns"] is None


def public_metrics(summary):
    metrics = dict(summary["checklist_metrics"])
    metrics["missing_items_count"] = len(metrics.pop("missing_item_ids"))
    return metrics


def test_sanitize_redacts_everything_free_text(tmp_path):
    items = [
        {
            "id": "battery_health",
            "status": "optimal",
            "observed_summary": SECRET,
            "notes": SECRET,
            "optimal_value": SECRET,
            "extra": {SECRET: SECRET},
        },
        {"id": SECRET, "status": SECRET},
        {"id": "serial_abc123", "status": "optimal"},
    ]
    body = report(
        items, errors=[SECRET], status=SECRET, settings_modified=SECRET, **{SECRET: SECRET}
    )
    path = write(
        tmp_path,
        {
            "type": "system",
            "subtype": "init",
            "model": SECRET,
            "tools": [SECRET],
            "mcp_servers": [{"name": SECRET, "status": SECRET, "extra": SECRET}],
        },
        tool_use("t1", f"bad name {SECRET}"),
        result(SECRET + json.dumps(body), total_cost_usd=SECRET),
    )
    summary = parse_stream_jsonl(path, IDS)
    original = copy.deepcopy(summary)

    public = sanitize_summary(summary)
    dumped = json.dumps(public)

    assert summary == original
    assert SECRET not in dumped
    assert "serial_abc123" not in dumped
    for key in ("result_text", "result_json", "init_tools", "public_items"):
        assert key not in public
    assert public["errors"] == ["[redacted]"]
    assert public["init_model"] == "[redacted]"
    assert public["mcp_servers"] == [{"name": "[redacted]", "status": "[redacted]"}]
    assert public["non_mcp_tools"] == ["[redacted]"]
    assert public["tool_calls_by_name"] == {"_unlisted": 1}
    assert public["report_status"] is None
    assert public["settings_modified"] is None
    assert public["total_cost_usd"] is None
    assert public["usage"] == summary["usage"]
    assert public["checklist_metrics"] == public_metrics(summary)


def test_sanitize_publishes_only_aggregate_statuses(tmp_path):
    items = [
        {"id": "battery_health", "status": "suboptimal"},
        {"id": "auto_lock", "status": "optimal"},
        {"id": "auto_lock", "status": "optimal"},
        {"id": "true_tone", "status": "skipped"},
        {"id": "power_mode", "status": "error"},
        {"id": "invented", "status": "optimal"},
    ]
    public = sanitize_summary(parse(tmp_path, json.dumps(report(items))))
    assert public["status_counts"] == {"optimal": 1, "suboptimal": 1, "skipped": 1, "error": 1}
    assert "public_items" not in public
    for item_id in IDS:
        assert item_id not in json.dumps(public)


def test_sanitize_returns_independent_copy(tmp_path):
    summary = parse(tmp_path, json.dumps(report([])))
    public = sanitize_summary(summary)
    public["usage"]["input_tokens"] = 999
    public["checklist_metrics"]["missing_items_count"] = 0
    assert summary["usage"]["input_tokens"] == 10
    assert summary["checklist_metrics"]["missing_item_ids"] == IDS


def test_sanitize_fails_closed_without_checklist(tmp_path):
    with pytest.raises(OSError):
        sanitize_summary(parse(tmp_path, "{}"), tmp_path / "missing.yaml")


def test_cli_prints_only_sanitized_output(tmp_path, capsys):
    assert main([str(write(tmp_path, result(json.dumps(report()))))]) == 0
    out = capsys.readouterr().out
    assert SECRET not in out
    assert json.loads(out)["checklist_metrics"]["expected_items"] == 15


def recorded_stream(total_cost_usd=0.4213):
    """Scrubbed copy of the event shapes in a real `stream-json --verbose` run."""
    hook = {"type": "system", "hook_name": "SessionStart:startup", "session_id": "s0"}
    message = {"id": "msg_1", "role": "assistant", "model": "claude-sonnet-5-6"}

    def assistant(block):
        return {
            "type": "assistant",
            "message": {**message, "content": [block]},
            "parent_tool_use_id": None,
            "session_id": "s0",
        }

    def call(block_id, name):
        return assistant({"type": "tool_use", "id": block_id, "name": name, "input": {}})

    return [
        {**hook, "subtype": "hook_started"},
        {**hook, "subtype": "hook_response", "output": "", "exit_code": 0},
        {
            "type": "system",
            "subtype": "init",
            "cwd": "/redacted",
            "session_id": "s0",
            "model": "claude-sonnet-5-6",
            "tools": ["ToolSearch", "mcp__mirroir__tap", "mcp__mirroir__describe_screen"],
            "mcp_servers": [{"name": "mirroir", "status": "connected"}],
            "permissionMode": "default",
        },
        assistant({"type": "thinking", "thinking": "", "signature": "x"}),
        call("toolu_1", "ToolSearch"),
        {"type": "user", "message": {"role": "user", "content": []}},
        call("toolu_2", "mcp__mirroir__describe_screen"),
        call("toolu_3", "mcp__mirroir__tap"),
        call("toolu_4", "Bash"),
        assistant({"type": "text", "text": "Done."}),
        result(
            "```json\n"
            + json.dumps(report(status="partial", settings_modified=False, errors=[]))
            + "\n```",
            total_cost_usd=total_cost_usd,
            stop_reason="end_turn",
        ),
    ]


def test_recorded_format_fixture(tmp_path):
    summary = parse_stream_jsonl(write(tmp_path, *recorded_stream()), IDS)

    assert summary["init_model"] == "claude-sonnet-5-6"
    assert summary["init_tools"] == [
        "ToolSearch",
        "mcp__mirroir__tap",
        "mcp__mirroir__describe_screen",
    ]
    assert summary["non_mcp_tools"] == ["ToolSearch"]
    assert summary["mcp_servers"] == [{"name": "mirroir", "status": "connected"}]
    assert summary["hook_events_count"] == 2
    assert summary["loaded_tools_count"] == 3
    assert summary["tool_calls_total"] == 4
    assert summary["total_cost_usd"] == 0.4213
    assert summary["report_found"] is True
    assert summary["report_status"] == "partial"
    assert summary["settings_modified"] is False

    public = sanitize_summary(summary)
    for key in (
        "total_cost_usd",
        "init_model",
        "mcp_servers",
        "hook_events_count",
        "non_mcp_tools",
        "report_found",
        "report_status",
        "settings_modified",
    ):
        assert public[key] == summary[key]
    assert public["tool_calls_by_name"] == {
        "ToolSearch": 1,
        "mcp__mirroir__describe_screen": 1,
        "mcp__mirroir__tap": 1,
        "_unlisted": 1,
    }


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), "1.0", True, None])
def test_invalid_cost_rejected(tmp_path, value):
    summary = parse_stream_jsonl(write(tmp_path, *recorded_stream(value)), IDS)
    assert summary["total_cost_usd"] is None
    assert sanitize_summary(summary)["total_cost_usd"] is None


def test_non_finite_numbers_and_non_string_tool_fields(tmp_path):
    path = write(
        tmp_path,
        {"type": "system", "subtype": "init", "tools": [1, None, "tap"], "mcp_servers": [3, {}]},
        tool_use(["unhashable"], {"not": "a string"}),
        tool_use(None, 7),
        result(
            "{}",
            duration_ms=float("inf"),
            num_turns=float("nan"),
            usage={"input_tokens": float("nan"), "output_tokens": float("inf")},
        ),
    )
    summary = parse_stream_jsonl(path, IDS)
    assert summary["tool_calls_by_name"] == {"unknown": 2}
    assert summary["init_tools"] == ["tap"]
    assert summary["mcp_servers"] == []
    assert summary["duration_ms"] is None
    assert summary["num_turns"] is None
    assert summary["usage"]["input_tokens"] == 0
    assert summary["usage"]["output_tokens"] == 0
    json.dumps(sanitize_summary(summary), allow_nan=False)


@pytest.mark.parametrize(
    "template",
    [
        "Draft:\n```json\n{draft}\n```\nFinal:\n```json\n{final}\n```",
        "Draft:\n```json\n{draft}\n```\nFinal: {final}",
        "{draft}\n```json\n{final}\n```\nExample: {{\"a\": 1}}",
    ],
)
def test_last_report_wins(tmp_path, template):
    draft, final = report([], status="fail"), report(status="pass")
    text = template.format(draft=json.dumps(draft), final=json.dumps(final))
    summary = parse(tmp_path, text)
    assert summary["result_json"] == final
    assert summary["report_status"] == "pass"


@pytest.mark.parametrize(
    ("body", "found", "status", "modified"),
    [
        ({"items": [], "status": "pass", "settings_modified": True}, True, "pass", True),
        ({"items": [], "status": "fail"}, True, "fail", None),
        ({"items": [], "status": ["pass"], "settings_modified": "false"}, True, None, None),
        ({"status": "partial", "settings_modified": 0}, False, "partial", None),
    ],
)
def test_report_fields(tmp_path, body, found, status, modified):
    summary = parse(tmp_path, json.dumps(body))
    assert summary["report_found"] is found
    assert summary["report_status"] == status
    assert summary["settings_modified"] is modified


def test_non_builtin_plugins(tmp_path):
    plugins = [
        {"name": "mem", "path": "/Users/someone/mem", "source": "mem@market"},
        {"name": "shipped", "path": "builtin", "source": "shipped@builtin"},
        {"name": "by-path", "path": "builtin"},
        {"name": "by-source", "path": "/x", "source": "by-source@builtin"},
        "plain@market",
        "plain@builtin",
    ]
    event = {**init(), "plugins": plugins}
    summary = parse_stream_jsonl(write(tmp_path, event, result("{}")), IDS)
    assert summary["non_builtin_plugins"] == ["mem", "plain@market"]

    public = sanitize_summary(summary)
    assert public["non_builtin_plugins"] == ["mem", "[redacted]"]
    assert "/Users/someone" not in json.dumps(public)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"items": [{"id": "auto_lock"}]}, True),
        ({"items": []}, False),
        ({"items": {"auto_lock": "optimal"}}, False),
        ({"items": "auto_lock"}, False),
        ({}, False),
    ],
)
def test_items_is_nonempty_list(tmp_path, body, expected):
    summary = parse(tmp_path, json.dumps(body))
    assert summary["items_is_nonempty_list"] is expected


def test_incomplete_run_publishes_no_item_ids(tmp_path):
    items = [{"id": "battery_health", "status": "suboptimal"}]
    public = sanitize_summary(parse(tmp_path, json.dumps(report(items))))
    assert public["checklist_metrics"]["missing_items_count"] == 3
    assert "missing_item_ids" not in public["checklist_metrics"]
    for item_id in IDS:
        assert item_id not in json.dumps(public)


@pytest.mark.parametrize("events", [[], [init(())]])
def test_tool_calls_unlisted_without_init_tools(tmp_path, events):
    path = write(tmp_path, *events, tool_use("t1", "tap"), tool_use("t2", "Bash"), result("{}"))
    summary = parse_stream_jsonl(path, IDS)
    assert summary["init_tools"] == []
    assert sanitize_summary(summary)["tool_calls_by_name"] == {"_unlisted": 2}


def timed_call(message_id, block_id, name, at, key="timestamp"):
    event = tool_use(block_id, name)
    if message_id is not None:
        event["message"]["id"] = message_id
    if at is not None:
        event[key] = at
    return event


def tool_result(block_id, at, key="timestamp"):
    block = {"type": "tool_result", "tool_use_id": block_id, "content": SECRET}
    event = {"type": "user", "message": {"role": "user", "content": [block]}}
    if at is not None:
        event[key] = at
    return event


def stamp(seconds):
    return f"2026-12-26T03:00:{seconds:06.3f}Z"


def test_batched_tools_in_one_request(tmp_path):
    path = write(
        tmp_path,
        init(("tap", "look")),
        timed_call("msg_1", "t1", "tap", stamp(1)),
        timed_call("msg_1", "t2", "tap", stamp(1.5)),
        timed_call("msg_1", "t3", "look", stamp(2)),
        tool_result("t1", stamp(2.25)),
        tool_result("t2", stamp(3)),
        tool_result("t3", stamp(4.004)),
        {"type": "assistant", "message": {"id": "msg_2", "content": []}},
        result("{}", num_turns=4),
    )
    summary = parse_stream_jsonl(path, IDS)
    assert summary["api_requests"] == 2
    assert summary["num_turns"] == 4
    assert summary["tool_calls_total"] == 3
    assert summary["tool_duration_s_by_name"] == {"tap": 2.0, "look": 1.0}

    public = sanitize_summary(summary)
    assert public["api_requests"] == 2
    assert public["tool_duration_s_by_name"] == {"tap": 2.0, "look": 1.0}
    assert SECRET not in json.dumps(public)


def test_events_without_message_id_count_individually(tmp_path):
    path = write(
        tmp_path,
        timed_call(None, "t1", "tap", None),
        timed_call("", "t2", "tap", None),
        timed_call("msg_1", "t3", "tap", None),
        timed_call("msg_1", "t4", "tap", None),
    )
    assert parse_stream_jsonl(path)["api_requests"] == 3


def test_written_at_fallback_and_unmatched_or_non_positive_calls(tmp_path):
    path = write(
        tmp_path,
        timed_call("m", "written", "a", stamp(1), "written_at"),
        tool_result("written", stamp(2.5), "written_at"),
        timed_call("m", "naive", "f", "2026-12-26T03:00:03"),
        tool_result("naive", stamp(5)),
        timed_call("m", "no_start", "b", None),
        tool_result("no_start", stamp(9)),
        timed_call("m", "no_end", "c", stamp(1)),
        tool_result("no_end", None),
        timed_call("m", "bad", "d", "yesterday"),
        tool_result("bad", 12345),
        timed_call("m", "backwards", "e", stamp(5)),
        tool_result("backwards", stamp(4)),
        tool_result("orphan", stamp(8)),
    )
    summary = parse_stream_jsonl(path)
    assert summary["tool_duration_s_by_name"] == {"a": 1.5, "f": 2.0}


def test_tool_durations_bucketed_like_counts(tmp_path):
    path = write(
        tmp_path,
        init(("tap",)),
        timed_call("m", "t1", "tap", stamp(0)),
        timed_call("m", "t2", SECRET, stamp(0)),
        timed_call("m", "t3", "Bash", stamp(0)),
        tool_result("t1", stamp(1)),
        tool_result("t2", stamp(1.1)),
        tool_result("t3", stamp(2.2)),
    )
    public = sanitize_summary(parse_stream_jsonl(path))
    assert public["tool_duration_s_by_name"] == {"tap": 1.0, "_unlisted": 1.2}
    assert public["tool_calls_by_name"] == {"tap": 1, "_unlisted": 2}


@pytest.mark.parametrize(
    ("api_ms", "api_s", "non_api_s"),
    [
        (4321, 4.321, 8.179),
        (12500, 12.5, 0.0),
        (13000, 13.0, None),
        (None, None, None),
        (float("nan"), None, None),
    ],
)
def test_api_durations(tmp_path, api_ms, api_s, non_api_s):
    extra = {} if api_ms is None else {"duration_api_ms": api_ms}
    summary = parse_stream_jsonl(write(tmp_path, result("{}", **extra)), IDS)
    assert summary["duration_api_s"] == api_s
    assert summary["non_api_duration_s"] == non_api_s
    public = sanitize_summary(summary)
    for key in ("duration_api_ms", "duration_api_s", "non_api_duration_s", "api_requests"):
        assert public[key] == summary[key]


def test_non_api_duration_needs_wall_clock(tmp_path):
    path = write(tmp_path, result("{}", duration_ms=None, duration_api_ms=100))
    assert parse_stream_jsonl(path)["non_api_duration_s"] is None


def test_batched_sequential_calls_are_not_double_counted(tmp_path):
    path = write(
        tmp_path,
        timed_call("msg_1", "t1", "tap", stamp(0)),
        timed_call("msg_1", "t2", "swipe", stamp(0.1)),
        timed_call("msg_1", "t3", "look", stamp(0.2)),
        tool_result("t1", stamp(3)),
        tool_result("t2", stamp(5)),
        tool_result("t3", stamp(9)),
        # A later request starts from its own tool_use, not the previous result.
        timed_call("msg_2", "t4", "tap", stamp(20)),
        tool_result("t4", stamp(21)),
    )
    durations = parse_stream_jsonl(path)["tool_duration_s_by_name"]
    assert durations == {"tap": 4.0, "swipe": 2.0, "look": 4.0}
    assert sum(durations.values()) == 10.0
