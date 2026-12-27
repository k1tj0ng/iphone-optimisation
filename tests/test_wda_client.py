"""WDA client and doctor tests. All HTTP goes through MockTransport."""

import json
import subprocess
import sys
from pathlib import Path

import httpx2 as httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_mcp.wda import (  # noqa: E402
    WDAClient,
    WDAConnectionError,
    WDAError,
    client as client_module,
    doctor,
    parse_source_json,
    parse_source_xml,
)

# RFC 5737 documentation address and a made-up identifier.
WIFI_HOST = "192.0.2.10"
WIFI_URL = f"http://{WIFI_HOST}:8100"
UDID = "00000000-000000000000001E"
ELEMENT_KEY = "element-6066-11e4-a52e-4f735466cecf"

XML_SOURCE = """<?xml version="1.0" encoding="UTF-8"?>
<XCUIElementTypeApplication type="XCUIElementTypeApplication" name="Settings">
  <XCUIElementTypeNavigationBar type="XCUIElementTypeNavigationBar" name="Battery" visible="true" x="0" y="50" width="390" height="44">
    <XCUIElementTypeButton type="XCUIElementTypeButton" label="Back" visible="true" enabled="true" x="0" y="50" width="60" height="44"/>
  </XCUIElementTypeNavigationBar>
  <XCUIElementTypeSwitch type="XCUIElementTypeSwitch" label="Low Power Mode" value="0" visible="true" x="300" y="200" width="51" height="31"/>
  <XCUIElementTypeSwitch type="XCUIElementTypeSwitch" label="Adaptive Power" value="1" x="300" y="150" width="51" height="31"/>
  <XCUIElementTypeStaticText type="XCUIElementTypeStaticText" label="Hidden" visible="false" x="0" y="300" width="1" height="1"/>
  <XCUIElementTypeOther type="XCUIElementTypeOther" visible="true" x="0" y="0" width="1" height="1"/>
  <XCUIElementTypeAlert type="XCUIElementTypeAlert" name="Notice" visible="true" x="20" y="400" width="300" height="100">
    <XCUIElementTypeStaticText type="XCUIElementTypeStaticText" label="Sure?" visible="true" x="30.5" y="420" width="100" height="20"/>
  </XCUIElementTypeAlert>
</XCUIElementTypeApplication>"""


class FakeWDA:
    """Records requests; ``down`` hosts refuse or time out, ``routes`` override replies."""

    def __init__(self, down=(), routes=None, error=httpx.ConnectError):
        self.down = set(down)
        self.routes = routes or {}
        self.error = error
        self.calls = []
        self.sessions = 0

    def __call__(self, request):
        host, path = request.url.host, request.url.path
        payload = json.loads(request.content) if request.content else None
        self.calls.append((host, request.method, path, payload))
        if host in self.down:
            raise self.error(f"cannot reach {request.url}", request=request)
        route = self.routes.get((request.method, path))
        if route:
            status, value = route.pop(0) if isinstance(route, list) else route
            return httpx.Response(status, json={"value": value})
        if path == "/status":
            value = {"ready": True, "os": {"version": "27.0"}, "ios": {"ip": host}, "uuid": UDID}
            return httpx.Response(200, json={"value": value})
        if path == "/session":
            self.sessions += 1
            return httpx.Response(200, json={"value": {"sessionId": f"S{self.sessions}"}})
        return httpx.Response(200, json={"value": None})

    def paths(self):
        return [path for _, _, path, _ in self.calls]


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    monkeypatch.setattr(client_module, "load_dotenv", lambda *a, **k: False)
    for name in ("WDA_WIFI_URL", "WDA_URL", "WDA_USB_URL"):
        monkeypatch.delenv(name, raising=False)


def make_client(fake, wifi_url=WIFI_URL, **kwargs):
    http = httpx.Client(transport=httpx.MockTransport(fake))
    return WDAClient(wifi_url=wifi_url, http_client=http, **kwargs)


def error(code, status=404, message=""):
    return (status, {"error": code, "message": message})


def test_wifi_primary_creates_one_session_and_redacts_status():
    fake = FakeWDA()
    client = make_client(fake)
    client.connect()
    status = client.status()

    assert client.transport == "wifi" and client.session_id == "S1" and fake.sessions == 1
    assert ("POST", "/session", {"capabilities": {"alwaysMatch": {}}}) in [c[1:] for c in fake.calls]
    assert set(status) == {"ok", "transport", "ready", "ios_version", "latency_ms"}
    assert status["ios_version"] == "27.0"
    assert WIFI_HOST not in json.dumps(status) and UDID not in json.dumps(status)


def test_environment_defaults(monkeypatch):
    monkeypatch.setenv("WDA_URL", "http://192.0.2.20:8100/")
    client = WDAClient()
    assert client.wifi_url == "http://192.0.2.20:8100"
    assert client.usb_url == "http://127.0.0.1:8100"
    client.close()
    monkeypatch.setenv("WDA_WIFI_URL", "192.0.2.21:8100")
    monkeypatch.setenv("WDA_USB_URL", "http://127.0.0.1:9100")
    client = WDAClient()
    assert client.wifi_url == "http://192.0.2.21:8100"
    assert client.usb_url == "http://127.0.0.1:9100"
    client.close()


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout])
def test_usb_fallback(failure):
    client = make_client(FakeWDA(down=[WIFI_HOST], error=failure))
    assert client.connect()["transport"] == "usb"
    assert client.session_id == "S1"


def test_usb_only_without_wifi_url():
    client = make_client(FakeWDA(), wifi_url=None)
    assert client.status()["transport"] == "usb"


def test_both_endpoints_down_raises_without_addresses():
    client = make_client(FakeWDA(down=[WIFI_HOST, "127.0.0.1"]))
    with pytest.raises(WDAConnectionError) as info:
        client.connect()
    assert WIFI_HOST not in str(info.value) and "docs/wda-setup.md" in str(info.value)


def test_mid_run_drop_retries_reads_on_usb():
    fake = FakeWDA(routes={("GET", "/session/S1/source"): (200, XML_SOURCE)})
    client = make_client(fake)
    client.connect()
    fake.down.add(WIFI_HOST)
    assert client.snapshot_screen()
    assert client.transport == "usb" and fake.sessions == 1


def test_action_that_may_have_been_delivered_is_not_replayed():
    fake = FakeWDA(error=httpx.ReadTimeout)
    client = make_client(fake)
    client.connect()
    fake.down.add(WIFI_HOST)
    with pytest.raises(WDAConnectionError) as info:
        client.click_element("E1")
    assert WIFI_HOST not in str(info.value)
    assert fake.paths().count("/session/S1/element/E1/click") == 1


def test_stale_session_is_recreated_once():
    fake = FakeWDA(routes={("POST", "/session/S1/wda/apps/launch"): error("invalid session id")})
    client = make_client(fake)
    client.launch_app("com.apple.Preferences")
    assert fake.paths()[-1] == "/session/S2/wda/apps/launch"


def test_error_messages_are_redacted():
    message = f"failed for {UDID} at {WIFI_URL}/x"
    fake = FakeWDA(routes={("POST", "/session/S1/url"): error("unknown error", 500, message)})
    with pytest.raises(WDAError) as info:
        make_client(fake).open_url("App-Prefs:root=General")
    assert UDID not in str(info.value) and WIFI_HOST not in str(info.value)


def check_elements(elements):
    switches = {e.label: e.toggle for e in elements if e.type == "XCUIElementTypeSwitch"}
    assert switches == {"Low Power Mode": "OFF", "Adaptive Power": "ON"}
    kinds = {e.type.removeprefix("XCUIElementType") for e in elements}
    assert kinds == {"NavigationBar", "Button", "Switch", "Alert", "StaticText"}
    assert [e.label for e in elements if e.type.endswith("StaticText")] == ["Sure?"]
    assert [(e.rect["y"], e.rect["x"]) for e in elements] == sorted(
        (e.rect["y"], e.rect["x"]) for e in elements
    )
    assert elements[-1].rect == {"x": 30.5, "y": 420.0, "width": 100.0, "height": 20.0}
    assert all(e.visible and e.element_id == "" for e in elements)
    assert all(e.toggle is None for e in elements if not e.type.endswith("Switch"))


def test_parse_source_xml():
    check_elements(parse_source_xml(XML_SOURCE))


def node(kind, y, x=0, width=1, height=1, **attrs):
    return {"type": kind, "rect": {"x": x, "y": y, "width": width, "height": height}, **attrs}


def test_parse_source_json():
    tree = node(
        "Application",
        0,
        children=[
            node("NavigationBar", 50, name="Battery", isVisible="1",
                 children=[node("Button", 50, label="Back", isEnabled="1")]),
            node("Switch", 200, 300, label="Low Power Mode", value="0"),
            node("Switch", 150, 300, label="Adaptive Power", value=1),
            node("StaticText", 300, label="Hidden", isVisible="0"),
            node("Other", 0),
            node("Alert", 400, 20, name="Notice",
                 children=[node("StaticText", 420, 30.5, 100, 20, label="Sure?")]),
        ],
    )
    check_elements(parse_source_json(tree))
    check_elements(parse_source_json({"value": tree}))


@pytest.mark.parametrize(
    "payload",
    [
        '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><r>&x;</r>',
        '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><r>&b;</r>',
        "<unclosed",
    ],
)
def test_unsafe_or_broken_xml_is_rejected(payload):
    with pytest.raises(WDAError):
        parse_source_xml(payload)


def parse_both(kind, **attrs):
    """The same single element through the XML and the JSON parser."""
    xml_attrs = " ".join(f'{key}="{value}"' for key, value in attrs.items())
    xml = parse_source_xml(f"<XCUIElementType{kind} {xml_attrs}/>")
    json_attrs = {("isSelected" if key == "selected" else key): v for key, v in attrs.items()}
    from_json = parse_source_json(node(kind, 0, **json_attrs))
    assert [(e.label, e.value) for e in xml] == [(e.label, e.value) for e in from_json]
    return xml


@pytest.mark.parametrize(
    "attrs, label",
    [
        ({"name": "checkmark"}, "✓"),
        ({"label": "Checkmark"}, "✓"),
        ({"label": "selected"}, "✓"),
        ({"label": "✔"}, "✔"),
        ({"name": "checkmark", "label": "5G Auto"}, "5G Auto ✓"),
    ],
)
def test_checkmark_image_is_kept(attrs, label):
    assert [e.label for e in parse_both("Image", **attrs)] == [label]


@pytest.mark.parametrize(
    "attrs",
    [{}, {"name": "battery.icon"}, {"name": "unselected"}, {"label": "Not Selected"},
     {"name": "checkmark", "visible": "false"}],
)
def test_other_images_are_dropped(attrs):
    assert parse_both("Image", **attrs) == []


@pytest.mark.parametrize(
    "attrs, value",
    [
        ({"label": "5G Auto", "selected": "true"}, "✓"),
        ({"label": "5G Auto", "value": "1"}, "✓"),
        ({"label": "Voice", "value": "Auto", "selected": "true"}, "Auto ✓"),
        ({"label": "5G Auto ✓", "selected": "true"}, None),
        ({"label": "5G Auto", "selected": "false"}, None),
    ],
)
def test_selected_cell_surfaces_tick(attrs, value):
    [cell] = parse_both("Cell", **attrs)
    assert (cell.label, cell.value) == (attrs["label"], value)


@pytest.mark.parametrize(
    "attrs, value",
    [
        ({"label": "5G Auto", "selected": "true"}, "✓"),
        ({"label": "5G Auto", "value": "1"}, "✓"),
        ({"label": "5G Auto", "selected": "false"}, None),
    ],
)
def test_selected_button_surfaces_tick(attrs, value):
    [button] = parse_both("Button", **attrs)
    assert (button.label, button.value) == (attrs["label"], value)


@pytest.mark.parametrize("kind", ["Alert", "Sheet", "Popover"])
def test_invisible_modal_containers_are_kept(kind):
    [modal] = parse_both(kind, name="Notice", visible="false")
    assert modal.type == f"XCUIElementType{kind}" and modal.visible is False


@pytest.mark.parametrize(
    "reply, expected",
    [
        ((200, {"bundleId": "com.apple.Preferences"}), "com.apple.Preferences"),
        ((200, {"bundleId": ""}), None),
        ((200, {"bundleId": 7}), None),
        ((200, {}), None),
        ((200, None), None),
        (error("unknown command"), None),
    ],
)
def test_active_app_bundle_id(reply, expected):
    fake = FakeWDA(routes={("GET", "/wda/activeAppInfo"): reply})
    client = make_client(fake)
    assert client.active_app_bundle_id() == expected
    assert client.transport == "wifi"
    assert fake.paths()[-1] == "/wda/activeAppInfo"


def test_active_app_bundle_id_raises_when_unreachable():
    with pytest.raises(WDAConnectionError):
        make_client(FakeWDA(down=[WIFI_HOST, "127.0.0.1"])).active_app_bundle_id()


def test_switch_value_one_is_not_a_tick():
    [switch] = parse_both("Switch", label="Wi-Fi", value="1")
    assert (switch.value, switch.toggle) == ("1", "ON")


def test_snapshot_accepts_json_value():
    tree = node("Switch", 1, label="Wi-Fi", value="1")
    fake = FakeWDA(routes={("GET", "/session/S1/source"): (200, tree)})
    assert make_client(fake).snapshot_screen()[0].toggle == "ON"


def test_actions_hit_expected_endpoints():
    fake = FakeWDA(
        routes={("GET", "/session/S1/window/size"): (200, {"width": 400, "height": 800})}
    )
    client = make_client(fake)
    client.launch_app("com.apple.Preferences")
    client.open_url("App-Prefs:root=General")
    client.press_home()
    client.click_element("E1")
    client.tap_point(3, 4)
    client.scroll()
    client.scroll("up")

    calls = [c[1:] for c in fake.calls]
    assert ("POST", "/session/S1/wda/apps/launch", {"bundleId": "com.apple.Preferences"}) in calls
    assert ("POST", "/session/S1/url", {"url": "App-Prefs:root=General"}) in calls
    assert ("POST", "/wda/homescreen", None) in calls
    assert ("POST", "/session/S1/element/E1/click", None) in calls
    assert ("POST", "/session/S1/wda/tap/0", {"x": 3, "y": 4}) in calls
    drags = [p for _, path, p in calls if path.endswith("dragfromtoforduration")]
    assert drags[0] == pytest.approx(
        {"fromX": 200, "fromY": 576, "toX": 200, "toY": 224, "duration": 0.25}
    )
    assert drags[1]["fromY"] == pytest.approx(224) and drags[1]["toY"] == pytest.approx(576)
    assert fake.paths().count("/session/S1/window/size") == 1
    with pytest.raises(ValueError):
        client.scroll("sideways")


def test_tap_falls_back_to_renamed_route():
    fake = FakeWDA(routes={("POST", "/session/S1/wda/tap/0"): error("unknown command")})
    make_client(fake).tap_point(1, 2)
    assert fake.paths()[-1] == "/session/S1/wda/tap"


def test_find_element():
    route = [(200, {ELEMENT_KEY: "E1"}), (200, {"ELEMENT": "E2"}), error("no such element"),
             error("unknown error", 500)]
    fake = FakeWDA(routes={("POST", "/session/S1/element"): route})
    client = make_client(fake)
    assert client.find_element("name", "Battery") == "E1"
    assert fake.calls[-1][3] == {"using": "name", "value": "Battery"}
    assert client.find_element("name", "Battery") == "E2"
    assert client.find_element("name", "Nope") is None
    with pytest.raises(WDAError):
        client.find_element("name", "Boom")


def test_close_leaves_borrowed_http_client_open():
    http = httpx.Client(transport=httpx.MockTransport(FakeWDA()))
    WDAClient(http_client=http).close()
    assert not http.is_closed
    owned = WDAClient()
    owned.close()
    assert owned._http.is_closed


def fake_subprocess(monkeypatch, xcode_ok=True, identities=1):
    def run(command, **kwargs):
        if command[0] == "xcodebuild":
            out = "Xcode 27.0\nBuild version 1A1\n" if xcode_ok else ""
            return subprocess.CompletedProcess(command, 0 if xcode_ok else 1, out, "")
        lines = [
            f'  {i + 1}) {"A" * 40} "Apple Development: someone@example.com (TEAMID1234)"'
            for i in range(identities)
        ]
        out = "\n".join([*lines, f"     {identities} valid identities found"])
        return subprocess.CompletedProcess(command, 0, out, "")

    monkeypatch.setattr(doctor.subprocess, "run", run)


@pytest.mark.parametrize("down, transport", [((), "wifi"), ((WIFI_HOST,), "usb")])
def test_doctor_passes_when_reachable(monkeypatch, capsys, down, transport):
    fake_subprocess(monkeypatch)
    fake = FakeWDA(down=down)
    assert doctor.main([], client=make_client(fake)) == 0

    out = capsys.readouterr().out
    assert f"transport={transport}" in out and "1 identities" in out and "FAIL" not in out
    for secret in (WIFI_HOST, "127.0.0.1", UDID, "example.com", "TEAMID1234", "A" * 40):
        assert secret not in out
    assert "/session" not in fake.paths()


def test_doctor_json_fails_with_hints(monkeypatch, capsys):
    fake_subprocess(monkeypatch, xcode_ok=False, identities=0)
    client = make_client(FakeWDA(down=[WIFI_HOST, "127.0.0.1"]))
    assert doctor.main(["--json"], client=client) == 1

    report = json.loads(capsys.readouterr().out)
    checks = {c["name"]: c for c in report["checks"]}
    assert report["ok"] is False
    assert checks["wda_endpoint"]["transport"] == "none"
    assert checks["signing_identity"]["detail"] == "0 identities"
    assert not checks["xcode"]["ok"]
    assert "docs/wda-setup.md" in checks["wda_endpoint"]["hint"]


def test_doctor_handles_missing_tools(monkeypatch, capsys):
    def run(command, **kwargs):
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(doctor.subprocess, "run", run)
    assert doctor.main([], client=make_client(FakeWDA(down=[WIFI_HOST, "127.0.0.1"]))) == 1
    out = capsys.readouterr().out
    assert "[FAIL] xcode" in out and "next:" in out
