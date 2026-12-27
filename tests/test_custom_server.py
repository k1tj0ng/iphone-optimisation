"""Unit tests for the custom Control Backend. A fake helper stands in for the iPhone."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from custom_mcp import server  # noqa: E402
from custom_mcp.server import (  # noqa: E402
    DeviceUnavailable,
    MirrorController,
    Navigator,
    Refused,
    check_tap_allowed,
    format_screen,
)


def row(text, y, x=0.1, w=0.3, toggle=None):
    return {"text": text, "box": {"x": x, "y": y - 0.01, "w": w, "h": 0.02}, "toggle": toggle}


class FakePhone:
    """Screens are row lists; taps and swipes move between them by name."""

    def __init__(self, screens, start, taps=None, swipes=None, keys=None):
        self.screens, self.current = screens, start
        self.taps, self.swipes, self.keys = taps or {}, swipes or {}, keys or {}
        self.calls, self.now, self.unavailable = [], 0.0, None

    def controller(self):
        return MirrorController("mirror_helper", self.run, self.sleep, lambda: self.now)

    def sleep(self, seconds):
        self.now += seconds

    def run(self, command, **_):
        _, name, *args = command
        self.calls.append((name, *args))
        data = {"ok": True}
        if name == "capture":
            data.update(
                rows=self.screens[self.current], image_hash=self.current,
                unavailable_reason=self.unavailable, jpeg_base64=None,
            )
        elif name == "tap":
            x, y = float(args[0]), float(args[1])
            for (screen, text), target in self.taps.items():
                if screen == self.current and any(
                    r["text"] == text and abs(r["box"]["y"] + 0.01 - y) < 0.005
                    for r in self.screens[screen]
                ):
                    self.current = target
                    break
        elif name == "swipe":
            direction = "down" if float(args[1]) > float(args[3]) else "up"
            self.current = self.swipes.get((self.current, direction), self.current)
        elif name == "key":
            self.current = self.keys.get(args[0], self.current)
        return SimpleNamespace(stdout=json.dumps(data), returncode=0)

    def count(self, name):
        return sum(call[0] == name for call in self.calls)


ROOT = [row("Settings", 0.14), row("General", 0.4), row("Accessibility", 0.5), row("Battery", 0.6)]


HEADER = row("< Settings", 0.075, w=0.1)


def test_format_screen_groups_rows_and_marks_toggles():
    capture = {"rows": [
        row("1 Minute", 0.31, x=0.7),
        row("Auto-Lock", 0.30),
        row("True Tone", 0.40, toggle="ON"),
        row("Raise to Wake", 0.50, toggle="OFF"),
    ]}
    assert format_screen(capture) == (
        "Auto-Lock | 1 Minute\nTrue Tone [TOGGLE: ON]\nRaise to Wake [TOGGLE: OFF]"
    )


@pytest.mark.parametrize("text", [
    "Reset", "Erase All Content and Settings", "Delete App", "Sign Out",
    "Never", "5G Auto", "Every 15 Minutes", "30 Seconds", "Off ✓", "Wi-Fi",
])
def test_guard_refuses_state_changes(text):
    target = row(text, 0.5)
    with pytest.raises(Refused):
        check_tap_allowed({"rows": [target]}, target)


@pytest.mark.parametrize("toggle", ["ON", "OFF"])
def test_guard_refuses_toggle_rows_and_their_line(toggle):
    label = row("Low Power Mode", 0.5)
    switch = row("switch", 0.505, x=0.8, w=0.1, toggle=toggle)
    for capture, target in (({"rows": [label, switch]}, label), ({"rows": [switch]}, switch)):
        with pytest.raises(Refused, match="is a toggle switch; mutations are disabled"):
            check_tap_allowed(capture, target)


@pytest.mark.parametrize("text", [
    "Display & Brightness", "Battery", "Auto-Lock", "Always On Display",
    "VPN & Device Management", "VPN", "DNS", "Data Mode", "Mobile Data Network",
])
def test_guard_allows_navigation(text):
    target = row(text, 0.5)
    check_tap_allowed({"rows": [HEADER, target]}, target)


def test_guard_allows_app_rows_only_on_apps_page():
    app_row = row("Example App", 0.4)
    apps_page = [row("< Settings", 0.075), row("Apps", 0.075, x=0.4), app_row]
    check_tap_allowed({"rows": apps_page}, app_row)
    with pytest.raises(Refused):
        check_tap_allowed({"rows": [HEADER, app_row]}, app_row)
    toggle_row = row("Example App", 0.4, toggle="ON")
    with pytest.raises(Refused):
        check_tap_allowed({"rows": [row("< Settings", 0.075), row("Apps", 0.075, x=0.4), toggle_row]}, toggle_row)


def test_wifi_is_navigation_on_settings_root():
    target = row("Wi-Fi", 0.3)
    check_tap_allowed({"rows": [*ROOT, target]}, target)


def test_toggle_tap_only_when_mutations_allowed():
    screens = {"a": [row("True Tone", 0.4, toggle="ON")], "b": [row("True Tone", 0.4, toggle="OFF")]}
    phone = FakePhone(screens, "a", taps={("a", "True Tone"): "b"})
    with pytest.raises(Refused):
        Navigator(phone.controller(), read_only=True).tap_text("True Tone")
    assert phone.count("tap") == 0
    assert "[TOGGLE: OFF]" in Navigator(phone.controller(), read_only=False).tap_text("True Tone")


SETTINGS_SCREENS = {
    "root": ROOT,
    "root2": [row("Settings", 0.075, x=0.4), row("General", 0.2), row("Camera", 0.3), row("Display & Brightness", 0.6)],
    "display": [row("< Settings", 0.075), row("Auto-Lock", 0.4), row("30 Seconds", 0.4, x=0.7)],
    "lock": [row("< Back", 0.075), row("Auto-Lock", 0.075, x=0.4), row("30 Seconds ✓", 0.3)],
}


def settings_phone():
    return FakePhone(
        SETTINGS_SCREENS, "root",
        taps={("root2", "Display & Brightness"): "display", ("display", "Auto-Lock"): "lock"},
        swipes={("root", "down"): "root2", ("root2", "up"): "root"},
    )


def test_navigate_path_scrolls_and_walks_two_steps():
    phone = settings_phone()
    result = Navigator(phone.controller()).navigate_path(["Display & Brightness", "Auto-Lock"])
    assert "30 Seconds ✓" in result and "FAILED_AT" not in result
    assert phone.count("swipe") == 1 and phone.count("tap") == 2


def test_navigate_path_reports_partial_failure():
    phone = settings_phone()
    result = Navigator(phone.controller()).navigate_path(["Display & Brightness", "Nonexistent"])
    assert result.startswith("REACHED: Display & Brightness | FAILED_AT: Nonexistent")
    assert "Auto-Lock" in result


@pytest.mark.parametrize("read_only", [True, False])
def test_navigate_path_never_retries_a_tap(read_only):
    phone = FakePhone({"a": [HEADER, row("General", 0.4)]}, "a")
    result = Navigator(phone.controller(), read_only).navigate_path(["General"])
    assert "FAILED_AT: General" in result and "screen did not change" in result
    assert phone.count("tap") == 1


def test_navigate_path_reports_refusal():
    phone = FakePhone({"a": [row("Never", 0.4)]}, "a")
    result = Navigator(phone.controller()).navigate_path(["Never"])
    assert "REFUSED (read-only)" in result
    assert phone.count("tap") == 0


def test_open_settings_from_home_taps_icon_above_label():
    screens = {"other": [row("Weather", 0.3)], "home": [row("Settings", 0.5)], "root": ROOT}
    phone = FakePhone(screens, "other", keys={"home": "home"})
    original = phone.run

    def run(command, **kwargs):
        result = original(command, **kwargs)
        if command[1] == "tap":
            phone.current = "root"
        return result

    phone.run = run
    assert Navigator(phone.controller()).settings_root()["image_hash"] == "root"
    tap = next(call for call in phone.calls if call[0] == "tap")
    assert float(tap[2]) == pytest.approx(0.5 - 0.045)


def test_open_settings_backs_out_of_subpage():
    phone = FakePhone(SETTINGS_SCREENS, "lock", taps={
        ("lock", "< Back"): "display", ("display", "< Settings"): "root",
    })
    assert Navigator(phone.controller()).settings_root()["image_hash"] == "root"
    assert phone.count("key") == 0


LIST_SCREENS = {
    "p1": [row("Alpha", 0.3), row("Beta", 0.4, toggle="ON")],
    "p2": [row("Beta", 0.3, toggle="ON"), row("Gamma", 0.4)],
    "p3": [row("Gamma", 0.3), row("Delta", 0.4)],
}
LIST_SWIPES = {("p1", "down"): "p2", ("p2", "down"): "p3"}


def test_scroll_and_collect_dedupes_and_stops_at_bottom():
    phone = FakePhone(LIST_SCREENS, "p1", swipes=LIST_SWIPES)
    result = Navigator(phone.controller()).scroll_and_collect(max_swipes=10)
    assert result == (
        "Alpha\nBeta [TOGGLE: ON]\nGamma\nDelta\ntotal_unique_lines: 4\nswipes_performed: 3"
    )


def test_colliding_image_hash_still_counts_as_a_change():
    phone = FakePhone(LIST_SCREENS, "p1", swipes=LIST_SWIPES)
    original = phone.run

    def run(command, **kwargs):
        data = json.loads(original(command, **kwargs).stdout)
        if command[1] == "capture":
            data["image_hash"] = "same"
        return SimpleNamespace(stdout=json.dumps(data), returncode=0)

    phone.run = run
    result = Navigator(phone.controller()).scroll_and_collect(max_swipes=10)
    assert "Delta" in result and result.endswith("swipes_performed: 3")


def test_scroll_and_collect_stops_at_text():
    phone = FakePhone(LIST_SCREENS, "p1", swipes=LIST_SWIPES)
    result = Navigator(phone.controller()).scroll_and_collect(stop_at_text="gamma")
    assert "Delta" not in result and result.endswith("swipes_performed: 1")


@pytest.mark.parametrize("hashes, prev, captures", [
    (["new"], "old", 1),
    (["new"], None, 1),
    (["old", "new"], "old", 2),
    (["old", "old"], "old", 2),
])
def test_wait_for_settle_capture_count(hashes, prev, captures):
    phone = FakePhone({"a": []}, "a")
    remaining, commands = iter(hashes), []

    def run(command, **_):
        commands.append(command[1:])
        data = {"ok": True, "rows": [], "image_hash": next(remaining), "unavailable_reason": None}
        return SimpleNamespace(stdout=json.dumps(data), returncode=0)

    phone.run = run
    assert phone.controller().wait_for_settle(prev)["image_hash"] == hashes[-1]
    assert commands == [["capture"]] * captures


def test_unavailable_surfaces_immediately():
    phone = FakePhone({"a": []}, "a")
    phone.unavailable = "iPhone in Use"
    with pytest.raises(DeviceUnavailable, match="iPhone in Use"):
        Navigator(phone.controller()).navigate_path(["General"])
    with pytest.raises(DeviceUnavailable):
        phone.controller().wait_for_settle()
    assert phone.count("capture") == 2 and phone.count("tap") == 0


@pytest.mark.parametrize("runner", [
    lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError()),
    lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 1)),
    lambda *a, **k: SimpleNamespace(stdout="not json", returncode=1),
    lambda *a, **k: SimpleNamespace(stdout='{"ok": false}', returncode=1),
])
def test_helper_failures_become_errors(runner):
    with pytest.raises(server.MirrorError, match="ERROR:"):
        MirrorController(runner=runner).status()


def test_mcp_surface_has_no_raw_tap_and_reports_read_only():
    phone = FakePhone({"a": [row("General", 0.4)]}, "a")
    mcp = server.build_server(phone.controller())

    async def exercise():
        tools = {tool.name for tool in await mcp.list_tools()}
        status = await mcp.call_tool("status", {})
        screen = await mcp.call_tool("read_screen", {})
        return tools, status.content[0].text, screen.content[0].text

    tools, status, screen = asyncio.run(exercise())
    assert tools == {
        "status", "read_screen", "open_settings", "navigate_path",
        "tap_text", "press_back", "press_home", "scroll_and_collect",
    }
    assert json.loads(status)["read_only"] is True
    assert screen == "General"


@pytest.mark.parametrize("argv, env, read_only", [
    ([], None, True),
    ([], "1", False),
    (["--read-only"], "1", True),
    (["--allow-mutations"], None, False),
])
def test_mutation_opt_in(monkeypatch, argv, env, read_only):
    seen = {}
    monkeypatch.delenv("ALLOW_MUTATIONS", raising=False)
    monkeypatch.delenv("APPROVED_ITEMS", raising=False)
    if env:
        monkeypatch.setenv("ALLOW_MUTATIONS", env)
    monkeypatch.setattr(
        server, "build_server",
        lambda controller, read_only, approved: seen.update(read_only=read_only) or SimpleNamespace(run=lambda _: None),
    )
    server.main(argv)
    assert seen["read_only"] is read_only


def test_config_and_cli_help():
    config = json.loads((REPO_ROOT / "configs" / "mcp-custom.json").read_text())
    assert config["mcpServers"]["custom"]["args"][-1] == "--read-only"
    result = subprocess.run(
        [sys.executable, "-m", "custom_mcp.server", "--help"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0 and "--allow-mutations" in result.stdout


@pytest.mark.parametrize("text", [
    "Disable", "Enable", "Confirm", "OK", "Continue", "Stop Using Apple Account",
    "Stop Sharing", "Unpair", "Clear Website Data", "Install", "Send", "Call",
    "Every Hour", "Allow While Using App", "Ask Next Time", "Deliver Quietly",
    "Wi-Fi & Cellular", "85%", "1 minute.", "Resume",
])
def test_read_only_refuses_everything_off_the_allowlist(text):
    phone = FakePhone({"a": [row(text, 0.5)]}, "a")
    with pytest.raises(Refused):
        Navigator(phone.controller()).tap_text(text)
    assert phone.count("tap") == 0


def test_read_only_refuses_unknown_toggle():
    target = row("General", 0.5, toggle="UNKNOWN")
    with pytest.raises(Refused, match="toggle"):
        check_tap_allowed({"rows": [target]}, target)


@pytest.mark.parametrize("rows", [
    [row("General", 0.4), row("Cancel", 0.6)],
    [row("General", 0.4), row("Don’t Allow", 0.6)],
    [row("Auto-Lock", 0.075, x=0.35), row("General", 0.4)],
    [row("Background App Refresh", 0.075, x=0.3, w=0.4), row("General", 0.4)],
])
def test_read_only_refuses_alerts_and_picker_pages(rows):
    with pytest.raises(Refused):
        check_tap_allowed({"rows": rows}, rows[1] if rows[0]["text"] != "General" else rows[0])


def test_open_settings_sends_nothing_risky_when_home_is_ignored():
    inbox = [row("Edit", 0.075, x=0.75, w=0.1), row("Inbox", 0.15), row("Settings", 0.5)]
    phone = FakePhone({"mail": inbox}, "mail")
    with pytest.raises(Refused, match="not confirmed as the Home screen"):
        Navigator(phone.controller()).settings_root()
    assert phone.count("swipe") == 0 and phone.count("tap") == 0


@pytest.mark.parametrize("above, message", [
    ("Erase All Content", "not confirmed"),
    ("Weather", "where the Settings icon should be"),
])
def test_open_settings_never_taps_text_above_the_label(above, message):
    phone = FakePhone({"a": [row(above, 0.455), row("Settings", 0.5)]}, "a")
    with pytest.raises(Refused, match=message):
        Navigator(phone.controller()).settings_root()
    assert phone.count("tap") == 0 and phone.count("swipe") == 0


@pytest.mark.parametrize("top", ["Edit", "Cancel", "Done", None, "Mailboxes"])
@pytest.mark.parametrize("read_only", [True, False])
def test_press_back_refuses_without_a_back_button(top, read_only):
    rows = [row("Some Row", 0.4)] + ([row(top, 0.075, w=0.1)] if top else [])
    phone = FakePhone({"a": rows}, "a")
    with pytest.raises(Refused, match="no Back button"):
        Navigator(phone.controller(), read_only).press_back()
    assert phone.count("tap") == 0


@pytest.mark.parametrize("label", ["< Mailboxes", "‹", "Back", "Privacy & Security"])
def test_press_back_taps_a_detected_back_button(label):
    phone = FakePhone({"a": [row(label, 0.075, w=0.1)]}, "a")
    Navigator(phone.controller()).press_back()
    assert phone.count("tap") == 1


def test_settings_root_with_left_aligned_title_is_still_root():
    assert server.is_settings_root({"rows": [row("Settings", 0.12), *ROOT[1:]]})


def test_tap_text_mail_is_refused_on_home_and_allowed_in_settings_apps():
    home = [row("Mail", 0.3), row("Settings", 0.5), row("Calendar", 0.3, x=0.6)]
    phone = FakePhone({"home": home}, "home")
    with pytest.raises(Refused, match="not on a confirmed Settings screen"):
        Navigator(phone.controller()).tap_text("Mail")
    assert phone.count("tap") == 0

    apps = [row("Apps", 0.075, x=0.4, w=0.2), row("Mail", 0.4)]
    phone = FakePhone({"apps": apps, "mail": [HEADER]}, "apps", taps={("apps", "Mail"): "mail"})
    Navigator(phone.controller()).tap_text("Mail")
    assert phone.current == "mail" and phone.count("tap") == 1


def test_mobile_data_is_navigation():
    target = row("Mobile Data", 0.5)
    check_tap_allowed({"rows": [HEADER, target]}, target)


def test_scrolled_settings_root_is_recognised_without_its_title():
    rows = [row("Notifications", 0.3), row("Sounds & Haptics", 0.4), row("Privacy & Security", 0.5)]
    assert server.is_settings_root({"rows": rows})
    assert not server.is_settings_root({"rows": rows[:2]})
    assert not server.is_settings_root({"rows": [HEADER, *rows]})


@pytest.mark.parametrize("label", ["< Settings", "Battery"])
def test_back_is_allowed_with_a_toggle_behind_the_nav_bar(label):
    back = row(label, 0.075, w=0.1)
    behind = row("Raise to Wake", 0.09, toggle="ON")
    check_tap_allowed({"rows": [back, behind]}, back)


@pytest.mark.parametrize("label", ["Primary", "Personal", "SIMs"])
def test_sim_lines_are_navigation_only_under_mobile_service(label):
    target = row(label, 0.4)
    header = row("Mobile Service", 0.075, x=0.35)
    check_tap_allowed({"rows": [header, target]}, target)
    home = [target, row("Settings", 0.5)]
    with pytest.raises(Refused):
        check_tap_allowed({"rows": home}, target)
    with pytest.raises(Refused):
        check_tap_allowed({"rows": [HEADER, target]}, target)


def test_navigate_path_lifts_a_row_off_the_home_indicator():
    screens = {
        "low": [HEADER, row("General", 0.94)],
        "lifted": [HEADER, row("General", 0.7)],
        "done": [row("< Settings", 0.075), row("About", 0.4)],
    }
    phone = FakePhone(
        screens, "low", taps={("lifted", "General"): "done"}, swipes={("low", "down"): "lifted"}
    )
    result = Navigator(phone.controller()).navigate_path(["General"])
    assert "About" in result and "FAILED_AT" not in result
    assert ("swipe", "0.5000", "0.7200", "0.5000", "0.4500", "--duration-ms", "250") in phone.calls


CHEVRON = row("‹ Cellular", 0.075, w=0.1)


@pytest.mark.parametrize("rows", [
    [row("Mobile Data", 0.075, x=0.35), row("Primary ✓", 0.3), row("Personal", 0.4)],
    [CHEVRON, row("Cellular Data", 0.075, x=0.35), row("Primary", 0.3), row("Personal", 0.4)],
    [CHEVRON, row("Default Voice Line", 0.075, x=0.35), row("Primary", 0.3), row("Personal", 0.4)],
])
def test_sim_pickers_refuse_lines_in_read_only(rows):
    phone = FakePhone({"a": rows}, "a")
    with pytest.raises(Refused):
        Navigator(phone.controller()).tap_text("Personal")
    assert phone.count("tap") == 0


@pytest.mark.parametrize("text", [
    "Erase All Content and Settings", "Reset All Settings", "Delete Account", "Sign Out",
])
@pytest.mark.parametrize("approved", [frozenset(), frozenset({"true_tone"})])
def test_destructive_rows_are_refused_in_mutation_mode(text, approved):
    phone = FakePhone({"a": [row(text, 0.5)]}, "a")
    with pytest.raises(Refused, match="destructive"):
        Navigator(phone.controller(), False, approved).tap_text(text)
    assert phone.count("tap") == 0


def page(title, *rows):
    return [HEADER, row(title, 0.075, x=0.35), *rows]


@pytest.mark.parametrize("item, rows, text", [
    ("true_tone", page("Display & Brightness", row("True Tone", 0.4, toggle="ON")), "True Tone"),
    ("auto_lock", page("Auto-Lock", row("1 Minute", 0.4)), "1 Minute"),
    ("5g_mode", page("Voice & Data", row("5G Auto", 0.4)), "5G Auto"),
    ("system_services_location",
     page("System Services", row("Improve Maps", 0.4, toggle="ON")), "Improve Maps"),
    ("location_services", page("Location Services", row("Weather", 0.4)), "Weather"),
    ("location_services",
     [row("‹ Location Services", 0.075, w=0.1), row("Weather", 0.075, x=0.4), row("Never", 0.4)],
     "Never"),
])
def test_approved_items_gate_switches_and_pickers(item, rows, text):
    phone = FakePhone({"a": rows}, "a")
    Navigator(phone.controller(), False, frozenset({item})).tap_text(text)
    assert phone.count("tap") == 1
    phone = FakePhone({"a": rows}, "a")
    with pytest.raises(Refused, match="approved items"):
        Navigator(phone.controller(), False, frozenset({"keyboard_haptics"})).tap_text(text)
    assert phone.count("tap") == 0


@pytest.mark.parametrize("item, rows, text", [
    ("auto_lock", page("Display & Brightness", row("Dark", 0.4)), "Dark"),
    ("background_app_refresh",
     page("Background App Refresh", row("Some App", 0.4, toggle="ON")), "Some App"),
    ("system_services_location",
     page("System Services", row("Find My iPhone", 0.4, toggle="ON")), "Find My iPhone"),
])
def test_approval_does_not_spill_onto_neighbouring_settings(item, rows, text):
    phone = FakePhone({"a": rows}, "a")
    with pytest.raises(Refused):
        Navigator(phone.controller(), False, frozenset({item})).tap_text(text)
    assert phone.count("tap") == 0


def test_approved_run_can_still_navigate():
    phone = FakePhone({"a": page("General", row("About", 0.4))}, "a")
    Navigator(phone.controller(), False, frozenset({"true_tone"})).tap_text("About")
    assert phone.count("tap") == 1


@pytest.mark.parametrize("read_only, x", [(False, "0.8550"), (None, "0.2500")])
def test_switches_are_tapped_on_the_pill(read_only, x):
    text, toggle = ("True Tone", "ON") if read_only is False else ("General", None)
    phone = FakePhone({"a": [HEADER, row(text, 0.4, toggle=toggle)]}, "a")
    Navigator(phone.controller(), bool(read_only), frozenset({"true_tone"})).tap_text(text)
    assert next(call for call in phone.calls if call[0] == "tap")[1] == x


def test_approved_items_come_from_flag_or_environment(monkeypatch):
    seen = []
    monkeypatch.setattr(
        server, "build_server",
        lambda controller, read_only, approved: seen.append(approved)
        or SimpleNamespace(run=lambda _: None),
    )
    monkeypatch.setenv("APPROVED_ITEMS", "auto_lock")
    server.main(["--allow-mutations"])
    server.main(["--allow-mutations", "--approved-items", "true_tone, 5g_mode"])
    assert seen == [{"auto_lock"}, {"true_tone", "5g_mode"}]
    with pytest.raises(SystemExit):
        server.main(["--allow-mutations", "--approved-items", "typo"])


def test_every_checklist_item_has_a_grant():
    checklist = yaml.safe_load((REPO_ROOT / "checklist" / "battery-v1.yaml").read_text())
    assert {item["id"] for item in checklist["items"]} == set(server.APPROVAL_GRANTS)
