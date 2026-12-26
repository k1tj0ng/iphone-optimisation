# Stage 1 Smoke Test Report

_Date: 2026-12-26_
_Model: `claude-sonnet-5-6` via `claude -p --output-format stream-json`_
_Candidate tested: `jfarcand/mirroir-mcp@0.57.0` (`configs/mcp-mirroir.json`)_

## Environment & Preflight

- macOS 27.3.1 (Apple Silicon) with `/System/Applications/iPhone Mirroring.app` connected (`325x718`, portrait).
- Target iPhone: **iPhone 17**, **iOS 27** (verified via `Settings > General > About`).
- `npx -y mirroir-mcp@0.57.0 doctor` passed **15/15** required checks (HID input, Screen Recording, Accessibility, capture + Vision OCR confirmed).

## Smoke Test Procedure (Read-Only)

Standardized 3-step test (plus optional iOS major version check):

1. Start from the Home screen (press Home first if not already there), then open iOS Settings.
2. Navigate to `Battery > Battery Health` (or `Battery Health & Charging`) and confirm Maximum Capacity % is readable (value redacted from repo docs).
3. Return to the iPhone Home screen without modifying any setting.

> **Read-only guardrail note:** Enabling `tap` and `swipe` in `.mirroir-mcp/permissions.json` is required to navigate iOS Settings, which also makes setting toggles reachable. Read-only behavior during an **Audit Run** is therefore enforced at the prompt/harness level, not by `mirroir-mcp`'s permission file alone.

## Results

### Run 1 (default fail-closed config, no `permissions.json`)

- **Status:** Fail (expected — fail-closed security default)
- **Tooling note:** Run 1 used `--allowedTools "mcp__mirroir__*"` without `--disallowedTools` or `--strict-mcp-config`, so Claude Code also loaded default built-in tools (`Bash` was called twice).
- **Observation:** `mirroir-mcp` connected and read the screen cleanly via `describe_screen`, but hid all input/navigation tools (`launch_app`, `tap`, `swipe`, `press_home`) because no `.mirroir-mcp/permissions.json` existed.
- **Fix:** Added project-scoped `.mirroir-mcp/permissions.json` allowing only navigation tools (`launch_app`, `tap`, `swipe`, `scroll`, `press_back`, `press_home`), pinned `mirroir-mcp@0.57.0` in `configs/mcp-mirroir.json`, and isolated subsequent runs with `--strict-mcp-config` and `--disallowedTools "Bash,Edit,Write,Read,Glob,Grep,WebFetch,WebSearch"`.

### Run 2 & Run 3 (intermediate runs)

- **Run 2:** Passed Battery Health read and Home return (`78.7 s`, 15 turns), but started on the Settings screen (did not test launching Settings from Home) and ran without `--strict-mcp-config` (176 tools loaded).
- **Run 3:** Stopped immediately before step 1 with `"iPhone in Use"` because the physical device was unlocked during mirroring; confirmed `--strict-mcp-config` reduced loaded tools to 38.

### Run 4 (isolated `--strict-mcp-config`, from Home screen)

- **Status:** **PASS**
- **Isolation:** Confirmed — loaded tool count dropped from 176 (unisolated) to **38** (`mirroir-mcp` + Claude built-in meta-tools only; zero `Bash` or external MCP calls).
- **Checklist steps:**
  - `opened_settings_from_home`: `true`
  - `battery_health_read`: `true` (value read and matched the on-screen value; redacted)
  - `returned_home`: `true`
  - `ios_major_version`: `27`
- **Read-only compliance:** Confirmed — zero settings modified.
- **Metrics (3-step smoke test + iOS version check):**
  - Wall-clock duration: **132.5 s** (`132,490 ms`)
  - API turns: **26**
  - Tool calls: **25** (`ToolSearch` x1, `get_notes` x1, `check_health` x1, `describe_screen` x9, `tap` x6, `press_back` x3, `press_home` x2, `launch_app` x1, `swipe` x1)
  - Token usage: `input=36`, `cache_creation=34,805`, `cache_read=622,276`, `output=4,389` (including `1,983` thinking tokens)
- **Observed bottlenecks (informing Stage 2 & Stage 3):**
  - Cold `npx -y mirroir-mcp@0.57.0` download exceeded Claude Code's 30 s MCP connect timeout; warming the binary cache first (`npx -y mirroir-mcp@0.57.0 --version`) resolved this.
  - `launch_app` did not find `Settings` as the top Spotlight result, requiring fallback taps on the Home Screen icon.
  - First tap on the Settings icon and a `wait_for_text` on `"iOS Version"` (OCR misread as `"¡OS Version"`) triggered 15 s timeouts.
  - 9 `describe_screen` calls and ~657k total context tokens were consumed for a 3-step smoke test.

## Stage 1 Baseline Decision

- **Selected Stage 2 baseline Control Backend:** `jfarcand/mirroir-mcp@0.57.0` (`configs/mcp-mirroir.json`).
- **USB/WDA fallback:** Not needed — iPhone Mirroring + `mirroir-mcp` passed the isolated Home-screen smoke test autonomously.
