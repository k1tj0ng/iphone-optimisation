"""Preflight check for the WDA Control Backend.

    uv run python -m custom_mcp.wda.doctor [--json]

Output carries no Apple IDs, UDIDs or IP addresses.
"""

from __future__ import annotations

import argparse
import importlib
import json
import subprocess
import sys

from custom_mcp.wda.client import WDAClient

SETUP_DOC = "docs/wda-setup.md"


def _run(command: list[str]) -> str | None:
    """Stdout of ``command``, or ``None`` if it is missing, fails or hangs."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def _check(name: str, ok: bool, detail: str, hint: str) -> dict:
    return {"name": name, "ok": ok, "detail": detail, "hint": None if ok else hint}


def check_xcode() -> dict:
    output = _run(["xcodebuild", "-version"])
    lines = (output or "").splitlines()
    version = lines[0].strip() if lines else ""
    return _check(
        "xcode",
        version.startswith("Xcode"),
        version if version.startswith("Xcode") else "full Xcode not found",
        f"Install Xcode from the Mac App Store and select it with xcode-select ({SETUP_DOC} step 1).",
    )


def check_pymobiledevice3() -> dict:
    try:
        importlib.import_module("pymobiledevice3")
        ok = True
    except ImportError:
        ok = False
    return _check(
        "pymobiledevice3",
        ok,
        "importable" if ok else "not importable",
        "Run `uv sync`.",
    )


def check_signing() -> dict:
    output = _run(["security", "find-identity", "-v", "-p", "codesigning"])
    # Identity lines contain the Apple ID and team ID: count them, never print them.
    count = sum(
        1
        for line in (output or "").splitlines()
        if "Apple Development" in line or "iPhone Developer" in line
    )
    return _check(
        "signing_identity",
        count > 0,
        "keychain could not be queried" if output is None else f"{count} identities",
        f"Sign in to Xcode with your Apple ID and set a Team on WebDriverAgentRunner ({SETUP_DOC} step 3).",
    )


def check_endpoint(client: WDAClient | None = None) -> dict:
    owned = client is None
    client = client or WDAClient(timeout_s=5.0)
    try:
        for transport, url in (("wifi", client.wifi_url), ("usb", client.usb_url)):
            result = client.probe(url) if url else None
            if result is not None:
                detail = f"transport={transport}, /status {result['latency_ms']:.0f} ms"
                if not result["ready"]:
                    detail += ", not ready"
                check = _check("wda_endpoint", result["ready"], detail, f"Restart WDA ({SETUP_DOC} step 3).")
                return {**check, "transport": transport, "latency_ms": result["latency_ms"]}
        wifi = "Wi-Fi unreachable" if client.wifi_url else "Wi-Fi not configured"
    finally:
        if owned:
            client.close()
    check = _check(
        "wda_endpoint",
        False,
        f"transport=none ({wifi}, USB localhost unreachable)",
        "Start WDA on the iPhone, then set WDA_WIFI_URL in .env or forward the USB port "
        f"({SETUP_DOC} steps 3-4).",
    )
    return {**check, "transport": "none", "latency_ms": None}


def run_checks(client: WDAClient | None = None) -> dict:
    checks = [check_xcode(), check_pymobiledevice3(), check_signing(), check_endpoint(client)]
    return {"ok": checks[-1]["ok"], "checks": checks}


def format_report(report: dict) -> str:
    lines = []
    for check in report["checks"]:
        lines.append(f"[{'PASS' if check['ok'] else 'FAIL'}] {check['name']}: {check['detail']}")
        if check["hint"]:
            lines.append(f"       next: {check['hint']}")
    lines.append("WDA is reachable." if report["ok"] else f"WDA is not ready; see {SETUP_DOC}.")
    return "\n".join(lines)


def main(argv: list[str] | None = None, client: WDAClient | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m custom_mcp.wda.doctor", description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    report = run_checks(client)
    print(json.dumps(report, indent=2) if args.json else format_report(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
