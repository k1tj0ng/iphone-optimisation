"""MCP server for the custom Control Backend (stdio).

Screen capture, OCR and input are delegated to the Swift `mirror_helper` CLI.
The server is read-only unless mutations are explicitly enabled, and never
exposes a raw coordinate-tap tool.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ImageContent, TextContent

HELPER_PATH = Path(__file__).resolve().parent / "native" / "bin" / "mirror_helper"

SAME_LINE = 0.018
TOGGLE_NEIGHBOUR = 0.03
NAV_BAR_BOTTOM = 0.18
BACK_ZONE_BOTTOM = 0.20
ICON_OFFSET = 0.045
HOME_INDICATOR_TOP = 0.90
SWIPE_SETTLE_S = 0.35
TAP_SETTLE_S = 0.45

# Read-only mode taps only these (plus detected Back controls). Everything else is refused.
NAVIGATION_ALLOWLIST = frozenset((
    "settings", "battery", "battery health", "battery health & charging",
    "view all battery usage", "power mode", "charging", "display & brightness",
    "auto-lock", "always on", "always on display", "accessibility",
    "display & text size", "general", "background app refresh", "apps", "mail",
    "mail accounts", "fetch new data", "cellular", "mobile", "mobile service",
    "cellular data options", "mobile data options", "mobile data", "voice & data",
    "privacy & security", "location services", "system services",
    "sounds & haptics", "keyboard feedback", "notifications", "about", "back",
    "vpn & device management", "vpn", "dns", "data mode", "mobile data network",
    "cellular data network", "network selection", "icloud", "private relay",
))
BACK_TITLES = frozenset((
    "back", "settings", "battery", "general", "accessibility", "display & brightness",
    "privacy & security", "location services", "sounds & haptics", "cellular",
    "mobile", "mobile service", "apps", "mail", "mail accounts",
    "vpn & device management", "vpn", "dns", "icloud",
))
# Labels that double as Home screen app names, so they never prove we are in Settings.
AMBIGUOUS_LABELS = frozenset(("settings", "mail", "back"))
# SIM lines, tappable only under one of these page headers.
SIM_LABELS = frozenset(("primary", "personal", "sim", "esim", "sims"))
SIM_PAGES = frozenset(("cellular", "mobile", "mobile service", "sims"))
# Pages that list SIM lines as choices rather than as links.
SIM_PICKER_PAGES = frozenset(("default voice line", "cellular data", "mobile data"))
# Pages whose non-switch rows are per-app navigation links.
APP_LIST_PAGES = frozenset(("apps",))
NOT_BACK = frozenset(("edit", "cancel", "done"))
ALERT_BUTTONS = frozenset(("cancel", "ok", "confirm", "erase", "delete", "allow", "don't allow"))
PICKER_TITLES = frozenset(("auto-lock", "voice & data", "fetch new data"))
# Text that means the screen is inside an app rather than on the Home screen.
APP_MARKERS = frozenset(("edit", "cancel", "done", "ok", "inbox", "mailboxes", "compose"))
DESTRUCTIVE_KEYWORDS = (
    "delete", "erase", "reset", "sign out", "log out", "transfer", "shut down",
    "clear history", "remove", "unpair", "stop sharing",
)
SWITCH_X = 0.855
DISMISS_LABELS = frozenset(("cancel", "not now"))


def _grant(switches=(), pages=(), options=None, parents=(), rows=None) -> dict:
    """What one approved checklist item may tap.

    switches: row labels allowed on any page. options: a regex over the row label, allowed
    when the page title is in pages or the Back label is in parents. rows: "links" allows
    any non-switch row on pages, "switches" allows any switch there.
    """
    return {"switches": frozenset(switches), "pages": frozenset(pages), "rows": rows,
            "parents": frozenset(parents), "options": options and re.compile(options)}


APPROVAL_GRANTS = {
    "battery_health": _grant(),
    "battery_usage_by_app": _grant(),
    "auto_brightness": _grant(("auto-brightness",)),
    "auto_lock": _grant(pages=("auto-lock",), options=r"never|\d+ (seconds?|minutes?)"),
    "always_on_display": _grant(("always on display", "always on")),
    "true_tone": _grant(("true tone",)),
    "background_app_refresh": _grant(
        pages=("background app refresh",), options=r"off|wi-fi( & (cellular|mobile) data)?"
    ),
    "mail_fetch": _grant(
        pages=("fetch new data",), parents=("fetch new data",), rows="links",
        options=r"push|fetch|manual|manually|automatically|hourly|every \d+ minutes",
    ),
    "5g_mode": _grant(pages=("voice & data",), options=r"5g on|5g auto|5g standalone|lte|4g"),
    "location_services": _grant(
        ("location services",), pages=("location services",), parents=("location services",),
        rows="links", options=r"never|ask next time or when i share|while using the app",
    ),
    "system_services_location": _grant(pages=("system services",), rows="switches"),
    "system_haptics": _grant(("system haptics",)),
    "keyboard_haptics": _grant(("haptic",)),
    "notification_app_count": _grant(
        ("allow notifications",), pages=("notifications",), rows="links"
    ),
    "power_mode": _grant(("adaptive power", "adaptive power mode", "low power mode")),
}
# Never granted by a page-wide rule.
PROTECTED_SWITCHES = frozenset(("find my iphone", "emergency calls & sos"))
ROOT_MARKERS = (
    "general", "battery", "display & brightness", "wi-fi", "bluetooth", "accessibility",
    "notifications", "sounds & haptics", "privacy & security", "apps", "cellular",
    "mobile service", "focus", "screen time",
)


class MirrorError(ToolError):
    """The helper failed or the iPhone cannot be used."""


class DeviceUnavailable(MirrorError):
    """iPhone Mirroring reports the device cannot be used."""


class Refused(ToolError):
    """Input blocked by read-only mode."""


class MirrorController:
    """Subprocess wrapper around `mirror_helper`; runner, sleep and clock are injectable."""

    def __init__(
        self,
        helper_path: Path | str = HELPER_PATH,
        runner: Callable = subprocess.run,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        timeout_s: float = 30.0,
    ):
        self.helper_path = str(helper_path)
        self.runner = runner
        self.sleep = sleep
        self.clock = clock
        self.timeout_s = timeout_s

    def _run(self, *args: str) -> dict:
        command = args[0]
        try:
            result = self.runner(
                [self.helper_path, *args], capture_output=True, text=True, timeout=self.timeout_s
            )
        except FileNotFoundError as error:
            raise MirrorError("ERROR: mirror_helper not found; build custom_mcp/native first") from error
        except subprocess.TimeoutExpired as error:
            raise MirrorError(f"ERROR: mirror_helper {command} timed out") from error
        except OSError as error:
            raise MirrorError(f"ERROR: mirror_helper {command} could not run: {error.strerror}") from error
        try:
            data = json.loads(result.stdout)
        except (TypeError, ValueError) as error:
            raise MirrorError(
                f"ERROR: mirror_helper {command} returned no JSON (exit {result.returncode})"
            ) from error
        if not isinstance(data, dict):
            raise MirrorError(f"ERROR: mirror_helper {command} returned unexpected JSON")
        reason = data.get("unavailable_reason")
        if reason:
            raise DeviceUnavailable(f"ERROR: iPhone unavailable: {reason}")
        if not data.get("ok") or result.returncode != 0:
            detail = data.get("error") or f"exit {result.returncode}"
            raise MirrorError(f"ERROR: mirror_helper {command} failed: {detail}")
        return data

    def status(self) -> dict:
        return self._run("status")

    def capture(self, fast: bool = False, include_image: bool = False) -> dict:
        args = ["capture"]
        if fast:
            args.append("--fast")
        if include_image:
            args += ["--include-image", "--jpeg-width", "390", "--jpeg-quality", "60"]
        return self._run(*args)

    def tap(self, x: float, y: float) -> dict:
        return self._run("tap", f"{x:.4f}", f"{y:.4f}")

    def swipe(self, x1: float, y1: float, x2: float, y2: float, duration_ms: int = 250) -> dict:
        return self._run(
            "swipe", f"{x1:.4f}", f"{y1:.4f}", f"{x2:.4f}", f"{y2:.4f}",
            "--duration-ms", str(duration_ms),
        )

    def key(self, name: str) -> dict:
        return self._run("key", name)

    def wait_for_settle(
        self, prev_hash: str | None = None, settle_delay_s: float = 0.35, max_wait_s: float = 1.2
    ) -> dict:
        """Wait for the input to land, then take one accurate capture.

        A second capture is taken only if the screen still matches prev_hash.
        """
        self.sleep(settle_delay_s)
        capture = self.capture()
        if prev_hash is None or capture.get("image_hash") != prev_hash:
            return capture
        self.sleep(min(0.35, max(max_wait_s - settle_delay_s, 0.0)))
        return self.capture()


# --- Screen model -----------------------------------------------------------

def _cx(row: dict) -> float:
    return row["box"]["x"] + row["box"]["w"] / 2


def _cy(row: dict) -> float:
    return row["box"]["y"] + row["box"]["h"] / 2


def _norm(text: str) -> str:
    """Casefold and drop the chevrons and checkmarks OCR picks up around labels."""
    return " ".join(text.split()).strip(" >›»✓✔").casefold()


def group_rows(rows: list[dict]) -> list[list[dict]]:
    lines: list[list[dict]] = []
    for row in sorted(rows, key=_cy):
        if lines and abs(_cy(row) - _cy(lines[-1][0])) < SAME_LINE:
            lines[-1].append(row)
        else:
            lines.append([row])
    return [sorted(line, key=_cx) for line in lines]


def screen_lines(capture: dict) -> list[str]:
    lines = []
    for line in group_rows(capture.get("rows") or []):
        text = " | ".join(row["text"] for row in line)
        for row in line:
            if row.get("toggle"):
                text += f" [TOGGLE: {row['toggle']}]"
        lines.append(text)
    return lines


def format_screen(capture: dict) -> str:
    return "\n".join(screen_lines(capture)) or "(no text on screen)"


def screen_changed(before: dict, after: dict) -> bool:
    """The helper's image_hash is a coarse 8x8 average, so OCR rows count too."""
    def signature(capture: dict) -> tuple:
        rows = [r for r in capture.get("rows") or [] if _cy(r) >= 0.05]  # skip the status bar clock
        return capture.get("image_hash"), screen_lines({"rows": rows})

    return signature(before) != signature(after)


def find_row(capture: dict, query: str, min_y: float = 0.0) -> dict | None:
    """Best match for query: exact, then word-prefix substring, then fuzzy."""
    wanted = _norm(query)
    if not wanted:
        return None
    rows = sorted((r for r in capture.get("rows") or [] if _cy(r) >= min_y), key=_cy)
    for row in rows:
        if _norm(row["text"]) == wanted:
            return row
    pattern = re.compile(rf"(?<!\w){re.escape(wanted)}")
    partial = [row for row in rows if pattern.search(_norm(row["text"]))]
    if partial:
        return min(partial, key=lambda row: len(row["text"]))
    scored = [(difflib.SequenceMatcher(None, wanted, _norm(row["text"])).ratio(), row) for row in rows]
    best = max(scored, key=lambda pair: pair[0], default=None)
    return best[1] if best and best[0] >= 0.85 else None


def _label(row: dict) -> str:
    """_norm plus surrounding punctuation and Back chevrons removed."""
    return _norm(row["text"]).strip(" .,:;<‹")


def is_chevron_back(row: dict) -> bool:
    """An unambiguous Back control: chevron or "Back" at the top left."""
    return (
        _cy(row) < BACK_ZONE_BOTTOM
        and _cx(row) < 0.35
        and (row["text"].strip().startswith(("<", "‹")) or _norm(row["text"]) == "back")
    )


def find_back_row(capture: dict) -> dict | None:
    """The top-left Back control, or None if it cannot be positively identified."""
    top_left = [
        r for r in capture.get("rows") or [] if _cy(r) < BACK_ZONE_BOTTOM and _cx(r) < 0.35
    ]
    if any(_label(r) in NOT_BACK for r in top_left):
        return None
    return next(
        (r for r in top_left if is_chevron_back(r)),
        next((r for r in top_left if _label(r) in BACK_TITLES), None),
    )


def is_settings_root(capture: dict) -> bool:
    rows = capture.get("rows") or []
    if any(is_chevron_back(row) for row in rows):
        return False
    titled = any(_norm(row["text"]) == "settings" and _cy(row) < 0.25 for row in rows)
    present = {_norm(row["text"]) for row in rows}
    # A scrolled root has no title, so enough section rows identify it on their own.
    return sum(marker in present for marker in ROOT_MARKERS) >= (2 if titled else 3)


def looks_like_settings_subpage(capture: dict) -> bool:
    rows = capture.get("rows") or []
    if any(is_chevron_back(row) or row.get("toggle") for row in rows):
        return True
    has_icon = any(_norm(row["text"]) == "settings" and _cy(row) >= NAV_BAR_BOTTOM for row in rows)
    present = {_norm(row["text"]) for row in rows}
    return not has_icon and sum(marker in present for marker in ROOT_MARKERS) >= 2


def is_alert(capture: dict) -> bool:
    return any(_label(r).replace("’", "'") in ALERT_BUTTONS for r in capture.get("rows") or [])


def is_picker_page(capture: dict) -> bool:
    rows = capture.get("rows") or []
    titles = {_label(r) for r in rows if _cy(r) < BACK_ZONE_BOTTOM and not is_chevron_back(r)}
    if titles & PICKER_TITLES:
        return True
    # The app list shares this title with its radio list; only the latter has no switches.
    return "background app refresh" in titles and not any(r.get("toggle") for r in rows)


def is_inside_settings(capture: dict) -> bool:
    """Positive evidence of Settings: the root, a known page header, or two section rows."""
    if is_settings_root(capture):
        return True
    rows = capture.get("rows") or []
    known = NAVIGATION_ALLOWLIST - AMBIGUOUS_LABELS
    # "< Settings" is a Back control, unlike a bare "Settings" near the top of some other screen.
    if any(
        _cy(r) < BACK_ZONE_BOTTOM
        and (_label(r) in known or (_label(r) == "settings" and is_chevron_back(r)))
        for r in rows
    ):
        return True
    return len({_label(r) for r in rows} & known) >= 2


def page_titles(capture: dict, row: dict) -> set[str]:
    """Header labels of the current page, never the Back control."""
    back = find_back_row(capture)
    return {
        _label(r) for r in capture.get("rows") or []
        if _cy(r) < BACK_ZONE_BOTTOM and r is not row and not r.get("toggle")
        and not is_chevron_back(r) and r is not back
    }


def check_not_destructive(row: dict) -> None:
    """Applies in every mode."""
    if any(keyword in _label(row) for keyword in DESTRUCTIVE_KEYWORDS):
        raise Refused(f"REFUSED: '{row['text']}' is destructive and is never tapped.")


def check_approved(capture: dict, row: dict, approved: frozenset[str]) -> None:
    """Mutation mode: anything that is not navigation must belong to an approved item."""
    try:
        check_tap_allowed(capture, row)
        return
    except Refused:
        pass
    label = _label(row)
    if label in DISMISS_LABELS:
        return
    titles = page_titles(capture, row)
    back = find_back_row(capture)
    parent = _label(back) if back else None
    for item in approved:
        grant = APPROVAL_GRANTS[item]
        if label in grant["switches"]:
            return
        on_page = bool(titles & grant["pages"])
        if on_page and grant["rows"] == "links" and not row.get("toggle"):
            return
        if on_page and grant["rows"] == "switches" and row.get("toggle"):
            if label not in PROTECTED_SWITCHES:
                return
        if (on_page or parent in grant["parents"]) and grant["options"]:
            if grant["options"].fullmatch(label):
                return
    raise Refused(f"REFUSED: '{row['text']}' is not covered by the approved items.")


def check_tap_allowed(capture: dict, row: dict) -> None:
    """Raise Refused unless tapping row is positively known to be navigation."""
    def refuse(why: str) -> None:
        raise Refused(f"REFUSED (read-only): '{row['text']}' {why}; mutations are disabled.")

    if is_alert(capture):
        refuse("is on an alert dialog")
    # Back goes first: a switch scrolled behind the translucent nav bar is not this row.
    if is_chevron_back(row) or (row == find_back_row(capture) and not row.get("toggle")):
        return
    if any(
        other.get("toggle") and abs(_cy(other) - _cy(row)) < TOGGLE_NEIGHBOUR
        for other in [row, *(capture.get("rows") or [])]
    ):
        refuse("is a toggle switch")
    if is_picker_page(capture):
        refuse("is on a picker screen")
    label = _label(row)
    if "✓" in row["text"] or "✔" in row["text"]:
        refuse("is a selected option")
    if label == "wi-fi" and is_settings_root(capture):
        return
    if label in SIM_LABELS:
        titles = page_titles(capture, row)
        ticked = any(mark in r["text"] for r in capture.get("rows") or [] for mark in "✓✔")
        if titles & SIM_PAGES and not titles & SIM_PICKER_PAGES and not ticked:
            return
        refuse("is only navigation on the Mobile Service page")
    if page_titles(capture, row) & APP_LIST_PAGES and is_inside_settings(capture):
        ticked = any(mark in r["text"] for r in capture.get("rows") or [] for mark in "✓✔")
        if not ticked and not any(k in label for k in DESTRUCTIVE_KEYWORDS):
            return
    if label not in NAVIGATION_ALLOWLIST:
        refuse("is not a known navigation row")
    if label != "settings" and not is_inside_settings(capture):
        refuse("is not on a confirmed Settings screen")


def looks_like_home(capture: dict) -> bool:
    """False if anything on screen suggests an app, a dialog or an edit mode."""
    for row in capture.get("rows") or []:
        label = _label(row)
        if (
            row.get("toggle") in ("ON", "OFF")
            or is_chevron_back(row)
            or row["text"].rstrip().endswith((">", "›"))
            or label in APP_MARKERS
            or any(keyword in label for keyword in DESTRUCTIVE_KEYWORDS)
        ):
            return False
    return not is_alert(capture)


def icon_area_is_clear(capture: dict, icon: dict) -> bool:
    """No other text where the icon above this label would be tapped."""
    left, right = _cx(icon) - 0.09, _cx(icon) + 0.09
    top, bottom = _cy(icon) - 0.08, icon["box"]["y"]
    return not any(
        row is not icon
        and row["box"]["x"] < right and row["box"]["x"] + row["box"]["w"] > left
        and row["box"]["y"] < bottom and row["box"]["y"] + row["box"]["h"] > top
        for row in capture.get("rows") or []
    )


# --- Navigation -------------------------------------------------------------

class Navigator:
    def __init__(
        self,
        controller: MirrorController,
        read_only: bool = True,
        approved_items: frozenset[str] = frozenset(),
    ):
        unknown = set(approved_items) - set(APPROVAL_GRANTS)
        if unknown:
            raise ValueError(f"unknown approved items: {', '.join(sorted(unknown))}")
        self.controller = controller
        self.read_only = read_only
        self.approved_items = frozenset(approved_items)

    def _settle(self, prev: dict, delay: float = TAP_SETTLE_S) -> dict:
        return self.controller.wait_for_settle(prev.get("image_hash"), delay)

    def _tap_row(self, capture: dict, row: dict, y_offset: float = 0.0) -> dict:
        check_not_destructive(row)
        if self.read_only:
            check_tap_allowed(capture, row)
        elif self.approved_items:
            check_approved(capture, row, self.approved_items)
        x = _cx(row)
        # A switch flips from its pill at the right edge, not from its label.
        if not self.read_only and row.get("toggle") in ("ON", "OFF") and not is_chevron_back(row):
            x = SWITCH_X
        self.controller.tap(x, max(_cy(row) - y_offset, 0.0))
        return self._settle(capture)

    def _key(self, name: str, capture: dict) -> dict:
        self.controller.key(name)
        return self._settle(capture)

    def _scroll(self, capture: dict, direction: str) -> dict:
        if direction == "down":
            self.controller.swipe(0.5, 0.75, 0.5, 0.3)
        else:
            self.controller.swipe(0.5, 0.3, 0.5, 0.75)
        return self._settle(capture, SWIPE_SETTLE_S)

    def _back(self, capture: dict) -> dict | None:
        """Tap a positively identified Back control; None (no input) otherwise."""
        row = find_back_row(capture)
        return self._tap_row(capture, row) if row else None

    def _open_icon(self, capture: dict) -> dict | None:
        """Tap the Settings icon on a confirmed Home screen; None if it is not there."""
        if not looks_like_home(capture):
            raise Refused(
                "REFUSED: screen is not confirmed as the Home screen; no tap sent.\n"
                + format_screen(capture)
            )
        icon = find_settings_icon(capture)
        if not icon:
            return None
        if not icon_area_is_clear(capture, icon):
            raise Refused(
                "REFUSED: other text sits where the Settings icon should be; no tap sent.\n"
                + format_screen(capture)
            )
        return self._tap_row(capture, icon, ICON_OFFSET)

    def _scroll_to(self, capture: dict, query: str) -> tuple[dict, dict | None]:
        """Find query below the nav bar and keep it clear of the Home indicator."""
        capture, row = self._search(capture, query)
        if row and _cy(row) > HOME_INDICATOR_TOP:
            self.controller.swipe(0.5, 0.72, 0.5, 0.45)
            capture = self._settle(capture, SWIPE_SETTLE_S)
            row = find_row(capture, query, NAV_BAR_BOTTOM)
        return capture, row

    def _search(self, capture: dict, query: str) -> tuple[dict, dict | None]:
        """Scroll down up to 5 times looking for query, then back up."""
        downs = 0
        for direction, limit in (("down", 5), ("up", None)):
            for _ in range(limit if limit is not None else downs + 2):
                row = find_row(capture, query, NAV_BAR_BOTTOM)
                if row:
                    return capture, row
                previous = capture
                capture = self._scroll(capture, direction)
                if not screen_changed(previous, capture):
                    break
                if direction == "down":
                    downs += 1
        return capture, find_row(capture, query, NAV_BAR_BOTTOM)

    def settings_root(self) -> dict:
        capture = self.controller.capture()
        if is_settings_root(capture):
            return capture

        if looks_like_settings_subpage(capture):
            for _ in range(4):
                after = self._back(capture)
                if after is None:
                    break
                previous, capture = capture, after
                if is_settings_root(capture):
                    return capture
                if not screen_changed(previous, capture):
                    break

        capture = self._key("home", capture)
        opened = self._open_icon(capture)
        if opened is None:
            capture = self._key("spotlight", capture)
            opened = self._open_icon(capture)
        if opened is None:
            raise MirrorError("ERROR: Settings icon not found\n" + format_screen(capture))
        capture = opened

        # Settings may restore a subpage or a scrolled position.
        for _ in range(4):
            if is_settings_root(capture):
                return capture
            after = self._back(capture)
            if after is None:
                break
            previous, capture = capture, after
            if not screen_changed(previous, capture):
                break
        for _ in range(4):
            if is_settings_root(capture):
                return capture
            previous, capture = capture, self._scroll(capture, "up")
            if not screen_changed(previous, capture):
                break
        if is_settings_root(capture):
            return capture
        raise MirrorError("ERROR: Settings root not confirmed\n" + format_screen(capture))

    def navigate_path(self, path: list[str], from_root: bool = False) -> str:
        if not path:
            raise ToolError("ERROR: path must not be empty")
        capture = self.settings_root() if from_root else self.controller.capture()
        reached: list[str] = []
        for segment in path:
            capture, row = self._scroll_to(capture, segment)
            reason = "not found"
            if row:
                try:
                    after = self._tap_row(capture, row)
                except Refused as refusal:
                    reason = str(refusal)
                else:
                    changed = screen_changed(capture, after)
                    capture = after
                    if changed:
                        reached.append(segment)
                        continue
                    reason = "screen did not change after tap"
            return (
                f"REACHED: {' > '.join(reached) or '(none)'} | FAILED_AT: {segment}\n"
                f"Reason: {reason}\n{format_screen(capture)}"
            )
        return format_screen(capture)

    def tap_text(self, text: str) -> str:
        capture = self.controller.capture()
        row = find_row(capture, text)
        if not row:
            raise ToolError(f"ERROR: '{text}' not found on screen\n{format_screen(capture)}")
        after = self._tap_row(capture, row)
        note = ""
        if not screen_changed(capture, after):
            note = "WARNING: screen did not change after tap\n"
        return note + format_screen(after)

    def press_back(self, steps: int = 1) -> str:
        capture = self.controller.capture()
        note, taps = "", 0
        for _ in range(min(max(steps, 1), 5)):
            if is_settings_root(capture):
                note = "NOTE: already at Settings root\n"
                break
            after = self._back(capture)
            if after is None:
                message = "REFUSED: no Back button detected at the top left; no tap sent."
                if not taps:
                    raise Refused(f"{message}\n{format_screen(capture)}")
                note = f"NOTE: {message}\n"
                break
            taps += 1
            previous, capture = capture, after
            if not screen_changed(previous, capture):
                note = "WARNING: screen did not change after Back\n"
                break
        return note + format_screen(capture)

    def press_home(self) -> str:
        return format_screen(self._key("home", self.controller.capture()))

    def scroll_and_collect(
        self, direction: str = "down", max_swipes: int = 5, stop_at_text: str | None = None
    ) -> str:
        if direction not in ("down", "up"):
            raise ToolError("ERROR: direction must be 'down' or 'up'")
        capture = self.controller.capture()
        seen: dict[str, str] = {}
        swipes = 0
        limit = min(max(max_swipes, 0), 20)
        while True:
            lines = screen_lines(capture)
            # Scrolling up reveals earlier rows, so new ones go in front.
            fresh = {line.casefold(): line for line in lines if line.casefold() not in seen}
            seen = {**fresh, **seen} if direction == "up" else {**seen, **fresh}
            if stop_at_text and any(stop_at_text.casefold() in line.casefold() for line in lines):
                break
            if swipes >= limit:
                break
            previous, capture = capture, self._scroll(capture, direction)
            swipes += 1
            if not screen_changed(previous, capture):
                break
        body = "\n".join(seen.values())
        return f"{body}\ntotal_unique_lines: {len(seen)}\nswipes_performed: {swipes}"


def find_settings_icon(capture: dict) -> dict | None:
    return next(
        (
            row for row in capture.get("rows") or []
            if _norm(row["text"]) == "settings" and _cy(row) >= NAV_BAR_BOTTOM
        ),
        None,
    )


# --- MCP surface ------------------------------------------------------------

def build_server(
    controller: MirrorController,
    read_only: bool = True,
    approved_items: frozenset[str] = frozenset(),
) -> MCPServer:
    server = MCPServer("iphone-custom")
    nav = Navigator(controller, read_only, approved_items)

    def tool(fn):
        server.add_tool(fn, structured_output=False)
        return fn

    @tool
    def status() -> str:
        """iPhone Mirroring window state and whether the server is read-only."""
        data = controller.status()
        keys = ("running", "window_id", "bounds", "frontmost")
        return json.dumps({**{key: data.get(key) for key in keys}, "read_only": read_only})

    @tool
    def read_screen(include_image: bool = False) -> str | list:
        """OCR text and toggle states of the current screen; image only if include_image."""
        capture = controller.capture(include_image=include_image)
        text = format_screen(capture)
        if not include_image:
            return text
        if not capture.get("jpeg_base64"):
            return text + "\n(image unavailable)"
        return [
            TextContent(type="text", text=text),
            ImageContent(type="image", data=capture["jpeg_base64"], mime_type="image/jpeg"),
        ]

    @tool
    def open_settings() -> str:
        """Go to the iOS Settings root screen from any state."""
        return format_screen(nav.settings_root())

    @tool
    def navigate_path(path: list[str], from_root: bool = False) -> str:
        """Walk a Settings path in one call, e.g. ["Display & Brightness", "Auto-Lock"].

        Scrolls to find each segment. Set from_root to start at the Settings root.
        """
        return nav.navigate_path(path, from_root)

    @tool
    def tap_text(text: str) -> str:
        """Tap the row matching text and return the new screen."""
        return nav.tap_text(text)

    @tool
    def press_back(steps: int = 1) -> str:
        """Tap the top-left Back button 1-5 times; refuses if none is detected."""
        return nav.press_back(steps)

    @tool
    def press_home() -> str:
        """Go to the Home screen."""
        return nav.press_home()

    @tool
    def scroll_and_collect(
        direction: str = "down", max_swipes: int = 5, stop_at_text: str | None = None
    ) -> str:
        """Scroll a long list and return all unique lines with toggle states."""
        return nav.scroll_and_collect(direction, max_swipes, stop_at_text)

    return server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="iPhone Mirroring Control Backend (MCP over stdio).")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--read-only", action="store_true", help="refuse state-changing taps (default)")
    mode.add_argument("--allow-mutations", action="store_true", help="permit state-changing taps")
    parser.add_argument(
        "--approved-items",
        help="comma-separated checklist ids that mutation mode may change (or APPROVED_ITEMS)",
    )
    args = parser.parse_args(argv)
    listed = args.approved_items
    if listed is None:
        listed = os.environ.get("APPROVED_ITEMS", "")
    approved = frozenset(item.strip() for item in listed.split(",") if item.strip())
    if approved - set(APPROVAL_GRANTS):
        parser.error(f"unknown approved items: {', '.join(sorted(approved - set(APPROVAL_GRANTS)))}")
    allow = args.allow_mutations or (not args.read_only and os.environ.get("ALLOW_MUTATIONS") == "1")
    build_server(MirrorController(), not allow, approved).run("stdio")


if __name__ == "__main__":
    main()
