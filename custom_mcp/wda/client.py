"""Thin HTTP client for WebDriverAgent, Wi-Fi first with USB fallback.

WDA URLs, IP addresses and device identifiers never appear in return values,
exception messages or logs.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2 as httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from dotenv import load_dotenv
from PIL import Image

DEFAULT_USB_URL = "http://127.0.0.1:8100"
DEFAULT_HELPER_PATH = Path(__file__).resolve().parents[1] / "native" / "bin" / "mirror_helper"

# /source takes seconds on iOS 27; a downscaled screenshot plus OCR takes well under one.
_OCR_WIDTH = 450
_STATUS_BAR_PT = 47.0
_TOP_BAND = 0.16
_NAV_BAR_HEIGHT = 0.14
# OCR rows carry no element type; these labels must be buttons for the alert guard to see them.
_ALERT_BUTTON_LABELS = frozenset(("cancel", "ok", "confirm", "erase", "delete", "allow", "don't allow"))
_SESSION_SETTINGS = {
    "waitForIdleTimeout": 0,
    "animationCoolOffTimeout": 0,
    "screenshotQuality": 2,
}

_TYPE_PREFIX = "XCUIElementType"
_KEPT_TYPES = frozenset(
    _TYPE_PREFIX + t
    for t in (
        "StaticText", "Switch", "Button", "Cell", "NavigationBar",
        "Alert", "Sheet", "Popover", "Other",
    )
)
# Modal containers can report visible="false" while blocking the screen.
_MODAL_TYPES = frozenset(_TYPE_PREFIX + t for t in ("Alert", "Sheet", "Popover"))
_TICKS = ("✓", "✔")
# An Image is kept only as a picker tick; "unselected" and friends are not ticks.
_TICK_IMAGE = re.compile(r"checkmark|✓|✔|(?<!un)(?<!de)(?<!not )selected")
_ELEMENT_KEYS = ("element-6066-11e4-a52e-4f735466cecf", "ELEMENT")
_REDACTIONS = (
    (re.compile(r"https?://[^\s\"'<>]+"), "<url>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<ip>"),
    (re.compile(r"\b(?:[0-9A-Fa-f]{8}-[0-9A-Fa-f]{16}|[0-9A-Fa-f]{40})\b"), "<udid>"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<email>"),
)


class WDAError(RuntimeError):
    """A WDA request failed. ``code`` is the W3C error string when WDA sent one."""

    def __init__(self, message: str, code: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class WDAConnectionError(WDAError):
    """No WDA endpoint could be reached."""


@dataclass
class WDAElement:
    """One accessibility element from a WDA source dump.

    Source dumps carry no element handles, so ``element_id`` is empty for parsed
    elements; use ``WDAClient.find_element`` to obtain a clickable ID.
    """

    element_id: str
    type: str
    label: str
    name: str
    value: str | None
    enabled: bool
    visible: bool
    rect: dict[str, float]
    toggle: str | None = None


def _redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def _as_bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes")


def _as_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _toggle_state(element_type: str, value: str | None) -> str | None:
    if element_type != _TYPE_PREFIX + "Switch":
        return None
    if value in ("1", "true", "on", "ON"):
        return "ON"
    if value in ("0", "false", "off", "OFF"):
        return "OFF"
    return None


def _build_element(element_type: str, attrs: dict[str, Any], rect: dict[str, Any]) -> WDAElement | None:
    if element_type and not element_type.startswith(_TYPE_PREFIX):
        element_type = _TYPE_PREFIX + element_type
    is_image = element_type == _TYPE_PREFIX + "Image"
    if element_type not in _KEPT_TYPES and not is_image:
        return None
    visible = _as_bool(attrs.get("visible"))
    if not visible and element_type not in _MODAL_TYPES:
        return None
    label = str(attrs.get("label") or "")
    name = str(attrs.get("name") or "")
    value = attrs.get("value")
    if isinstance(value, bool):
        value = "1" if value else "0"
    elif value is not None:
        value = str(value)
    if element_type == _TYPE_PREFIX + "Other" and not (label or name or value):
        return None
    if is_image:
        if not _TICK_IMAGE.search(f"{name}\n{label}".lower()):
            return None
        if label.strip().lower() in ("", "checkmark", "selected"):
            label = "✓"
        elif not any(tick in label for tick in _TICKS):
            label = f"{label} ✓"
    # A selected picker row is marked in its value, leaving the label matchable.
    selected = element_type in (_TYPE_PREFIX + "Cell", _TYPE_PREFIX + "Button") and (
        _as_bool(attrs.get("selected"), default=False) or value == "1"
    )
    if selected and not any(tick in f"{label}{value or ''}" for tick in _TICKS):
        value = "✓" if value in (None, "", "1") else f"{value} ✓"
    return WDAElement(
        element_id="",
        type=element_type,
        label=label,
        name=name,
        value=value,
        enabled=_as_bool(attrs.get("enabled")),
        visible=visible,
        rect={key: _as_float(rect.get(key)) for key in ("x", "y", "width", "height")},
        toggle=_toggle_state(element_type, value),
    )


def _screen_order(elements: list[WDAElement]) -> list[WDAElement]:
    return sorted(elements, key=lambda e: (e.rect["y"], e.rect["x"]))


def parse_source_xml(xml_text: str) -> list[WDAElement]:
    """Parse WDA's XML source into visible elements in reading order."""
    try:
        root = ElementTree.fromstring(xml_text)
    except (ElementTree.ParseError, DefusedXmlException) as exc:
        # The exception text can echo screen content, so only its type is kept.
        raise WDAError(f"could not parse WDA XML source ({type(exc).__name__})") from None

    elements = []
    for node in root.iter():
        attrs = dict(node.attrib)
        element = _build_element(attrs.get("type") or node.tag, attrs, attrs)
        if element:
            elements.append(element)
    return _screen_order(elements)


def parse_source_json(data: dict) -> list[WDAElement]:
    """Parse WDA's ``/source?format=json`` tree (with or without the ``value`` wrapper)."""
    root = data.get("value", data) if "type" not in data else data
    if not isinstance(root, dict):
        raise WDAError("could not parse WDA JSON source (no element tree)")

    elements = []
    stack = [root]
    while stack:
        node = stack.pop()
        attrs = {
            "label": node.get("label"),
            "name": node.get("name"),
            "value": node.get("value"),
            "enabled": node.get("isEnabled", node.get("enabled")),
            "visible": node.get("isVisible", node.get("visible")),
            "selected": node.get("isSelected", node.get("selected")),
        }
        element = _build_element(str(node.get("type") or ""), attrs, node.get("rect") or {})
        if element:
            elements.append(element)
        stack.extend(reversed([c for c in node.get("children") or [] if isinstance(c, dict)]))
    return _screen_order(elements)


def _run_helper(helper_path: Path, png_path: Path, fast: bool = False) -> dict:
    command = [str(helper_path), "detect-toggles", str(png_path)]
    if fast:
        command.append("--fast")
    result = subprocess.run(command, capture_output=True, text=True, timeout=30, check=True)
    return json.loads(result.stdout)


def _ocr_elements(rows: list[dict], width: float, height: float) -> list[WDAElement]:
    """Map OCR rows (boxes normalised to 0..1) to elements in point coordinates."""

    def element(kind: str, text: str, name: str, rect: tuple, toggle: str | None = None):
        return WDAElement(
            element_id="",
            type=_TYPE_PREFIX + kind,
            label=text,
            name=name,
            value=toggle,
            enabled=True,
            visible=True,
            rect=dict(zip(("x", "y", "width", "height"), rect)),
            toggle=toggle,
        )

    elements, has_header = [], False
    for row in rows:
        text, box = str(row["text"]), row["box"]
        x, y, w, h = (float(box[key]) for key in ("x", "y", "w", "h"))
        # The clock and battery would otherwise read as a page title.
        if (y + h / 2) * height < _STATUS_BAR_PT:
            continue
        toggle = row.get("toggle")
        stripped = text.strip()
        is_back = (
            y < _TOP_BAND and x < 0.35
            and (stripped.startswith(("<", "\u2039")) or stripped.lower() == "back")
        )
        has_header = has_header or y < _TOP_BAND
        kind, name = "StaticText", text
        if toggle in ("ON", "OFF", "UNKNOWN"):
            kind = "Switch"
        elif is_back:
            # A bare chevron has no words, so the name is what identifies it.
            kind, name, toggle = "Button", "BackButton", None
        else:
            toggle = None
            if stripped.lower().replace("\u2019", "'") in _ALERT_BUTTON_LABELS:
                kind = "Button"
        rect = (x * width, y * height, w * width, h * height)
        item = element(kind, text, name, rect, toggle)
        if row.get("checkmark") is True:
            item.value = f"{item.value} ✓" if item.value else "✓"
        elements.append(item)

    elements = _screen_order(elements)
    if has_header:
        bar = (0.0, 0.0, width, height * _NAV_BAR_HEIGHT)
        elements.insert(0, element("NavigationBar", "", "", bar))
    return elements


def _normalise_url(url: str | None) -> str | None:
    url = (url or "").strip().rstrip("/")
    if not url:
        return None
    return url if "://" in url else f"http://{url}"


class WDAClient:
    def __init__(
        self,
        wifi_url: str | None = None,
        usb_url: str | None = None,
        timeout_s: float = 10.0,
        http_client: httpx.Client | None = None,
        use_fast_ocr: bool = True,
        helper_path: Path | str | None = None,
        ocr_runner: Callable[[Path, bool], dict] | None = None,
    ) -> None:
        load_dotenv()
        # httpx logs every request URL (and so the iPhone's IP) at INFO.
        logging.getLogger("httpx2").setLevel(logging.WARNING)

        self.wifi_url = _normalise_url(
            wifi_url or os.environ.get("WDA_WIFI_URL") or os.environ.get("WDA_URL")
        )
        self.usb_url = _normalise_url(usb_url or os.environ.get("WDA_USB_URL") or DEFAULT_USB_URL)
        self.use_fast_ocr = use_fast_ocr
        self.helper_path = Path(helper_path or DEFAULT_HELPER_PATH)
        self._ocr_runner = ocr_runner or (
            lambda png, fast: _run_helper(self.helper_path, png, fast)
        )
        self.active_url: str | None = None
        self.transport: str | None = None
        self.session_id: str | None = None
        self._window_size: tuple[float, float] | None = None
        self._probe_timeout = httpx.Timeout(timeout_s, connect=min(timeout_s, 3.0))
        self._owns_http = http_client is None
        # trust_env=False: a system HTTP proxy must not intercept LAN/localhost WDA.
        self._http = http_client or httpx.Client(timeout=timeout_s, trust_env=False)

    # -- connection ---------------------------------------------------------

    def probe(self, url: str) -> dict | None:
        """``GET /status`` on one endpoint; ``None`` if it is not a responding WDA."""
        url = _normalise_url(url)
        if url is None:
            return None
        started = time.perf_counter()
        try:
            response = self._http.get(f"{url}/status", timeout=self._probe_timeout)
            latency_ms = (time.perf_counter() - started) * 1000
            value = response.json()["value"]
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError):
            return None
        if response.status_code != 200 or not isinstance(value, dict):
            return None
        os_info = value.get("os")
        return {
            "ready": bool(value.get("ready", True)),
            "ios_version": os_info.get("version") if isinstance(os_info, dict) else None,
            "latency_ms": round(latency_ms, 1),
        }

    def connect(self) -> dict:
        self.active_url = self.transport = None
        for transport, url in (("wifi", self.wifi_url), ("usb", self.usb_url)):
            result = self.probe(url) if url else None
            if result is None:
                continue
            self.active_url, self.transport = url, transport
            if self.session_id is None:
                self._create_session()
            return {"ok": True, "transport": transport, **result}

        wifi = "did not respond" if self.wifi_url else "is not configured (set WDA_WIFI_URL)"
        raise WDAConnectionError(
            f"WebDriverAgent unreachable: the Wi-Fi endpoint {wifi} and the USB endpoint did not "
            "respond. Check that WDA is running on the iPhone; see docs/wda-setup.md and run "
            "`uv run python -m custom_mcp.wda.doctor`."
        )

    def status(self) -> dict:
        if self.active_url is None:
            self.connect()
        result = self.probe(self.active_url)
        if result is None:
            self.connect()
            result = self.probe(self.active_url)
        if result is None:
            raise WDAConnectionError("WebDriverAgent stopped responding to /status")
        return {"ok": True, "transport": self.transport, **result}

    def _create_session(self) -> None:
        self._window_size = None
        body = self._send("POST", "/session", {"capabilities": {"alwaysMatch": {}}})
        value = body.get("value")
        session_id = (value.get("sessionId") if isinstance(value, dict) else None) or body.get(
            "sessionId"
        )
        if not session_id:
            raise WDAError("WDA did not return a session ID")
        self.session_id = str(session_id)
        # Without these, taps and scrolls stall waiting for iOS to go quiet.
        try:
            self._send(
                "POST",
                f"/session/{self.session_id}/appium/settings",
                {"settings": _SESSION_SETTINGS},
            )
        except WDAConnectionError:
            raise
        except WDAError:
            pass

    # -- transport ----------------------------------------------------------

    def _send(self, method: str, path: str, payload: dict | None = None) -> dict:
        """One request against the active endpoint, returning the decoded body."""
        try:
            response = self._http.request(method, f"{self.active_url}{path}", json=payload)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            transport = self.transport
            self.active_url = self.transport = None
            error = WDAConnectionError(f"lost the {transport} connection to WDA ({type(exc).__name__})")
            # Only a failure to connect proves the request never reached the phone.
            error.unsent = isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
            raise error from None
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise WDAError(
                f"WDA returned a non-JSON response (HTTP {response.status_code})",
                status=response.status_code,
            )
        value = body.get("value")
        code = value.get("error") if isinstance(value, dict) else None
        if code or response.status_code >= 400:
            message = str(value.get("message") or "") if isinstance(value, dict) else ""
            raise WDAError(
                _redact(f"WDA error (HTTP {response.status_code}) {code or ''}: {message[:200]}"),
                code=code,
                status=response.status_code,
            )
        return body

    def _request(self, method: str, path: str, payload: dict | None = None) -> Any:
        """Request ``path`` (``{sid}`` = session ID), returning ``value``.

        Reconnects once after a dropped link and recreates a stale session once.
        An action that may already have reached the phone is never replayed.
        """
        if self.active_url is None:
            self.connect()
        reconnected = renewed = False
        while True:
            try:
                return self._send(method, path.replace("{sid}", self.session_id or ""), payload).get(
                    "value"
                )
            except WDAConnectionError as exc:
                if reconnected or not (method == "GET" or getattr(exc, "unsent", False)):
                    raise
                reconnected = True
                self.connect()
            except WDAError as exc:
                if renewed or exc.code != "invalid session id" or "{sid}" not in path:
                    raise
                renewed = True
                self.session_id = None
                self._create_session()

    # -- observation --------------------------------------------------------

    def snapshot_screen(self, fast: bool = False) -> list[WDAElement]:
        """Elements on screen: from screenshot OCR when available, else from ``/source``.

        ``fast`` trades OCR accuracy for speed.
        """
        if self.use_fast_ocr and self.helper_path.exists():
            elements = self._snapshot_ocr(fast)
            if elements is not None:
                return elements
        source = self._request("GET", "/session/{sid}/source")
        if isinstance(source, dict):
            return parse_source_json(source)
        if isinstance(source, str):
            return parse_source_xml(source)
        raise WDAError("WDA returned an empty source")

    def _snapshot_ocr(self, fast: bool) -> list[WDAElement] | None:
        """``None`` when the screenshot or OCR step fails."""
        try:
            encoded = self._request("GET", "/screenshot")
        except WDAConnectionError:
            raise
        except WDAError:
            return None
        if not isinstance(encoded, str):
            return None
        width, height = self.window_size()
        try:
            # The screenshot is personal data: it only ever exists inside this directory.
            with tempfile.TemporaryDirectory() as directory:
                png_path = Path(directory) / "screen.png"
                with Image.open(io.BytesIO(base64.b64decode(encoded))) as image:
                    size = (_OCR_WIDTH, max(1, round(image.height * _OCR_WIDTH / image.width)))
                    image.resize(size, Image.Resampling.BILINEAR).save(png_path)
                result = self._ocr_runner(png_path, fast)
            if not result.get("ok", True):
                raise ValueError("helper reported failure")
            return _ocr_elements(result["rows"], width, height)
        except (
            OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError
        ) as exc:
            # Only the type: the message could echo screen content.
            logging.getLogger(__name__).warning("fast OCR failed (%s)", type(exc).__name__)
            return None

    def window_size(self) -> tuple[float, float]:
        if self._window_size is None:
            value = self._request("GET", "/session/{sid}/window/size")
            try:
                size = (float(value["width"]), float(value["height"]))
            except (TypeError, KeyError, ValueError):
                raise WDAError("WDA returned an invalid window size") from None
            self._window_size = size
        return self._window_size

    def active_app_bundle_id(self) -> str | None:
        """Bundle ID of the foreground app, or ``None`` if WDA does not say."""
        try:
            value = self._request("GET", "/wda/activeAppInfo")
        except WDAConnectionError:
            raise
        except WDAError:
            return None
        bundle_id = value.get("bundleId") if isinstance(value, dict) else None
        return bundle_id if isinstance(bundle_id, str) and bundle_id else None

    def find_element(self, using: str, value: str) -> str | None:
        try:
            found = self._request("POST", "/session/{sid}/element", {"using": using, "value": value})
        except WDAError as exc:
            if exc.code == "no such element":
                return None
            raise
        if not isinstance(found, dict):
            return None
        return next((str(found[key]) for key in _ELEMENT_KEYS if found.get(key)), None)

    # -- actions ------------------------------------------------------------

    def launch_app(self, bundle_id: str) -> None:
        self._request("POST", "/session/{sid}/wda/apps/launch", {"bundleId": bundle_id})

    def terminate_app(self, bundle_id: str) -> None:
        self._request("POST", "/session/{sid}/wda/apps/terminate", {"bundleId": bundle_id})

    def open_url(self, url: str) -> None:
        self._request("POST", "/session/{sid}/url", {"url": url})

    def press_home(self) -> None:
        self._request("POST", "/wda/homescreen")

    def click_element(self, element_id: str) -> None:
        self._request("POST", f"/session/{{sid}}/element/{element_id}/click")

    def tap_point(self, x: float, y: float) -> None:
        finger = {
            "type": "pointer",
            "id": "finger1",
            "parameters": {"pointerType": "touch"},
            "actions": [
                {"type": "pointerMove", "duration": 0, "x": int(round(x)), "y": int(round(y))},
                {"type": "pointerDown", "button": 0},
                {"type": "pause", "duration": 50},
                {"type": "pointerUp", "button": 0},
            ],
        }
        try:
            self._request("POST", "/session/{sid}/actions", {"actions": [finger]})
            return
        except WDAError as exc:
            if exc.status not in (404, 405, 501) or exc.code == "invalid session id":
                raise
        point = {"x": x, "y": y}
        try:
            self._request("POST", "/session/{sid}/wda/tap/0", point)
        except WDAError as exc:
            # Newer WDA releases renamed the route to /wda/tap.
            if exc.code != "unknown command":
                raise
            self._request("POST", "/session/{sid}/wda/tap", point)

    def scroll(self, direction: str = "down", window_size: tuple[float, float] | None = None) -> None:
        """Flick the screen with a W3C touch pointer, or drag on builds without ``/actions``."""
        if direction not in ("down", "up"):
            raise ValueError("direction must be 'down' or 'up'")
        width, height = window_size or self.window_size()
        x = int(width * 0.5)
        start, end = (0.78, 0.22) if direction == "down" else (0.22, 0.78)
        end_y = int(height * end)
        hold_y = end_y - 1 if direction == "down" else end_y + 1
        finger = {
            "type": "pointer",
            "id": "finger1",
            "parameters": {"pointerType": "touch"},
            "actions": [
                {"type": "pointerMove", "duration": 0, "x": x, "y": int(height * start)},
                {"type": "pointerDown", "button": 0},
                {"type": "pointerMove", "duration": 200, "x": x, "y": end_y},
                {"type": "pointerMove", "duration": 80, "x": x, "y": hold_y},
                {"type": "pointerUp", "button": 0},
            ],
        }
        try:
            self._request("POST", "/session/{sid}/actions", {"actions": [finger]})
            return
        except WDAError as exc:
            if exc.status not in (404, 405, 501) or exc.code == "invalid session id":
                raise
        start, end = (0.72, 0.28) if direction == "down" else (0.28, 0.72)
        self._request(
            "POST",
            "/session/{sid}/wda/dragfromtoforduration",
            {
                "fromX": width / 2,
                "fromY": height * start,
                "toX": width / 2,
                "toY": height * end,
                "duration": 0.25,
            },
        )

    def close(self) -> None:
        if self._owns_http:
            self._http.close()
