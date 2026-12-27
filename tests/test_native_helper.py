"""Tests for the native Swift helper. Never sends input to a live device."""

from __future__ import annotations

import base64
import io
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="requires macOS with swiftc",
)

NATIVE = Path(__file__).resolve().parents[1] / "custom_mcp" / "native"

SCALE = 2
SIZE = (390, 844)
THEMES = {
    "light": {
        "page": (242, 242, 247),
        "card": (255, 255, 255),
        "text": (0, 0, 0),
        "secondary": (138, 138, 142),
        "off": (233, 233, 234),
        "on": (52, 199, 89),
    },
    "dark": {
        "page": (0, 0, 0),
        "card": (28, 28, 30),
        "text": (255, 255, 255),
        "secondary": (141, 141, 147),
        "off": (57, 57, 61),
        "on": (48, 209, 88),
    },
}
# (width, height, knob width, knob height) in points: classic and iOS 26 switches.
SWITCHES = {"classic": (51, 31, 27, 27), "wide": (64, 28, 39, 24)}

ROWS = [
    ("Background Refresh", "on"),
    ("Low Power Mode", "off"),
    ("Display Brightness", "chevron"),
    ("Auto-Lock", "value"),
    ("Wallpaper", "capsule"),
    ("Keyboard Feedback", "none"),
    ("Location Services", "on"),
    ("Raise to Wake", "off"),
]
EXPECTED = {label: {"on": "ON", "off": "OFF"}.get(kind) for label, kind in ROWS}


@pytest.fixture(scope="session")
def helper(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Builds into a temporary directory so tests never replace the installed binary."""
    binary = tmp_path_factory.mktemp("bin") / "mirror_helper"
    result = subprocess.run(
        [str(NATIVE / "build.sh"), str(binary)], capture_output=True, text=True, timeout=300
    )
    assert result.returncode == 0, result.stderr
    assert binary.is_file()
    return binary


def run(binary: Path, *args: str) -> tuple[int, dict]:
    result = subprocess.run(
        [str(binary), *args], capture_output=True, text=True, timeout=30
    )
    lines = result.stdout.strip().splitlines()
    assert len(lines) == 1, f"expected one JSON line: {result.stdout!r} {result.stderr!r}"
    return result.returncode, json.loads(lines[0])


def font(points: int) -> ImageFont.FreeTypeFont:
    for path in ("/System/Library/Fonts/SFNS.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        if Path(path).exists():
            return ImageFont.truetype(path, points * SCALE)
    return ImageFont.load_default(points * SCALE)


def settings_image(theme: str, style: str) -> Image.Image:
    colors = THEMES[theme]
    image = Image.new("RGB", (SIZE[0] * SCALE, SIZE[1] * SCALE), colors["page"])
    draw = ImageDraw.Draw(image)

    def rect(box, radius, fill):
        draw.rounded_rectangle([v * SCALE for v in box], radius * SCALE, fill=fill)

    top, row_height = 120, 52
    rect((16, top, 374, top + row_height * len(ROWS)), 20, colors["card"])
    for index, (label, kind) in enumerate(ROWS):
        mid = top + row_height * index + row_height / 2
        draw.text(
            (32 * SCALE, mid * SCALE), label, font=font(17), fill=colors["text"], anchor="lm"
        )
        if kind in ("on", "off"):
            width, height, knob_w, knob_h = SWITCHES[style]
            left, upper = 358 - width, mid - height / 2
            rect((left, upper, 358, upper + height), height / 2, colors[kind])
            inset = (height - knob_h) / 2
            knob_left = 358 - inset - knob_w if kind == "on" else left + inset
            rect(
                (knob_left, upper + inset, knob_left + knob_w, upper + inset + knob_h),
                knob_h / 2,
                (255, 255, 255),
            )
        elif kind == "chevron":
            draw.text(
                (356 * SCALE, mid * SCALE),
                ">",
                font=font(17),
                fill=colors["secondary"],
                anchor="rm",
            )
        elif kind == "value":
            draw.text(
                (356 * SCALE, mid * SCALE),
                "Never >",
                font=font(17),
                fill=colors["secondary"],
                anchor="rm",
            )
        elif kind == "capsule":
            # A grey pill without a knob must not read as an OFF switch.
            rect((300, mid - 15, 358, mid + 15), 15, colors["off"])
    return image


@pytest.mark.parametrize("style", sorted(SWITCHES))
@pytest.mark.parametrize("theme", sorted(THEMES))
def test_detect_toggles(helper: Path, tmp_path: Path, theme: str, style: str) -> None:
    path = tmp_path / f"{theme}-{style}.png"
    settings_image(theme, style).save(path)

    started = time.monotonic()
    code, data = run(helper, "detect-toggles", str(path))
    elapsed = time.monotonic() - started

    assert code == 0, data
    assert data["ok"] is True
    assert elapsed < 6.0, f"detect-toggles took {elapsed:.2f}s"
    assert (data["width"], data["height"]) == (780, 1688)
    assert re.fullmatch(r"[0-9a-f]{16}", data["image_hash"])
    assert data["unavailable_reason"] is None
    assert data["jpeg_base64"] is None

    found = {row["text"]: row["toggle"] for row in data["rows"] if row["text"] in EXPECTED}
    assert found == EXPECTED

    ys = [row["box"]["y"] for row in data["rows"]]
    assert ys == sorted(ys)
    for row in data["rows"]:
        assert all(0 <= row["box"][key] <= 1 for key in "xywh")


def test_image_hash_tracks_content(helper: Path, tmp_path: Path) -> None:
    hashes = []
    for name, theme in (("a", "light"), ("b", "light"), ("c", "dark")):
        path = tmp_path / f"{name}.png"
        settings_image(theme, "classic").save(path)
        hashes.append(run(helper, "detect-toggles", str(path))[1]["image_hash"])
    assert hashes[0] == hashes[1]
    assert hashes[0] != hashes[2]


def test_jpeg_output(helper: Path, tmp_path: Path) -> None:
    path = tmp_path / "screen.png"
    settings_image("light", "classic").save(path)
    code, data = run(
        helper, "detect-toggles", str(path), "--include-image", "--jpeg-width", "200"
    )
    assert code == 0, data
    with Image.open(io.BytesIO(base64.b64decode(data["jpeg_base64"]))) as jpeg:
        assert jpeg.format == "JPEG"
        assert jpeg.size == (200, 433)


def test_unavailable_reason(helper: Path, tmp_path: Path) -> None:
    image = Image.new("RGB", (780, 1688), (255, 255, 255))
    ImageDraw.Draw(image).text(
        (390, 800), "iPhone in Use", font=font(22), fill=(0, 0, 0), anchor="mm"
    )
    path = tmp_path / "in-use.png"
    image.save(path)
    code, data = run(helper, "detect-toggles", str(path))
    assert code == 0, data
    assert data["unavailable_reason"] == "iPhone in Use"


def text_screen(helper: Path, tmp_path: Path, lines: list[str]) -> dict:
    image = Image.new("RGB", (780, 1688), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(lines):
        draw.text(
            (390, 500 + index * 100), line, font=font(20), fill=(0, 0, 0), anchor="mm"
        )
    path = tmp_path / "text.png"
    image.save(path)
    code, data = run(helper, "detect-toggles", str(path))
    assert code == 0, data
    return data


def test_connection_paused_is_unavailable(helper: Path, tmp_path: Path) -> None:
    data = text_screen(helper, tmp_path, ["Connection Paused", "Resume"])
    assert data["unavailable_reason"] == "Connection Paused"


@pytest.mark.parametrize("sparse", [False, True])
def test_settings_text_is_not_unavailable(helper: Path, tmp_path: Path, sparse: bool) -> None:
    lines = ["Unlock iPhone with Watch", "Tap to reconnect to Wi-Fi"]
    if not sparse:
        lines += ["Face ID & Passcode", "General", "Battery", "Camera", "Privacy"]
    data = text_screen(helper, tmp_path, lines)
    assert set(lines[:2]) <= {row["text"] for row in data["rows"]}
    assert data["unavailable_reason"] is None


@pytest.mark.parametrize("style", sorted(SWITCHES))
def test_dimmed_light_switches(helper: Path, tmp_path: Path, style: str) -> None:
    image = settings_image("light", style)
    card = Image.new("RGB", image.size, THEMES["light"]["card"])
    # Fade only the switch column, as iOS does for a disabled control.
    column = (280 * SCALE, 120 * SCALE, 362 * SCALE, (120 + 52 * len(ROWS)) * SCALE)
    image.paste(Image.blend(card, image, 0.5).crop(column), column[:2])
    path = tmp_path / "dimmed.png"
    image.save(path)
    code, data = run(helper, "detect-toggles", str(path))
    assert code == 0, data

    found = {row["text"]: row["toggle"] for row in data["rows"] if row["text"] in EXPECTED}
    assert set(found) == set(EXPECTED)
    for label, kind in ROWS:
        if kind in ("on", "off"):
            assert found[label] in (kind.upper(), "UNKNOWN"), (label, found[label])
    for label, kind in ROWS:
        if kind in ("chevron", "value", "none"):
            assert found[label] is None, (label, found[label])


@pytest.mark.parametrize("fast", [False, True])
@pytest.mark.parametrize("theme", sorted(THEMES))
def test_picker_checkmark(helper: Path, tmp_path: Path, theme: str, fast: bool) -> None:
    colors = THEMES[theme]
    accent = {"light": (0, 122, 255), "dark": (10, 132, 255)}[theme]
    image = Image.new("RGB", (SIZE[0] * SCALE, SIZE[1] * SCALE), colors["page"])
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        [v * SCALE for v in (16, 120, 374, 224)], 20 * SCALE, fill=colors["card"]
    )
    for label, mid in (("30 Seconds", 146), ("5 Minutes", 198)):
        draw.text(
            (32 * SCALE, mid * SCALE), label, font=font(17), fill=colors["text"], anchor="lm"
        )
    tick = [(340, 146), (345, 152), (355, 139)]
    draw.line([(x * SCALE, y * SCALE) for x, y in tick], fill=accent, width=2 * SCALE)
    path = tmp_path / "picker.png"
    image.save(path)

    code, data = run(helper, "detect-toggles", str(path), *(["--fast"] if fast else []))
    assert code == 0, data
    found = {row["text"]: (row["checkmark"], row["toggle"]) for row in data["rows"]}
    assert found["30 Seconds"] == (True, None)
    assert found["5 Minutes"] == (False, None)
    assert all(isinstance(row["checkmark"], bool) for row in data["rows"])


def test_status(helper: Path) -> None:
    code, data = run(helper, "status")
    assert code == 0, data
    assert data["ok"] is True
    assert isinstance(data["running"], bool)
    assert isinstance(data["frontmost"], bool)
    if data["running"]:
        assert isinstance(data["window_id"], int)
        assert set(data["bounds"]) == {"x", "y", "width", "height"}
    else:
        assert data["window_id"] is None
        assert data["bounds"] is None


# Only argument errors here: each is rejected before any input could be posted.
@pytest.mark.parametrize(
    "args",
    [
        (),
        ("bogus",),
        ("detect-toggles", "/nonexistent.png"),
        ("capture", "--jpeg-width"),
        ("tap", "0.5"),
        ("tap", "1.5", "0.5"),
        ("tap", "nan", "0.5"),
        ("swipe", "0.1", "0.2", "0.3"),
        ("key", "enter"),
    ],
)
def test_errors_are_json(helper: Path, args: tuple[str, ...]) -> None:
    code, data = run(helper, *args)
    assert code != 0
    assert data["ok"] is False
    assert data["error"]
