"""Unit tests for the WDA Control Backend server. A fake client stands in for the iPhone."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from custom_mcp import wda_server  # noqa: E402
from custom_mcp.wda.client import (  # noqa: E402
    WDAConnectionError,
    WDAElement,
    WDAError,
    parse_source_xml,
)
from custom_mcp.wda_server import (  # noqa: E402
    Refused,
    WDANavigator,
    build_server,
    check_approved,
    check_tap_allowed,
    find_element,
    format_wda_screen,
)
from harness import run_audit  # noqa: E402

WIDTH, HEIGHT = 390.0, 844.0


def el(label, y, kind="Cell", x=16, w=358, h=44, value=None, toggle=None, name=None, eid=""):
    return WDAElement(
        element_id=eid, type=f"XCUIElementType{kind}", label=label,
        name=label if name is None else name, value=value, enabled=True, visible=True,
        rect={"x": x, "y": y - h / 2, "width": w, "height": h}, toggle=toggle,
    )


def switch(label, y, state="ON"):
    return el(label, y, "Switch", x=310, w=60, h=30, value="1" if state == "ON" else "0",
              toggle=state)


def nav(title):
    return el(title, 80, "NavigationBar", x=0, w=390)


def back(label="Settings"):
    return el(label, 70, "Button", x=8, w=80, h=36, name="BackButton")


def page(title, *items, parent="Settings"):
    return [back(parent), nav(title), *items]


ROOT = [
    nav("Settings"), el("General", 200), el("Accessibility", 260), el("Battery", 320),
    el("Display & Brightness", 380), el("Sounds & Haptics", 440),
]


class FakeClient:
    """Screens are element lists; taps and scrolls move between them by name."""

    def __init__(self, screens, start="root", taps=None, scrolls=None, launch="root"):
        self.screens, self.current, self.launch = screens, start, launch
        self.taps, self.scrolls = taps or {}, scrolls or {}
        self.calls = []
        self.fail_tap = None
        self.fail_home = None
        self.fail_terminate = None
        self.app = "com.apple.Preferences"

    def active_app_bundle_id(self):
        return self.app

    def connect(self):
        return {"ok": True}

    def status(self):
        return {"ok": True, "transport": "wifi", "ready": True, "ios_version": "27.0",
                "latency_ms": 12.5}

    def window_size(self):
        return WIDTH, HEIGHT

    def snapshot_screen(self):
        return list(self.screens[self.current])

    def terminate_app(self, bundle_id):
        self.calls.append(("terminate", bundle_id))
        if self.fail_terminate:
            raise self.fail_terminate

    def launch_app(self, bundle_id):
        self.calls.append(("launch", bundle_id))
        self.current = self.launch

    def press_home(self):
        self.calls.append(("home",))
        if self.fail_home:
            raise self.fail_home
        self.current = "home"

    def scroll(self, direction="down", window_size=None):
        self.calls.append(("scroll", direction))
        self.current = self.scrolls.get((self.current, direction), self.current)

    def click_element(self, element_id):
        self.calls.append(("click", element_id))
        self._follow(next(e for e in self.screens[self.current] if e.element_id == element_id))

    def tap_point(self, x, y):
        hits = [
            e for e in self.screens[self.current]
            if e.type != "XCUIElementTypeNavigationBar"
            and abs(e.rect["x"] + e.rect["width"] / 2 - x) < 1
            and abs(e.rect["y"] + e.rect["height"] / 2 - y) < 1
        ]
        assert hits, f"tap at empty point {x},{y}"
        self.calls.append(("tap", hits[0].label))
        if self.fail_tap:
            raise self.fail_tap
        self._follow(hits[0])

    def _follow(self, target):
        key = (self.current, "<back>" if target.name == "BackButton" else target.label)
        self.current = self.taps.get(key, self.current)

    def taps_sent(self):
        return [c for c in self.calls if c[0] in ("tap", "click")]


def navigator(client, read_only=True, approved=frozenset()):
    return WDANavigator(client, read_only, approved, sleep=lambda _: None)


# --- Formatting --------------------------------------------------------------

def test_format_groups_rows_dedups_and_marks_toggles():
    screen = [
        el("9:41", 20, "StaticText"),
        nav("Display & Brightness"),
        el("True Tone", 200),
        el("True Tone", 204, "StaticText", x=20, w=100, h=20),
        switch("True Tone", 200, "ON"),
        el("Auto-Lock", 260, value="1 Minute"),
        switch("Raise to Wake", 320, "OFF"),
        el("", 400, "Other"),
        el("Bold Text", 500),
        el("Text Size", 519),
    ]
    assert format_wda_screen(screen).split("\n") == [
        "Display & Brightness",
        "True Tone [TOGGLE: ON]",
        "Auto-Lock | 1 Minute",
        "Raise to Wake [TOGGLE: OFF]",
        "Bold Text",
        "Text Size",
    ]


def test_format_drops_parts_covered_by_combined_label():
    screen = [el("Auto-Lock, 1 Minute", 200),
              el("Auto-Lock", 200, "StaticText", x=20, w=90, h=20),
              el("1 Minute", 200, "StaticText", x=280, w=80, h=20)]
    assert format_wda_screen(screen) == "Auto-Lock, 1 Minute"


def test_format_skips_hidden_elements():
    hidden = el("Secret", 200)
    hidden.visible = False
    assert format_wda_screen([hidden]) == "(no text on screen)"


# --- Read-only guard -----------------------------------------------------------

def assert_refused(screen, target):
    with pytest.raises(Refused):
        check_tap_allowed(screen, target, WIDTH)


def test_read_only_allows_navigation_rows():
    for label in ("General", "Battery", "Display & Brightness"):
        check_tap_allowed(ROOT, next(e for e in ROOT if e.label == label), WIDTH)
    row = el("Auto-Lock, 30 seconds", 200)
    check_tap_allowed(page("Display & Brightness", row), row, WIDTH)
    screen = page("Battery", el("Battery Health", 200))
    check_tap_allowed(screen, screen[0], WIDTH)


def test_read_only_refuses_switches_and_their_rows():
    row, toggle = el("Auto-Lock", 200), switch("Auto-Lock", 200)
    screen = page("Display & Brightness", row, toggle)
    assert_refused(screen, row)
    assert_refused(screen, toggle)


@pytest.mark.parametrize("label", [
    "Transfer or Reset iPhone", "Sign Out", "Erase All Content and Settings", "Shut Down",
    "Clear History and Website Data", "Remove This Device", "Stop Sharing", "Delete App",
])
@pytest.mark.parametrize("read_only", [True, False])
def test_destructive_rows_refused_in_every_mode(label, read_only):
    client = FakeClient({"root": page("General", el(label, 200))})
    agent = navigator(client, read_only, frozenset() if read_only else frozenset(("true_tone",)))
    with pytest.raises(Refused, match="destructive"):
        agent.tap_text(label)
    assert not client.taps_sent()


def test_alert_allows_only_cancel():
    cancel = el("Cancel", 500, "Button", x=40, w=140)
    other = el("General", 500, "Button", x=200, w=140)
    screen = [*ROOT[:1], el("Alert", 400, "Alert", h=200), cancel, other]
    check_tap_allowed(screen, cancel, WIDTH)
    assert_refused(screen, other)
    check_approved(screen, cancel, WIDTH, frozenset(("auto_lock",)))
    off = el("Turn Off", 560, "Button", x=200, w=140)
    with pytest.raises(Refused, match="alert"):
        check_approved([*screen, off], off, WIDTH, frozenset(("auto_lock",)))


def test_read_only_refuses_picker_choices_and_ticked_screens():
    choice = el("Never", 400)
    assert_refused(page("Auto-Lock", choice, parent="Display & Brightness"), choice)
    general = el("General", 200)
    assert_refused(page("Voice & Data", general, parent="Cellular"), general)
    assert_refused(page("Mobile Service", general, el("LTE ✓", 300)), general)


@pytest.mark.parametrize("screen_title,parent,extra", [
    ("Mobile Data", "Mobile Service", [el("✓", 260, "Button", x=340, w=20, name="checkmark")]),
    ("Cellular Data", "Back", []),
    ("Default Voice Line", "Cellular", []),
])
def test_sim_line_pickers_refused(screen_title, parent, extra):
    line = el("Primary", 200)
    assert_refused(page(screen_title, line, *extra, parent=parent), line)


def test_sim_line_allowed_only_on_the_service_page():
    line = el("Primary", 200)
    check_tap_allowed(page("Mobile Service", line), line, WIDTH)
    assert_refused(page("About", line), line)


def test_mail_outside_settings_refused():
    mail = el("Mail", 300, "Button", x=40, w=60)
    home = [mail, el("Settings", 400, "Button", x=40, w=60)]
    assert_refused(home, mail)
    apps = page("Apps", mail)
    check_tap_allowed(apps, mail, WIDTH)


def test_unknown_row_and_value_control_refused():
    row = el("Airplane Mode Options", 200)
    assert_refused(page("General", row), row)
    slider = el("General", 200, "Slider")
    assert_refused(page("General", slider), slider)
    search = el("Search", 160, "SearchField")
    assert_refused(page("Apps", search), search)


@pytest.mark.parametrize("label", [
    "VPN & Device Management", "VPN", "DNS", "Data Mode", "Mobile Data Network", "Network Selection",
])
def test_network_settings_navigation_allowed(label):
    row = el(label, 200)
    check_tap_allowed(page("General", row), row, WIDTH)


def test_apps_page_allows_non_switch_app_rows_only():
    app = el("Example App", 240)
    check_tap_allowed(page("Apps", app), app, WIDTH)
    assert_refused(page("General", app), app)
    toggled = el("Example App", 240)
    assert_refused(page("Apps", toggled, switch("Example App", 240)), toggled)
    destructive = el("Delete App", 300)
    assert_refused(page("Apps", destructive), destructive)


# --- Mutations -----------------------------------------------------------------

@pytest.mark.parametrize("argv", [
    ["--allow-mutations"], ["--allow-mutations", "--approved-items", " , "],
])
def test_mutations_without_approved_items_rejected_at_startup(monkeypatch, argv):
    monkeypatch.delenv("APPROVED_ITEMS", raising=False)
    monkeypatch.setattr(wda_server, "WDAClient", lambda: pytest.fail("client created"))
    with pytest.raises(SystemExit):
        wda_server.main(argv)


def test_env_mutations_and_unknown_items_rejected(monkeypatch):
    monkeypatch.setenv("ALLOW_MUTATIONS", "1")
    monkeypatch.delenv("APPROVED_ITEMS", raising=False)
    with pytest.raises(SystemExit):
        wda_server.main([])
    with pytest.raises(SystemExit):
        wda_server.main(["--allow-mutations", "--approved-items", "true_tone,bogus"])
    with pytest.raises(ValueError):
        build_server(FakeClient({"root": ROOT}), read_only=False)
    with pytest.raises(ValueError):
        navigator(FakeClient({"root": ROOT}), False, frozenset(("bogus",)))


def test_mutations_toggle_only_approved_switches():
    screen = page("Display & Brightness", el("True Tone", 200), switch("True Tone", 200),
                  el("Always On Display", 300), switch("Always On Display", 300))
    client = FakeClient({"root": screen})
    agent = navigator(client, False, frozenset(("true_tone",)))
    agent.tap_text("True Tone")
    assert client.taps_sent() == [("tap", "True Tone")]
    with pytest.raises(Refused, match="approved"):
        agent.tap_text("Always On Display")
    assert len(client.taps_sent()) == 1


def test_mutations_pick_only_approved_options():
    never = el("30 seconds", 300)
    screen = page("Auto-Lock", never, parent="Display & Brightness")
    check_approved(screen, never, WIDTH, frozenset(("auto_lock",)))
    with pytest.raises(Refused):
        check_approved(screen, never, WIDTH, frozenset(("true_tone",)))


def test_protected_switch_not_covered_by_page_grant():
    find_my = switch("Find My iPhone", 200)
    screen = page("System Services", find_my, parent="Location Services")
    with pytest.raises(Refused):
        check_approved(screen, find_my, WIDTH, frozenset(("system_services_location",)))


# --- Navigation ------------------------------------------------------------------

def settings_client(**kwargs):
    screens = {
        "root": ROOT,
        "battery": page("Battery", el("Battery Health", 200), el("Power Mode", 260)),
        "health": page("Battery Health", el("Maximum Capacity, 90%", 200), parent="Battery"),
        "power": page("Power Mode", el("Low Power Mode", 200), switch("Low Power Mode", 200, "OFF"),
                      parent="Battery"),
        "display": page("Display & Brightness", el("Auto-Lock, 1 Minute", 200),
                        el("True Tone", 260), switch("True Tone", 260)),
        "lock": page("Auto-Lock", el("1 Minute", 200), parent="Display & Brightness"),
        "home": [el("Settings", 400, "Button", x=40, w=60)],
    }
    taps = {
        ("root", "Battery"): "battery", ("root", "Display & Brightness"): "display",
        ("battery", "Battery Health"): "health", ("battery", "Power Mode"): "power",
        ("battery", "<back>"): "root", ("health", "<back>"): "battery",
        ("power", "<back>"): "battery", ("display", "Auto-Lock, 1 Minute"): "lock",
        ("display", "<back>"): "root", ("lock", "<back>"): "display",
    }
    return FakeClient(screens, taps=taps, **kwargs)


def test_inspect_paths_shares_prefixes_and_returns_home():
    client = settings_client()
    out = navigator(client).inspect_paths(
        [["Battery", "Battery Health"], ["Battery", "Power Mode"],
         ["Display & Brightness", "Auto-Lock"]],
        return_home=True,
    )
    assert "=== PATH: Battery > Battery Health ===" in out
    assert "Maximum Capacity, 90%" in out
    assert "Low Power Mode [TOGGLE: OFF]" in out
    assert "FAILED_AT" not in out
    assert not [c for c in client.calls if c[0] in ("launch", "terminate")]  # already at root
    assert [c[1] for c in client.taps_sent()] == [
        "Battery", "Battery Health", "Battery", "Power Mode",  # back to Battery only
        "Battery", "Settings", "Display & Brightness", "Auto-Lock, 1 Minute",
    ]
    assert client.calls[-1] == ("home",)


def test_inspect_paths_continues_after_a_missing_path():
    client = settings_client()
    out = navigator(client).inspect_paths(
        [["Battery", "No Such Row"], ["Battery", "Battery Health"]]
    )
    first, second = out.split("=== PATH: Battery > Battery Health ===")
    assert "REACHED: Battery | FAILED_AT: No Such Row" in first
    assert "Maximum Capacity, 90%" in second
    assert ("home",) not in client.calls


def test_inspect_paths_continues_after_a_wda_error():
    client = settings_client()
    client.fail_tap = WDAConnectionError("lost the wifi connection to WDA")
    out = navigator(client).inspect_paths([["Battery"], ["Display & Brightness"]])
    assert out.count("FAILED_AT") == 2
    assert [c[1] for c in client.taps_sent()] == ["Battery", "Display & Brightness"]


def test_inspect_paths_reads_a_switch_leaf_without_tapping_it():
    client = settings_client()
    out = navigator(client).inspect_paths([["Display & Brightness", "True Tone"]])
    assert "True Tone [TOGGLE: ON]" in out and "FAILED_AT" not in out
    assert [c[1] for c in client.taps_sent()] == ["Display & Brightness"]


def test_open_settings_relaunches_from_a_subpage():
    client = settings_client(start="health")
    assert navigator(client).settings_root() == ROOT
    assert client.calls == [
        ("terminate", "com.apple.Preferences"), ("launch", "com.apple.Preferences"),
    ]


def test_open_settings_does_not_relaunch_at_root():
    client = settings_client()
    assert navigator(client).settings_root() == ROOT
    assert not client.calls


def test_open_settings_relaunches_from_another_app():
    client = settings_client()
    client.app = "com.example.App"
    navigator(client).settings_root()
    assert [c[0] for c in client.calls] == ["terminate", "launch"]


def test_open_settings_backs_out_when_terminate_fails():
    client = settings_client(start="health", launch="health")
    client.fail_terminate = WDAError("unknown command")
    assert navigator(client).settings_root() == ROOT
    assert len(client.taps_sent()) == 2


@pytest.mark.parametrize("read_only", [True, False])
def test_foreground_settings_allows_rows_on_an_unrecognised_screen(read_only):
    screen = [el("Display & Brightness", 400)]
    assert not wda_server.is_inside_settings(screen, WIDTH)
    assert_refused(screen, screen[0])
    client = FakeClient({"root": screen})
    approved = frozenset() if read_only else frozenset(("true_tone",))
    navigator(client, read_only, approved).tap_text("Display & Brightness")
    assert client.taps_sent() == [("tap", "Display & Brightness")]


def test_travel_sim_line_is_gated_like_other_lines():
    line = el("Travel", 200)
    check_tap_allowed(page("Mobile Service", line), line, WIDTH, in_settings=True)
    for screen in (page("About", line), page("Mobile Service", line, el("LTE ✓", 300))):
        with pytest.raises(Refused):
            check_tap_allowed(screen, line, WIDTH, in_settings=True)


def test_failed_tap_is_not_retried():
    client = settings_client()
    client.fail_tap = WDAError("boom")
    with pytest.raises(WDAError):
        navigator(client).tap_text("Battery")
    assert len(client.taps_sent()) == 1


def test_element_id_is_clicked_when_present():
    client = FakeClient({"root": [*ROOT[:-1], el("Sounds & Haptics", 440, eid="e1")]})
    navigator(client).tap_text("Sounds & Haptics")
    assert client.taps_sent() == [("click", "e1")]


def test_navigate_path_scrolls_down_to_find_a_row():
    client = settings_client(scrolls={("root", "down"): "lower"})
    client.screens["lower"] = [nav("Settings"), el("General", 120), el("Battery", 200),
                               el("Privacy & Security", 400), el("Apps", 460)]
    client.screens["privacy"] = page("Privacy & Security", el("Location Services", 200))
    client.taps[("lower", "Privacy & Security")] = "privacy"
    out = navigator(client).navigate_path(["Privacy & Security"], from_root=True)
    assert "Location Services" in out


def test_press_back_refuses_without_a_back_button():
    client = FakeClient({"root": [el("General", 200)]})
    with pytest.raises(Refused, match="no Back button"):
        navigator(client).press_back()
    assert not client.taps_sent()


def test_scroll_and_collect_dedups_and_stops():
    screens = {
        "a": [el("One", 200), el("Two", 260)],
        "b": [el("Two", 200), el("Three", 260)],
        "c": [el("Three", 200), el("Four", 260)],
    }
    scrolls = {("a", "down"): "b", ("b", "down"): "c"}
    out = navigator(FakeClient(screens, "a", scrolls=scrolls)).scroll_and_collect(max_swipes=9)
    assert out.split("\n") == [
        "One", "Two", "Three", "Four", "total_unique_lines: 4", "swipes_performed: 3",
    ]
    client = FakeClient(screens, "a", scrolls=scrolls)
    out = navigator(client).scroll_and_collect(stop_at_text="three")
    assert "Four" not in out and "swipes_performed: 1" in out


# --- MCP surface and config ---------------------------------------------------------

def test_server_exposes_nine_tools_and_status():
    server = build_server(FakeClient({"root": ROOT}), sleep=lambda _: None)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert names == {
        "status", "read_screen", "open_settings", "navigate_path", "inspect_paths",
        "scroll_and_collect", "tap_text", "press_back", "press_home",
    }
    result = asyncio.run(server.call_tool("status", {}))
    assert json.loads(result.content[0].text) == {
        "transport": "wifi", "ready": True, "ios_version": "27.0", "latency_ms": 12.5,
        "read_only": True, "zero_mac_hijack": True,
    }


def test_config_works_with_the_benchmark_harness(capsys):
    config = REPO_ROOT / "configs" / "mcp-wda.json"
    spec = json.loads(config.read_text())["mcpServers"]["wda"]
    assert spec["args"][-2:] == ["custom_mcp.wda_server", "--read-only"]
    assert run_audit.main(["--backend", str(config), "--dry-run"]) == 0
    assert "mcp__wda__*" in capsys.readouterr().out


# --- Real WDA XML through the parser and the guard --------------------------------

def node(kind, label, y, x=16, w=358, h=44, visible="true", name=None, children=""):
    return (
        f'<XCUIElementType{kind} type="XCUIElementType{kind}" label="{label}" '
        f'name="{label if name is None else name}" visible="{visible}" enabled="true" '
        f'x="{x}" y="{y - h // 2}" width="{w}" height="{h}">{children}</XCUIElementType{kind}>'
    )


def parsed(*nodes):
    return parse_source_xml(f"<AppiumAUT>{''.join(nodes)}</AppiumAUT>")


def xml_page(title, *nodes):
    return parsed(
        node("Button", "Settings", 70, x=8, w=80, h=36, name="BackButton"),
        node("NavigationBar", title, 80, x=0, w=390), *nodes,
    )


@pytest.mark.parametrize("container", ["Alert", "Sheet", "Popover"])
@pytest.mark.parametrize("read_only", [True, False])
def test_turn_off_in_invisible_prompt_is_refused(container, read_only):
    button = node("Button", "Turn Off", 500, x=200, w=140)
    screen = xml_page(
        "Location Services",
        node(container, "Prompt", 450, h=200, visible="false", children=button),
    )
    assert wda_server.is_alert(screen)
    client = FakeClient({"root": screen})
    agent = navigator(client, read_only, frozenset() if read_only else frozenset(("location_services",)))
    with pytest.raises(Refused, match="confirms a change"):
        agent.tap_text("Turn Off")
    assert not client.taps_sent()


@pytest.mark.parametrize("label", ["Turn Off", "Disable", "Continue", "Confirm", "OK"])
def test_confirmation_labels_refused_without_a_prompt(label):
    screen = xml_page("Location Services", node("Button", label, 400))
    client = FakeClient({"root": screen})
    with pytest.raises(Refused, match="confirms a change"):
        navigator(client, False, frozenset(("location_services",))).tap_text(label)
    assert not client.taps_sent()


@pytest.mark.parametrize("app", ["com.example.App", None])
@pytest.mark.parametrize("act", [
    lambda agent: agent.tap_text("General"),
    lambda agent: agent.press_back(),
    lambda agent: agent.navigate_path(["General"]),
])
def test_no_tap_unless_settings_is_foreground(app, act):
    client = FakeClient({"root": xml_page("Battery", node("Cell", "General", 200))})
    client.app = app
    try:
        out = act(navigator(client))
    except Refused as refusal:
        out = str(refusal)
    assert "foreground app is not Settings (com.apple.Preferences); no tap sent." in out
    assert not client.taps_sent()


def test_inspect_paths_sends_no_tap_outside_settings():
    client = settings_client()
    client.app = "com.example.App"
    out = navigator(client).inspect_paths([["Battery"]])
    assert "foreground app is not Settings" in out
    assert not client.taps_sent()


def test_bare_settings_label_needs_settings_context():
    screen = parsed(node("Button", "Settings", 400, x=40, w=60))
    with pytest.raises(Refused):
        check_tap_allowed(screen, screen[0], WIDTH)


def test_inspect_paths_keeps_results_when_home_fails():
    client = settings_client()
    client.fail_home = WDAError("homescreen failed")
    out = navigator(client).inspect_paths([["Battery", "Battery Health"]], return_home=True)
    assert "Maximum Capacity, 90%" in out
    assert out.endswith("HOME_FAILED: homescreen failed")


@pytest.mark.parametrize("y", [95, 800])
def test_tap_text_skips_rows_under_the_bars(y):
    client = FakeClient({"root": xml_page("General", node("Cell", "About", y, h=30))})
    with pytest.raises(Refused, match="bar"):
        navigator(client).tap_text("About")
    assert not client.taps_sent()


def test_tap_text_still_taps_back():
    client = FakeClient({"root": xml_page("General")})
    navigator(client).tap_text("Settings")
    assert client.taps_sent() == [("tap", "Settings")]


def test_find_element_does_not_fuzzy_match_short_names():
    apps = page(
        "Apps",
        el("Firefox", 200),
        el("Gmail", 260),
        el("Google", 320),
        el("verification for Siri Event Suggestions in Mail and", 380),
    )
    assert find_element(apps, "Mail") is None


def test_bulleted_travel_sim_line_allowed_on_mobile_page():
    line = el("• Travel", 200)
    check_tap_allowed(page("Mobile", line), line, WIDTH, in_settings=True)
    phone = el("+61 400 000 000", 240)
    check_tap_allowed(page("Mobile", phone), phone, WIDTH, in_settings=True)
    assert_refused(page("About", phone), phone)


def test_ocr_space_split_allowlist_row_is_allowed():
    row = el("Notif ications", 300)
    check_tap_allowed(page("Settings", row), row, WIDTH, in_settings=True)


def test_scroll_and_collect_stops_at_end_despite_navbar_ocr_jitter():
    screen_a = [
        nav("Mobile"),
        el("SIMs", 200),
        el("Travel", 260),
        el("Personal Hotspot", 320),
        el("Mobile Data", 380),
    ]
    screen_b = [
        nav("((T)) Mobile"),
        el("SIMs", 200),
        el("Travel", 260),
        el("Personal Hotspot", 320),
        el("Mobile Data", 380),
    ]
    client = FakeClient(
        {"root": screen_a, "bounce": screen_b},
        scrolls={("root", "down"): "bounce", ("bounce", "down"): "root"},
    )
    out = navigator(client).scroll_and_collect(direction="down", max_swipes=10)
    assert "swipes_performed: 1" in out


def test_scroll_and_collect_merges_final_rows_before_stopping():
    rows_a = [nav("Location Services")] + [el(f"App {i}", 160 + i * 40) for i in range(10)]
    rows_b = [nav("Location Services")] + [el(f"App {i}", 160 + (i - 1) * 40) for i in range(1, 11)]
    client = FakeClient({"root": rows_a, "end": rows_b}, scrolls={("root", "down"): "end"})
    out = navigator(client).scroll_and_collect(direction="down", max_swipes=5)
    assert "App 10" in out
    assert "swipes_performed: 1" in out


def test_walk_refuses_second_tap_when_foreground_app_changes_mid_walk():
    client = settings_client()

    class ForegroundDropClient(FakeClient):
        def tap_point(self, x, y):
            super().tap_point(x, y)
            self.app = "com.example.OtherApp"

    drop = ForegroundDropClient(client.screens, taps=client.taps)
    out = navigator(drop).navigate_path(["Battery", "Battery Health"], from_root=True)
    assert "foreground app is not Settings" in out
    assert len(drop.taps_sent()) == 1


def test_switch_tap_hits_right_edge_pill_for_ocr_and_full_row_rects():
    ocr_switch = el("True Tone", 250, "Switch", x=36, w=90, toggle="OFF")
    long_ocr_switch = el("Motion Calibration & Distance", 250, "Switch", x=36, w=220, toggle="OFF")
    full_row_switch = el("True Tone", 250, "Switch", x=36, w=330, toggle="OFF")

    cases = (
        (ocr_switch, "Display & Brightness", "true_tone", WIDTH * 0.855),
        (long_ocr_switch, "System Services", "system_services_location", WIDTH * 0.855),
        (full_row_switch, "Display & Brightness", "true_tone", 341.0),
    )
    for switch_el, title, item_id, expected_x in cases:
        tapped: list[tuple[float, float]] = []

        class RecordingClient(FakeClient):
            def tap_point(self, x, y):
                tapped.append((x, y))

        client = RecordingClient({"root": page(title, switch_el)})
        navigator(client, False, frozenset((item_id,))).tap_text(switch_el.label)
        assert len(tapped) == 1
        assert tapped[0][0] == pytest.approx(expected_x)


def test_walk_detects_unchanged_screen_despite_ocr_jitter():
    jitter_root = [
        nav("Settings"),
        el("Aeroplane Mode", 140),
        el("Wi-Fi | Home ›", 200),
        el("Bluetooth | On >", 260),
        el("Mobile Service", 320),
        el("Battery", 380),
        el("General", 440),
        el("Accessibility", 500),
        el("Display & Brightness", 560),
    ]
    base_root = [
        nav("Settings"),
        el("Aeroplane Mode", 140),
        el("Wi-Fi | Home >", 200),
        el("Bluetooth | On >", 260),
        el("Mobile Service", 320),
        el("Battery", 380),
        el("General", 440),
        el("Accessibility", 500),
        el("Display & Brightness", 560),
    ]
    client = FakeClient({"root": base_root, "jitter": jitter_root})
    client.taps[("root", "Accessibility")] = "jitter"
    out = navigator(client).navigate_path(["Accessibility", "Display & Text Size"])
    assert "FAILED_AT: Accessibility" in out
    assert "screen did not change after tap" in out


def test_walk_rereads_once_without_retapping_on_slow_transition():
    base_root = list(ROOT)
    display_page = page("Display & Brightness", el("Auto-Lock", 200))
    snapshots = iter([base_root, base_root, display_page])

    class SlowTransitionClient(FakeClient):
        def snapshot_screen(self, fast: bool = False):
            return next(snapshots, display_page)

    client = SlowTransitionClient({"root": base_root})
    out = navigator(client).navigate_path(["Display & Brightness"])
    assert "Auto-Lock" in out
    assert client.taps_sent() == [("tap", "Display & Brightness")]
