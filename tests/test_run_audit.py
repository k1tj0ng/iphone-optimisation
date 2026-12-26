import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import run_audit  # noqa: E402

BACKEND = ROOT / "configs" / "mcp-mirroir.json"
CHECKLIST = ROOT / "checklist" / "battery-v1.yaml"


def write_backend(tmp_path: Path, *names: str) -> Path:
    path = tmp_path / "mcp-test.json"
    path.write_text(json.dumps({"mcpServers": {n: {"command": "true"} for n in names}}))
    return path


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (("mirroir",), "mcp__mirroir__*"),
        (("alpha", "beta"), "mcp__alpha__*,mcp__beta__*"),
    ],
)
def test_allowed_tools_from_config(tmp_path, names, expected):
    servers = run_audit.load_server_names(write_backend(tmp_path, *names))
    assert run_audit.build_allowed_tools(servers) == expected


@pytest.mark.parametrize("content", ["{}", '{"mcpServers": {}}', "[]", "not json"])
def test_invalid_backend_rejected(tmp_path, content):
    path = tmp_path / "bad.json"
    path.write_text(content)
    with pytest.raises(ValueError):
        run_audit.load_server_names(path)


def test_duplicate_checklist_ids_rejected(tmp_path):
    item = "{id: a, settings_path: p, what_to_read: w, optimal_value: o, impact_tier: high}"
    path = tmp_path / "c.yaml"
    path.write_text(f"items: [{item}, {item}]")
    with pytest.raises(ValueError, match="duplicate"):
        run_audit.load_checklist(path)


def test_prompt_contains_every_item():
    checklist = run_audit.load_checklist(CHECKLIST)
    prompt = run_audit.render_prompt(checklist)
    assert "{{CHECKLIST_ITEMS}}" not in prompt
    assert "NEVER toggle" in prompt
    assert "```json" in prompt
    for item in checklist["items"]:
        assert f"### {item['id']}\n" in prompt
        assert item["settings_path"] in prompt


@pytest.mark.parametrize("entry", [["harness/run_audit.py"], ["-m", "harness.run_audit"]])
def test_dry_run_cli(tmp_path, entry):
    runs = tmp_path / "runs"
    result = subprocess.run(
        [sys.executable, *entry, "--backend", str(BACKEND), "--runs-dir", str(runs), "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "claude -p --model claude-sonnet-5-6 --setting-sources ''" in result.stdout
    assert """--settings '{"disableAllHooks":true}' --no-session-persistence --tools ''""" in result.stdout
    assert "--permission-mode dontAsk --strict-mcp-config" in result.stdout
    assert "'mcp__mirroir__*'" in result.stdout
    assert "--max-turns 80" in result.stdout
    assert "Rendered prompt length:" in result.stdout
    assert not runs.exists()


def fake_parser(monkeypatch, overrides=None) -> dict:
    seen = {}

    def parse_stream_jsonl(path, expected_item_ids=None):
        seen["raw"] = path.read_text()
        seen["ids"] = expected_item_ids
        return {
            "api_turns": 3,
            "final_text": "private",
            "items": [{"status": "optimal"}],
            "is_error": False,
            "report_found": True,
            "report_status": "pass",
            "settings_modified": False,
            "hook_events_count": 0,
            "items_is_nonempty_list": True,
            "init_tools": ["mcp__mirroir__describe_screen"],
            "non_builtin_plugins": [],
            "mcp_servers": [{"name": "mirroir", "status": "connected"}],
            "init_model": "claude-sonnet-5-6",
            "total_cost_usd": 0.42,
            **(overrides or {}),
        }

    def sanitize_summary(summary, checklist_path):
        seen["checklist"] = checklist_path
        return {k: v for k, v in summary.items() if k != "final_text"}

    module = types.ModuleType("harness.parse_stream")
    module.parse_stream_jsonl = parse_stream_jsonl
    module.sanitize_summary = sanitize_summary
    monkeypatch.setitem(sys.modules, "harness.parse_stream", module)
    return seen


def fake_popen(monkeypatch, returncode=0, timeout=False, line='{"type":"result"}') -> dict:
    seen = {}

    class FakePopen:
        pid = 4242

        def __init__(self, command, **kwargs):
            seen["command"] = command
            seen["kwargs"] = kwargs
            kwargs["stdout"].write(f"{line}\n".encode())

        def wait(self, timeout=None):
            if seen.get("timeout_pending"):
                seen["timeout_pending"] = False
                raise subprocess.TimeoutExpired("claude", timeout)
            return returncode

    seen["timeout_pending"] = timeout
    monkeypatch.setattr(run_audit.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(run_audit.os, "killpg", lambda pid, sig: seen.update(killed=pid))
    return seen


def test_run_writes_outputs(tmp_path, monkeypatch, capsys):
    parsed = fake_parser(monkeypatch)
    popen = fake_popen(monkeypatch)
    out = tmp_path / "benchmarks" / "baseline.json"

    code = run_audit.main(
        ["--backend", str(BACKEND), "--runs-dir", str(tmp_path / "runs"), "--out", str(out), "--max-turns", "7"]
    )

    assert code == 0
    command = popen["command"]
    assert command[:-1] == [
        "claude", "-p", "--model", "claude-sonnet-5-6",
        "--setting-sources", "", "--settings", '{"disableAllHooks":true}',
        "--no-session-persistence", "--tools", "", "--permission-mode", "dontAsk",
        "--strict-mcp-config",
        "--mcp-config", str(BACKEND), "--allowedTools", "mcp__mirroir__*",
        "--disallowedTools", "Bash,Edit,Write,Read,Glob,Grep,WebFetch,WebSearch",
        "--output-format", "stream-json", "--verbose", "--max-turns", "7",
    ]
    assert "### battery_health" in command[-1]
    assert popen["kwargs"]["stderr"] == subprocess.STDOUT
    assert popen["kwargs"]["cwd"] == ROOT
    env = popen["kwargs"]["env"]
    assert env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert env["PATH"] == os.environ["PATH"]

    [run_dir] = (tmp_path / "runs").iterdir()
    assert run_dir.name.endswith("-mcp-mirroir")
    assert (run_dir / "raw.jsonl").read_text() == parsed["raw"] == '{"type":"result"}\n'
    assert len(parsed["ids"]) == 15
    assert parsed["checklist"] == CHECKLIST

    report = json.loads((run_dir / "report.json").read_text())
    summary = json.loads((run_dir / "summary.json").read_text())
    assert report["final_text"] == "private"
    assert "final_text" not in summary
    assert json.loads(out.read_text()) == summary
    metadata = summary["metadata"]
    assert metadata["backend_name"] == "mirroir"
    assert metadata["backend_config"] == "configs/mcp-mirroir.json"
    assert metadata["checklist_path"] == "checklist/battery-v1.yaml"
    assert metadata["checklist_version"] == "1.1.0"
    assert metadata["exit_code"] == 0
    assert metadata["valid"] is True
    assert metadata["failure_reasons"] == []
    assert metadata["max_turns"] == 7
    assert metadata["wall_clock_seconds"] >= 0
    assert metadata["init_model"] == "claude-sonnet-5-6"
    assert metadata["total_cost_usd"] == 0.42
    printed = capsys.readouterr()
    assert "api_turns" in printed.out
    assert "metadata.init_model" in printed.out
    assert "metadata.total_cost_usd" in printed.out
    assert printed.err == ""


@pytest.mark.parametrize(("returncode", "timeout", "expected"), [(1, False, 1), (-9, True, 124)])
def test_failed_run_still_writes_summary(tmp_path, monkeypatch, returncode, timeout, expected):
    fake_parser(monkeypatch)
    popen = fake_popen(monkeypatch, returncode=returncode, timeout=timeout)

    code = run_audit.main(["--backend", str(BACKEND), "--runs-dir", str(tmp_path)])

    assert code == expected
    assert popen.get("killed") == (4242 if timeout else None)
    [run_dir] = tmp_path.iterdir()
    metadata = json.loads((run_dir / "summary.json").read_text())["metadata"]
    assert metadata["exit_code"] == expected
    assert metadata["failure_reasons"] == ["subprocess_nonzero"]


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"is_error": True}, "is_error"),
        ({"report_found": False}, "report_missing"),
        ({"report_status": "fail"}, "invalid_report_status"),
        ({"report_status": None}, "invalid_report_status"),
        ({"items_is_nonempty_list": False}, "empty_or_invalid_items"),
        ({"items_is_nonempty_list": None}, "empty_or_invalid_items"),
        ({"settings_modified": True}, "settings_modified_not_false"),
        ({"settings_modified": None}, "settings_modified_not_false"),
        ({"settings_modified": "true"}, "settings_modified_not_false"),
        ({"settings_modified": "false"}, "settings_modified_not_false"),
        ({"hook_events_count": 2}, "hook_events_detected"),
        ({"init_tools": []}, "no_tools_loaded"),
        ({"init_tools": ["mcp__mirroir__tap", "Agent"]}, "unexpected_mcp_tool"),
        ({"init_tools": ["mcp__other__tap"]}, "unexpected_mcp_tool"),
        ({"init_model": "claude-opus-5-6"}, "model_mismatch"),
        ({"init_model": None}, "model_mismatch"),
        ({"non_builtin_plugins": ["claude-mem"]}, "unexpected_plugins"),
        ({"mcp_servers": [{"name": "mirroir", "status": "failed"}]}, "mcp_server_not_connected"),
        ({"mcp_servers": []}, "mcp_server_not_connected"),
    ],
)
def test_validation_failures_exit_nonzero(tmp_path, monkeypatch, capsys, overrides, reason):
    fake_parser(monkeypatch, overrides)
    fake_popen(monkeypatch)
    out = tmp_path / "public.json"

    code = run_audit.main(["--backend", str(BACKEND), "--runs-dir", str(tmp_path / "runs"), "--out", str(out)])

    assert code == 1
    assert f"invalid Audit Run: {reason}\n" in capsys.readouterr().err
    [run_dir] = (tmp_path / "runs").iterdir()
    assert (run_dir / "report.json").exists()
    for path in (run_dir / "summary.json", out):
        metadata = json.loads(path.read_text())["metadata"]
        assert metadata["valid"] is False
        assert metadata["failure_reasons"] == [reason]


def test_partial_report_is_valid(tmp_path, monkeypatch):
    fake_parser(monkeypatch, {"report_status": "partial"})
    fake_popen(monkeypatch)
    assert run_audit.main(["--backend", str(BACKEND), "--runs-dir", str(tmp_path)]) == 0


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        (ROOT / "runs", True),
        (ROOT / "runs" / "nested", True),
        (ROOT / "tmp" / "x", True),
        (ROOT, False),
        (ROOT / "benchmarks", False),
        (ROOT / "harness" / "runs", False),
        (ROOT / "runs" / ".." / "docs", False),
    ],
)
def test_runs_dir_guard(path, allowed):
    assert run_audit.runs_dir_allowed(path) is allowed


def test_runs_dir_outside_repo_allowed(tmp_path):
    assert run_audit.runs_dir_allowed(tmp_path / "runs")


def test_unsafe_runs_dir_rejected_before_running(monkeypatch, capsys):
    popen = fake_popen(monkeypatch)
    target = ROOT / "not-ignored-runs"

    assert run_audit.main(["--backend", str(BACKEND), "--runs-dir", str(target)]) == 2
    assert "runs/ or tmp/" in capsys.readouterr().err
    assert "command" not in popen
    assert not target.exists()


def test_real_parser_keeps_observations_out_of_public_summary(tmp_path, monkeypatch, capsys):
    final = {
        "status": "pass",
        "settings_modified": False,
        "items": [{"id": "battery_health", "status": "optimal", "observed_summary": "SECRET-93%"}],
        "errors": [],
    }
    event = {"type": "result", "subtype": "success", "num_turns": 4, "result": f"```json\n{json.dumps(final)}\n```"}
    init = {
        "type": "system",
        "subtype": "init",
        "model": "claude-sonnet-5-6",
        "tools": ["mcp__mirroir__describe_screen"],
        "mcp_servers": [{"name": "mirroir", "status": "connected"}],
    }
    fake_popen(monkeypatch, line=f"{json.dumps(init)}\n{json.dumps(event)}")
    out = tmp_path / "public.json"

    assert run_audit.main(["--backend", str(BACKEND), "--runs-dir", str(tmp_path / "runs"), "--out", str(out)]) == 0

    [run_dir] = (tmp_path / "runs").iterdir()
    assert "SECRET" in (run_dir / "report.json").read_text()
    assert "SECRET" not in out.read_text() + capsys.readouterr().out
    assert json.loads(out.read_text())["status_counts"]["optimal"] == 1
