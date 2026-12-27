"""MCP server for the WebDriverAgent Control Backend (stdio).

Observation and input go through native XCUIElement queries over WDA, so the Mac's
mouse and keyboard are never used. The server is read-only unless mutations are
enabled for named checklist items, and never exposes a raw coordinate-tap tool.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from custom_mcp.server import (
    ALERT_BUTTONS,
    AMBIGUOUS_LABELS,
    APP_LIST_PAGES,
    APPROVAL_GRANTS,
    BACK_TITLES,
    DESTRUCTIVE_KEYWORDS,
    DISMISS_LABELS,
    NAVIGATION_ALLOWLIST,
    NOT_BACK,
    PICKER_TITLES,
    PROTECTED_SWITCHES,
    ROOT_MARKERS,
    SIM_LABELS,
    SIM_PAGES,
    SIM_PICKER_PAGES,
    SWITCH_X,
)
from custom_mcp.wda.client import WDAClient, WDAError

if TYPE_CHECKING:
    from custom_mcp.wda.client import WDAElement

SETTINGS_BUNDLE_ID = "com.apple.Preferences"
SAME_ROW_PT = 18.0
STATUS_BAR_BOTTOM = 47.0
NAV_ZONE_BOTTOM = 140.0  # used only when no NavigationBar element is reported
SETTLE_S = 0.25
SCROLL_SETTLE_S = 0.06
RETRY_SETTLE_S = 0.35
MAX_LINE_CHARS = 90
MAX_SEGMENT_SCROLLS = 8
BOTTOM_BAR_TOP = 0.90  # fraction of the height covered by the search bar and Home indicator
SCREEN_SIMILARITY_THRESHOLD = 0.70

SWITCH = "XCUIElementTypeSwitch"
BUTTON = "XCUIElementTypeButton"
CELL = "XCUIElementTypeCell"
NAV_BAR = "XCUIElementTypeNavigationBar"
ICON = "XCUIElementTypeIcon"
ALERT_TYPES = frozenset((
    "XCUIElementTypeAlert", "XCUIElementTypeSheet", "XCUIElementTypePopover",
))
# Confirm a change on a follow-up prompt; refused in every mode, approved or not.
CONFIRM_LABELS = frozenset(("turn off", "disable", "continue", "confirm", "ok"))
CONFIRM_PREFIXES = ("turn off ", "disable ")
NOT_SETTINGS = (
    "REFUSED: foreground app is not Settings (com.apple.Preferences); no tap sent."
)
NOISE_TYPES = frozenset((
    "XCUIElementTypeApplication", "XCUIElementTypeWindow", "XCUIElementTypeScrollView",
    "XCUIElementTypeTable", "XCUIElementTypeCollectionView", "XCUIElementTypeStatusBar",
    "XCUIElementTypeScrollBar", "XCUIElementTypeKeyboard", "XCUIElementTypeKey",
))
# Tapping these changes a value even though they are not switches.
STATE_TYPES = frozenset((
    "XCUIElementTypeSlider", "XCUIElementTypeStepper", "XCUIElementTypeSegmentedControl",
    "XCUIElementTypePickerWheel", "XCUIElementTypeTextField", "XCUIElementTypeSecureTextField",
    "XCUIElementTypeSearchField", "XCUIElementTypeKey",
))
TARGET_PRIORITY = {SWITCH: 0, CELL: 1, BUTTON: 2}
TICKS = ("✓", "✔")


SIM_LINES = SIM_LABELS | {"travel"}
_ALLOWLIST_COMPACT = frozenset(label.replace(" ", "") for label in NAVIGATION_ALLOWLIST)
_PHONE_SIM_RE = re.compile(r"^\+\d[\d\s()-]{6,}$")


class Refused(ToolError):
    """Input blocked by the safety guard."""


# --- Screen model -----------------------------------------------------------

def _norm(text: str | None) -> str:
    text = " ".join((text or "").split()).replace("’", "'")
    return text.strip(" >›»<‹✓✔.,:;•·-–—").casefold()


def _text(el: WDAElement) -> str:
    return (el.label or el.name or "").strip()


def _label(el: WDAElement) -> str:
    return _norm(_text(el))


def _heads(el: WDAElement) -> list[str]:
    """The full label and, for "Title, value" cell labels, the title alone."""
    full = _label(el)
    head = _norm(_text(el).split(",")[0])
    return [full] if head == full else [full, head]


def _cx(el: WDAElement) -> float:
    return el.rect["x"] + el.rect["width"] / 2


def _cy(el: WDAElement) -> float:
    return el.rect["y"] + el.rect["height"] / 2


def _visible(elements: list[WDAElement]) -> list[WDAElement]:
    return [e for e in elements if e.visible]


def nav_bar_bottom(elements: list[WDAElement]) -> float:
    bars = [e for e in _visible(elements) if e.type == NAV_BAR]
    return max((e.rect["y"] + e.rect["height"] for e in bars), default=NAV_ZONE_BOTTOM)


def _is_tick(el: WDAElement) -> bool:
    return _norm(el.name) == "checkmark" or _norm(el.label) == "checkmark" or any(
        mark in f"{el.label or ''}{el.value or ''}" for mark in TICKS
    )


def is_ticked(elements: list[WDAElement]) -> bool:
    return any(_is_tick(e) for e in _visible(elements))


def find_back(elements: list[WDAElement], width: float) -> WDAElement | None:
    """The Back button of the top navigation bar, or None if not positively identified."""
    bars = [e for e in _visible(elements) if e.type == NAV_BAR]
    bottom = nav_bar_bottom(elements)
    top_left = [
        e for e in _visible(elements)
        if e.type == BUTTON and _cy(e) < bottom and _cx(e) < width * 0.35
    ]
    if any(_label(e) in NOT_BACK for e in top_left):
        return None
    for button in top_left:
        if button.name == "BackButton" or _norm(button.label) == "back":
            return button
    if not bars:
        return None
    return next((b for b in top_left if _label(b) in BACK_TITLES), None)


def page_titles(elements: list[WDAElement], width: float) -> set[str]:
    """Titles of the current page from the navigation bar, never the Back control."""
    bars = [e for e in _visible(elements) if e.type == NAV_BAR]
    back = find_back(elements, width)
    back_label = _label(back) if back else None
    titles = {_label(e) for e in bars}
    for el in _visible(elements):
        if el.type == "XCUIElementTypeStaticText" and any(
            bar.rect["y"] <= _cy(el) <= bar.rect["y"] + bar.rect["height"] for bar in bars
        ):
            titles.add(_label(el))
    if back_label != "back":
        titles.discard("back")
    return titles - {""}


def is_alert(elements: list[WDAElement]) -> bool:
    """Alert containers count even when WDA reports them invisible."""
    return any(e.type in ALERT_TYPES for e in elements) or any(
        e.type == BUTTON and _label(e) in ALERT_BUTTONS for e in _visible(elements)
    )


def _present(elements: list[WDAElement]) -> set[str]:
    return {head for e in _visible(elements) for head in _heads(e)}


def _is_app_page(elements: list[WDAElement]) -> bool:
    """Has a navigation bar and no Home screen icons."""
    types = {e.type for e in _visible(elements)}
    return NAV_BAR in types and ICON not in types


def is_settings_root(elements: list[WDAElement], width: float) -> bool:
    if not _is_app_page(elements) or find_back(elements, width):
        return False
    titles = page_titles(elements, width)
    if titles - {"settings"}:
        return False
    markers = sum(marker in _present(elements) for marker in ROOT_MARKERS)
    return markers >= (2 if "settings" in titles else 3)


def is_inside_settings(elements: list[WDAElement], width: float) -> bool:
    """Positive evidence of Settings: the root, a known page title, or a known Back button."""
    if not _is_app_page(elements):
        return False
    if is_settings_root(elements, width):
        return True
    known = NAVIGATION_ALLOWLIST - AMBIGUOUS_LABELS
    if page_titles(elements, width) & known:
        return True
    back = find_back(elements, width)
    if back and _label(back) in known | {"settings"}:
        return True
    return back is not None and len(_present(elements) & known) >= 2


def is_picker_page(elements: list[WDAElement], width: float) -> bool:
    titles = page_titles(elements, width)
    if titles & PICKER_TITLES:
        return True
    # The app list shares this title with its radio list; only the latter has no switches.
    return "background app refresh" in titles and not any(
        e.type == SWITCH for e in _visible(elements)
    )


def row_switch(elements: list[WDAElement], target: WDAElement) -> WDAElement | None:
    """The switch that target is, or shares a row with."""
    if target.type == SWITCH:
        return target
    top, bottom = target.rect["y"], target.rect["y"] + target.rect["height"]
    return next(
        (
            e for e in _visible(elements)
            if e.type == SWITCH
            and (abs(_cy(e) - _cy(target)) < SAME_ROW_PT or top <= _cy(e) <= bottom)
        ),
        None,
    )


def find_element(
    elements: list[WDAElement], query: str, min_y: float = 0.0
) -> WDAElement | None:
    """Best match for query: exact, then word-prefix substring, then fuzzy."""
    wanted = _norm(query)
    if not wanted:
        return None
    pool = sorted(
        (
            e for e in _visible(elements)
            if _text(e) and e.type not in NOISE_TYPES and e.type != NAV_BAR
            and e.type not in ALERT_TYPES and _cy(e) >= min_y
        ),
        key=lambda e: (TARGET_PRIORITY.get(e.type, 3), _cy(e)),
    )
    for el in pool:
        if wanted in _heads(el):
            return el
    prefix = re.compile(rf"^{re.escape(wanted)}(?:\b|$)")
    partial = [e for e in pool if any(prefix.match(h) for h in _heads(e))]
    if partial:
        return min(partial, key=lambda e: len(_text(e)))
    if len(wanted) >= 6:
        scored = [
            (difflib.SequenceMatcher(None, wanted, _heads(e)[-1]).ratio(), e)
            for e in pool
            if len(_heads(e)[-1]) <= len(wanted) * 2
        ]
        best = max(scored, key=lambda pair: pair[0], default=None)
        return best[1] if best and best[0] >= 0.85 else None
    return None


def _screen_tokens(elements: list[WDAElement], min_y: float = 0.0) -> set[str]:
    """Normalized body-row signatures for OCR-jitter-tolerant screen comparison."""
    body = [e for e in elements if _cy(e) >= min_y] if min_y > 0 else elements
    lines = format_wda_screen(body).splitlines()
    tokens = set()
    for line in lines:
        cleaned = re.sub(r"\s*\[TOGGLE:\s*\w+\]\s*", " ", line)
        normed = _norm(cleaned)
        if normed:
            tokens.add(normed)
    return tokens


def _screens_similar(
    before: list[WDAElement], after: list[WDAElement], width: float
) -> bool:
    """True when two snapshots show the same list position (ignoring nav-bar OCR jitter)."""
    if format_wda_screen(before) == format_wda_screen(after):
        return True
    a = _screen_tokens(before, nav_bar_bottom(before))
    b = _screen_tokens(after, nav_bar_bottom(after))
    if not a or not b:
        return a == b
    return len(a & b) / len(a | b) >= SCREEN_SIMILARITY_THRESHOLD


def format_wda_screen(elements: list[WDAElement]) -> str:
    """One compact line per visual row, with native toggle states."""
    kept = [
        e for e in _visible(elements)
        if e.type not in NOISE_TYPES and _cy(e) >= STATUS_BAR_BOTTOM
        and (_text(e) or e.toggle or _is_tick(e))
    ]
    rows: list[list[WDAElement]] = []
    for el in sorted(kept, key=_cy):
        if rows and abs(_cy(el) - _cy(rows[-1][0])) < SAME_ROW_PT:
            rows[-1].append(el)
        else:
            rows.append([el])

    lines = []
    for row in rows:
        parts: dict[str, str] = {}
        toggle, ticked = None, False
        for el in sorted(row, key=_cx):
            ticked = ticked or _is_tick(el)
            if el.type == SWITCH:
                toggle = el.toggle or toggle
            if _norm(el.label or el.name) == "checkmark":
                continue
            values = [_text(el)]
            if el.type != SWITCH and el.value and el.value not in ("0", "1"):
                values.append(str(el.value))
            for value in values:
                clean = " ".join(value.split()).strip(" ✓✔")
                if clean:
                    parts.setdefault(clean.casefold(), clean)
        # Drop a part already spelled out inside a "Title, value" label on the same row.
        covered = {
            piece.strip() for key in parts if "," in key for piece in key.split(",")
        }
        line = " | ".join(text for key, text in parts.items() if key not in covered)
        if len(line) > MAX_LINE_CHARS:
            line = line[:MAX_LINE_CHARS - 1] + "…"
        if toggle:
            line = f"{line} [TOGGLE: {toggle}]"
        if ticked:
            line = f"{line} ✓"
        if line.strip():
            lines.append(line.strip())
    return "\n".join(lines) or "(no text on screen)"


# --- Safety guard -----------------------------------------------------------

def check_not_destructive(elements: list[WDAElement], target: WDAElement) -> None:
    """Applies in every mode: confirmation labels, and anything destructive on the row."""
    for label in (_label(target), _norm(target.name)):
        if label in CONFIRM_LABELS or label.startswith(CONFIRM_PREFIXES):
            raise Refused(f"REFUSED: '{_text(target)}' confirms a change and is never tapped.")
    texts = [
        _norm(f"{e.label or ''} {e.name or ''} {e.value or ''}")
        for e in [target, *_visible(elements)]
        if e is target or (abs(_cy(e) - _cy(target)) < SAME_ROW_PT and e.type not in NOISE_TYPES)
    ]
    if any(keyword in text for text in texts for keyword in DESTRUCTIVE_KEYWORDS):
        raise Refused(f"REFUSED: '{_text(target)}' is destructive and is never tapped.")


def check_tap_allowed(
    elements: list[WDAElement], target: WDAElement, width: float, in_settings: bool = False
) -> None:
    """Raise Refused unless tapping target is positively known to be navigation.

    in_settings: WDA already reported Settings as the foreground app, so the screen
    contents need not prove it.
    """
    def refuse(why: str) -> None:
        raise Refused(f"REFUSED (read-only): '{_text(target)}' {why}; mutations are disabled.")

    if is_alert(elements):
        if _label(target) in DISMISS_LABELS:
            return
        refuse("is on an alert dialog")
    if target is find_back(elements, width):
        return
    if row_switch(elements, target):
        refuse("is a toggle switch")
    if target.type in STATE_TYPES:
        refuse("is a value control")
    if is_picker_page(elements, width):
        refuse("is on a picker screen")
    if _is_tick(target) or is_ticked(elements):
        refuse("is on a screen with a selected option")
    heads = _heads(target)
    if "wi-fi" in heads and is_settings_root(elements, width):
        return
    if any(head in SIM_LINES or _PHONE_SIM_RE.match(head) for head in heads):
        titles = page_titles(elements, width)
        if titles & SIM_PAGES and not titles & SIM_PICKER_PAGES:
            return
        refuse("is only navigation on the Mobile Service page")
    if page_titles(elements, width) & APP_LIST_PAGES and (
        in_settings or is_inside_settings(elements, width)
    ):
        if not any(k in head for head in heads for k in DESTRUCTIVE_KEYWORDS):
            return
    label = next(
        (
            head for head in heads
            if head in NAVIGATION_ALLOWLIST or head.replace(" ", "") in _ALLOWLIST_COMPACT
        ),
        None,
    )
    if label is None:
        refuse("is not a known navigation row")
    if not (in_settings or is_inside_settings(elements, width)):
        refuse("is not on a confirmed Settings screen")


def check_approved(
    elements: list[WDAElement], target: WDAElement, width: float, approved: frozenset[str],
    in_settings: bool = False,
) -> None:
    """Mutation mode: anything that is not navigation must belong to an approved item."""
    if is_alert(elements):
        if _label(target) in DISMISS_LABELS:
            return
        raise Refused(f"REFUSED: '{_text(target)}' is on an alert dialog; only Cancel is allowed.")
    try:
        check_tap_allowed(elements, target, width, in_settings)
        return
    except Refused:
        pass
    heads = _heads(target)
    if heads[0] in DISMISS_LABELS:
        return
    titles = page_titles(elements, width)
    back = find_back(elements, width)
    parent = _label(back) if back else None
    switch = row_switch(elements, target) is not None
    for item in approved:
        grant = APPROVAL_GRANTS[item]
        if any(head in grant["switches"] for head in heads):
            return
        on_page = bool(titles & grant["pages"])
        if on_page and grant["rows"] == "links" and not switch:
            return
        if on_page and grant["rows"] == "switches" and switch:
            if not any(head in PROTECTED_SWITCHES for head in heads):
                return
        if (on_page or parent in grant["parents"]) and grant["options"] and not switch:
            if any(grant["options"].fullmatch(head) for head in heads):
                return
    raise Refused(f"REFUSED: '{_text(target)}' is not covered by the approved items.")


# --- Navigation -------------------------------------------------------------

class WDANavigator:
    def __init__(
        self,
        client: WDAClient,
        read_only: bool = True,
        approved_items: frozenset[str] = frozenset(),
        sleep: Callable[[float], None] = time.sleep,
    ):
        unknown = set(approved_items) - set(APPROVAL_GRANTS)
        if unknown:
            raise ValueError(f"unknown approved items: {', '.join(sorted(unknown))}")
        if not read_only and not approved_items:
            raise ValueError("mutations require a non-empty approved items list")
        self.client = client
        self.read_only = read_only
        self.approved_items = frozenset(approved_items)
        self.sleep = sleep
        self._connected = False
        self._size: tuple[float, float] | None = None

    def connect(self) -> None:
        if not self._connected:
            self.client.connect()
            self._connected = True

    def size(self) -> tuple[float, float]:
        if self._size is None:
            self.connect()
            self._size = self.client.window_size()
        return self._size

    @property
    def width(self) -> float:
        return self.size()[0]

    def snapshot(self, fast: bool = False) -> list[WDAElement]:
        self.connect()
        if fast:
            try:
                return self.client.snapshot_screen(fast=True)
            except TypeError:
                pass
        return self.client.snapshot_screen()

    def _settle(self, delay: float = SETTLE_S, fast: bool = False) -> list[WDAElement]:
        self.sleep(delay)
        return self.snapshot(fast=fast)

    def _click(
        self, elements: list[WDAElement], target: WDAElement, fast: bool = False
    ) -> list[WDAElement]:
        """Guard, then send exactly one tap; a failed tap is never retried another way."""
        if self.client.active_app_bundle_id() != SETTINGS_BUNDLE_ID:
            raise Refused(NOT_SETTINGS)
        check_not_destructive(elements, target)
        if self.read_only:
            check_tap_allowed(elements, target, self.width, in_settings=True)
        else:
            # A switch flips from its pill, not from its label.
            if target is not find_back(elements, self.width):
                target = row_switch(elements, target) or target
            check_approved(elements, target, self.width, self.approved_items, in_settings=True)
        if target.element_id:
            self.client.click_element(target.element_id)
        else:
            width, height = self.size()
            x, y = _cx(target), _cy(target)
            if not (
                target.rect["width"] > 0 and target.rect["height"] > 0
                and 0 < x < width and STATUS_BAR_BOTTOM < y < height
            ):
                raise Refused(f"REFUSED: '{_text(target)}' has no tappable position.")
            if target.type == SWITCH:
                # On iOS 27, full-row native switch rects extend into the right-edge pill
                # column (> 0.8 * width); OCR switch rects wrap the left-aligned label text
                # (even for long labels like "Motion Calibration & Distance").
                right = target.rect["x"] + target.rect["width"]
                if right > width * 0.8 and target.rect["width"] > width * 0.5:
                    x = min(width - 10.0, right - 25.0)
                elif right <= width * 0.8:
                    x = width * SWITCH_X
            self.client.tap_point(x, y)
        return self._settle(SETTLE_S, fast=fast)

    def _scroll(self, direction: str, fast: bool = False) -> list[WDAElement]:
        self.client.scroll(direction, self.size())
        return self._settle(SCROLL_SETTLE_S, fast=fast)

    def _search(
        self, elements: list[WDAElement], query: str
    ) -> tuple[list[WDAElement], WDAElement | None]:
        """Scroll down up to MAX_SEGMENT_SCROLLS times looking for query, then back up."""
        downs = 0
        for direction in ("down", "up"):
            for _ in range(MAX_SEGMENT_SCROLLS if direction == "down" else downs + 2):
                found = find_element(elements, query, nav_bar_bottom(elements))
                if found:
                    return self._lift(elements, query, found)
                previous, elements = elements, self._scroll(direction, fast=True)
                if _screens_similar(previous, elements, self.width):
                    break
                if direction == "down":
                    downs += 1
        return elements, find_element(elements, query, nav_bar_bottom(elements))

    def _lift(
        self, elements: list[WDAElement], query: str, found: WDAElement
    ) -> tuple[list[WDAElement], WDAElement]:
        """Move a match out from under the bottom bar, where a tap would miss it."""
        if _cy(found) <= self.size()[1] * BOTTOM_BAR_TOP:
            return elements, found
        elements = self._scroll("down")
        lifted = find_element(elements, query, nav_bar_bottom(elements))
        if lifted:
            return elements, lifted
        elements = self._scroll("up")
        return elements, find_element(elements, query, nav_bar_bottom(elements)) or found

    def _back(self, elements: list[WDAElement], fast: bool = False) -> list[WDAElement] | None:
        button = find_back(elements, self.width)
        return self._click(elements, button, fast=fast) if button else None

    def settings_root(self) -> list[WDAElement]:
        self.connect()
        if self.client.active_app_bundle_id() == SETTINGS_BUNDLE_ID:
            elements = self.snapshot()
            if is_settings_root(elements, self.width):
                return elements
        # A fresh process opens at the top of the root, with no restored subpage.
        try:
            self.client.terminate_app(SETTINGS_BUNDLE_ID)
        except WDAError:
            pass
        self.client.launch_app(SETTINGS_BUNDLE_ID)
        elements = self._settle()
        # If terminating did not work, Settings may restore a subpage or a scrolled position.
        for _ in range(5):
            if is_settings_root(elements, self.width):
                return elements
            after = self._back(elements)
            if after is None:
                break
            elements = after
        for _ in range(5):
            if is_settings_root(elements, self.width):
                return elements
            previous, elements = elements, self._scroll("up", fast=True)
            if _screens_similar(previous, elements, self.width):
                break
        if is_settings_root(elements, self.width):
            return elements
        raise ToolError("ERROR: Settings root not confirmed\n" + format_wda_screen(elements))

    def _walk(
        self, elements: list[WDAElement], path: list[str], reached: list[str]
    ) -> tuple[list[WDAElement], str | None, str | None]:
        """Walk path, appending each opened page to reached.

        Returns the final screen, then the failed segment and reason (or None, None).
        Switches are read, never flipped: a switch ending the path counts as reached.
        """
        for index, segment in enumerate(path):
            elements, target = self._search(elements, segment)
            if target is None:
                return elements, segment, "not found"
            if row_switch(elements, target):
                if index == len(path) - 1:
                    break
                return elements, segment, "is a switch, not a page"
            is_last = index == len(path) - 1
            try:
                after = self._click(elements, target, fast=not is_last)
            except Refused as refusal:
                return elements, segment, str(refusal)
            if _screens_similar(elements, after, self.width):
                # A slow iOS push transition may still be animating; re-read once without re-tapping.
                after = self._settle(RETRY_SETTLE_S, fast=not is_last)
            changed = not _screens_similar(elements, after, self.width)
            elements = after
            if not changed:
                return elements, segment, "screen did not change after tap"
            reached.append(segment)
        return elements, None, None

    @staticmethod
    def _failure(reached: list[str], segment: str, reason: str, elements: list) -> str:
        return (
            f"REACHED: {' > '.join(reached) or '(none)'} | FAILED_AT: {segment}\n"
            f"Reason: {reason}\n{format_wda_screen(elements)}"
        )

    def navigate_path(self, path: list[str], from_root: bool = False) -> str:
        if not path:
            raise ToolError("ERROR: path must not be empty")
        elements = self.settings_root() if from_root else self.snapshot()
        reached: list[str] = []
        elements, segment, reason = self._walk(elements, path, reached)
        if segment is not None:
            return self._failure(reached, segment, reason, elements)
        return format_wda_screen(elements)

    def _return_to(
        self, elements: list[WDAElement], stack: list[str], depth: int
    ) -> list[WDAElement] | None:
        """Back out until depth pages of stack remain; None if that cannot be confirmed."""
        for _ in range(len(stack) - depth):
            after = self._back(elements, fast=True)
            if after is None:
                return None
            elements = after
        del stack[depth:]
        if depth == 0:
            return elements if is_settings_root(elements, self.width) else None
        return elements if _norm(stack[-1]) in page_titles(elements, self.width) else None

    def inspect_paths(self, paths: list[list[str]], return_home: bool = False) -> str:
        if not paths or not all(paths):
            raise ToolError("ERROR: paths must be a non-empty list of non-empty paths")
        sections = []
        elements: list[WDAElement] | None = None  # None: position unknown
        stack: list[str] = []
        for path in paths:
            header = f"=== PATH: {' > '.join(path)} ==="
            try:
                if elements is not None:
                    shared = 0
                    while (
                        shared < min(len(stack), len(path))
                        and _norm(stack[shared]) == _norm(path[shared])
                    ):
                        shared += 1
                    elements = self._return_to(elements, stack, shared)
                if elements is None:
                    stack = []
                    elements = self.settings_root()
                elements, segment, reason = self._walk(elements, path[len(stack):], stack)
                if segment is None:
                    body = format_wda_screen(elements)
                else:
                    body = self._failure(stack, segment, reason, elements)
            except (WDAError, ToolError) as error:
                segment = path[min(len(stack), len(path) - 1)]
                body = (
                    f"REACHED: {' > '.join(stack) or '(none)'} | FAILED_AT: {segment}\n"
                    f"Reason: {error}"
                )
                elements = None
            sections.append(f"{header}\n{body}")
        if return_home:
            try:
                self.connect()
                self.client.press_home()
            except WDAError as error:
                sections.append(f"HOME_FAILED: {error}")
        return "\n".join(sections)

    def _under_bar(self, elements: list[WDAElement], target: WDAElement) -> bool:
        """Covered by the top or bottom bar. Back and alert dismissal are exempt."""
        if target is find_back(elements, self.width):
            return False
        if is_alert(elements) and _label(target) in DISMISS_LABELS:
            return False
        bottom = self.size()[1] * BOTTOM_BAR_TOP
        return not nav_bar_bottom(elements) <= _cy(target) <= bottom

    def tap_text(self, text: str) -> str:
        elements = self.snapshot()
        target = find_element(elements, text)
        if not target:
            raise ToolError(f"ERROR: '{text}' not found on screen\n{format_wda_screen(elements)}")
        if self._under_bar(elements, target):
            # Prefer a match that is clear of the bars.
            clear = [e for e in elements if not self._under_bar(elements, e)]
            other = find_element(clear, text)
            if other is None:
                raise Refused(
                    f"REFUSED: '{_text(target)}' is under the navigation or bottom bar; "
                    "scroll it into view first."
                )
            target = other
        after = self._click(elements, target)
        note = ""
        if format_wda_screen(after) == format_wda_screen(elements):
            note = "WARNING: screen did not change after tap\n"
        return note + format_wda_screen(after)

    def press_back(self, steps: int = 1) -> str:
        elements = self.snapshot()
        note, taps = "", 0
        for _ in range(min(max(steps, 1), 5)):
            if is_settings_root(elements, self.width):
                note = "NOTE: already at Settings root\n"
                break
            after = self._back(elements)
            if after is None:
                message = "REFUSED: no Back button detected in the navigation bar; no tap sent."
                if not taps:
                    raise Refused(f"{message}\n{format_wda_screen(elements)}")
                note = f"NOTE: {message}\n"
                break
            taps += 1
            previous, elements = elements, after
            if format_wda_screen(previous) == format_wda_screen(elements):
                note = "WARNING: screen did not change after Back\n"
                break
        return note + format_wda_screen(elements)

    def press_home(self) -> str:
        self.connect()
        self.client.press_home()
        return "OK: Home pressed\n" + format_wda_screen(self._settle())

    def scroll_and_collect(
        self, direction: str = "down", max_swipes: int = 5, stop_at_text: str | None = None
    ) -> str:
        if direction not in ("down", "up"):
            raise ToolError("ERROR: direction must be 'down' or 'up'")
        elements = self.snapshot(fast=True)
        seen: dict[str, str] = {}
        seen_norm: set[str] = set()
        swipes = 0
        limit = min(max(max_swipes, 0), 20)
        stopped = False
        while True:
            lines = format_wda_screen(elements).split("\n")
            # Scrolling up reveals earlier rows, so new ones go in front.
            fresh = {line.casefold(): line for line in lines if line.casefold() not in seen}
            seen = {**fresh, **seen} if direction == "up" else {**seen, **fresh}
            body_norm = _screen_tokens(elements, nav_bar_bottom(elements))
            added_norm = body_norm - seen_norm
            seen_norm |= body_norm
            if stopped:
                break
            if stop_at_text and any(stop_at_text.casefold() in line.casefold() for line in lines):
                break
            if swipes >= limit or (swipes > 0 and not added_norm):
                break
            previous, elements = elements, self._scroll(direction, fast=True)
            swipes += 1
            if _screens_similar(previous, elements, self.width):
                stopped = True
        body = "\n".join(seen.values())
        return f"{body}\ntotal_unique_lines: {len(seen)}\nswipes_performed: {swipes}"


# --- MCP surface ------------------------------------------------------------

def build_server(
    client: WDAClient,
    read_only: bool = True,
    approved_items: frozenset[str] = frozenset(),
    sleep: Callable[[float], None] = time.sleep,
) -> MCPServer:
    server = MCPServer("iphone-wda")
    nav = WDANavigator(client, read_only, approved_items, sleep)

    def guarded(call: Callable[[], str]) -> str:
        try:
            return call()
        except WDAError as error:
            raise ToolError(f"ERROR: WDA: {error}") from error

    def tool(fn):
        server.add_tool(fn, structured_output=False)
        return fn

    @tool
    def status() -> str:
        """WDA transport, readiness, iOS version, latency and whether the server is read-only."""
        def call() -> str:
            data = client.status()
            keys = ("transport", "ready", "ios_version", "latency_ms")
            return json.dumps({
                **{key: data.get(key) for key in keys},
                "read_only": read_only,
                "zero_mac_hijack": True,
            })
        return guarded(call)

    @tool
    def read_screen() -> str:
        """Text rows and toggle states of the current screen."""
        return guarded(lambda: format_wda_screen(nav.snapshot()))

    @tool
    def open_settings() -> str:
        """Go to the iOS Settings root screen from any state."""
        return guarded(lambda: format_wda_screen(nav.settings_root()))

    @tool
    def navigate_path(path: list[str], from_root: bool = False) -> str:
        """Walk a Settings path in one call, e.g. ["Display & Brightness", "Auto-Lock"].

        Scrolls to find each segment. Set from_root to start at the Settings root.
        """
        return guarded(lambda: nav.navigate_path(path, from_root))

    @tool
    def inspect_paths(paths: list[list[str]], return_home: bool = False) -> str:
        """Read many Settings screens in one call. Prefer this over repeated navigate_path.

        Each path starts at the Settings root, e.g. [["Battery", "Battery Health"],
        ["Display & Brightness", "Auto-Lock"]]. Order paths that share a prefix together.
        """
        return guarded(lambda: nav.inspect_paths(paths, return_home))

    @tool
    def scroll_and_collect(
        direction: str = "down", max_swipes: int = 5, stop_at_text: str | None = None
    ) -> str:
        """Scroll a long list and return all unique lines with toggle states."""
        return guarded(lambda: nav.scroll_and_collect(direction, max_swipes, stop_at_text))

    @tool
    def tap_text(text: str) -> str:
        """Tap the row matching text and return the new screen."""
        return guarded(lambda: nav.tap_text(text))

    @tool
    def press_back(steps: int = 1) -> str:
        """Tap the navigation bar Back button 1-5 times; refuses if none is detected."""
        return guarded(lambda: nav.press_back(steps))

    @tool
    def press_home() -> str:
        """Go to the Home screen."""
        return guarded(nav.press_home)

    return server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="iPhone WDA Control Backend (MCP over stdio).")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--read-only", action="store_true", help="refuse state-changing taps (default)")
    mode.add_argument("--allow-mutations", action="store_true", help="permit approved changes")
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
    if allow and not approved:
        parser.error("mutations require a non-empty --approved-items (or APPROVED_ITEMS) list")
    build_server(WDAClient(), not allow, approved).run("stdio")


if __name__ == "__main__":
    main()
