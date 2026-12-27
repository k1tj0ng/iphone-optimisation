# Handoff: Fast Background Wi-Fi/USB WDA Control Backend

_Written: 2026-12-27 16:10 +11:00_
_Note to next agent: every claim below was true at the timestamp above, but local processes, git state, and device state may have moved on. Verify `git status`, `git branch`, open PRs (`gh pr list`), and `uv run python -m custom_mcp.wda.doctor` before acting._

## Goal

Achieve **0% macOS mouse/keyboard hijacking** and substantially lower **Audit Run** latency/token cost than both `mirroir-mcp@0.57.0` (`417.6 s`, `1.73M` context tokens, `$0.519`) and our Stage 3 Custom Mirroring backend (`333.8 s`, `709k` context tokens, `$0.270`), using a Wi-Fi-first WebDriverAgent (WDA) **Control Backend** with automatic USB fallback.

See [docs/wda-fast-background-plan.md](./wda-fast-background-plan.md) and [docs/adr/0001-wda-backend-for-background-control.md](./adr/0001-wda-backend-for-background-control.md).

## Verified State

- **Merged on `main`:** PR #1 (Stage 1), PR #2 (Stage 2), PR #3 (Stage 3 Custom Mirroring + Apply Run).
- **Active branch:** `feat/fast-background-backend` (pushed to origin, no PR opened yet).
- **Implemented & Opus 5.6 reviewed (401+ tests, latest WDA+native suites passing):**
  - `custom_mcp/wda/client.py`, `custom_mcp/wda/doctor.py`, `docs/wda-setup.md`
  - `custom_mcp/wda_server.py` (`inspect_paths` batch tool, `com.apple.Preferences` foreground guard, strict read-only allowlist, `--approved-items` required for mutations, `terminate_app` + `launch_app` clean Settings reset)
  - `configs/mcp-wda.json`
  - Hybrid observation in `WDAClient.snapshot_screen()`: WDA `GET /screenshot` (230 ms over Wi-Fi) -> Pillow 450 px resize (60 ms) -> local Swift `mirror_helper detect-toggles` (321 ms, including green/grey `UISwitch` + blue `✓` checkmark detection) = **~612 ms/screen** vs `12,556 ms` for WDA `GET /source`.
- **One-time Xcode / WDA device setup completed:**
  - Full Xcode 27.3 installed and selected via `xcode-select`.
  - Developer Mode enabled on iPhone 17 (iOS 27.3.1), Apple ID signed in, Developer App Certificate trusted on device.
  - `appium/WebDriverAgent` cloned into gitignored `tmp/WebDriverAgent`, built & signed once via `xcodebuild`.
  - `WDA_WIFI_URL` saved in gitignored `.env` (LAN IP redacted from repo); `wda.doctor` passed 4/4 over Wi-Fi (`25–132 ms`).
  - Background `xcodebuild` and `pymobiledevice3 usbmux forward` daemons were stopped cleanly before laptop sleep.
- **Live Wi-Fi WDA Audit Runs collected (0% Mac mouse/keyboard hijack confirmed):**
  - Earlier valid run (`runs/20261227T044435Z-mcp-wda`, pre-`terminate_app`): `695.1 s`, `57` API requests, `88` tool calls, `1.29M` tokens, `$0.378`, `14/15` verified (8 optimal / 6 suboptimal / 1 error).
  - Latest valid run (`benchmarks/custom-wda-run1.json`, `runs/20261227T045735Z-mcp-wda`): `707.5 s` (`123.8 s` API / `583.7 s` non-API), `59` API requests, `82` tool calls, `1.36M` tokens, `$0.412`, `12/15` verified, `settings_modified: false`.

## Key Findings & Remaining Bottlenecks

1. **0% Mac hijack achieved**, and `read_screen` is fast (`0.63–0.85 s/call`), **but WDA wall-clock (~700 s) is still slower than Custom Mirroring (334 s) and the `<= 90 s` target.**
2. **Root causes observed in `runs/20261227T045735Z-mcp-wda`:**
   - `inspect_paths` (199.9 s), `scroll_and_collect` (153.2 s), and `navigate_path` (133.4 s) dominate non-API time (~486 s) because WDA W3C `/actions` scroll still takes ~1.0–1.5 s/swipe + `0.6 s` capture + `0.25 s` `activeAppInfo` per tap, AND the model made **59 API requests / 82 tool calls** (including 30 `tap_text`, 19 `scroll_and_collect`, 11 `navigate_path`, 8 `open_settings`).
   - `App-Prefs:` URL deep links were tested live on iOS 27 and do not jump to Settings subpages (iOS ignores them).
   - `harness/prompts/audit_system.md` was kept identical across backends for fairness, so the agent didn't aggressively batch all Settings paths into 1–2 `inspect_paths` calls.

## Next Actions

1. **Restart WDA when resuming live testing** (remember: iPhone must be **unlocked** when starting WDA):
   - Launch `xcodebuild test-without-building` from `tmp/WebDriverAgent` (see `docs/wda-setup.md`), verify `uv run python -m custom_mcp.wda.doctor` passes over Wi-Fi (update `.env` if the iPhone's LAN IP changed after reconnecting).
2. **Decide with the user how to hit the speed target before finalizing PR #4:**
   - Profile `runs/20261227T045735Z-mcp-wda/raw.jsonl` to see why `inspect_paths` / `navigate_path` / `tap_text` triggered 59 API requests and 3 item errors, and optimize `wda_server.py` (e.g., cache `activeAppInfo` within a single `inspect_paths` call, eliminate redundant `open_settings` / `tap_text` retries, use `fast=True` Vision OCR during intermediate scroll searches, and consider a persistent `mirror_helper` daemon).
   - Run 2 clean valid Wi-Fi WDA Audit Runs (`benchmarks/custom-wda-run1.json` and `benchmarks/custom-wda-run2.json`).
3. **Close out PR #4:**
   - Update `docs/benchmark-comparison.md` with the 3-way table (`mirroir-mcp@0.57.0` vs Custom Mirroring vs Custom Wi-Fi WDA).
   - Run full `uv run pytest -q`, Claude Opus 5.6 final review (`AGENTS.md`), and Master Review, then push and open PR #4 (`feat/fast-background-backend` -> `main`).

## Helpful Skills

- `/build-and-verify` — follow `AGENTS.md` (Sonnet 5.6 builders, Opus 5.6 reviewer, Master Review).
- `/diagnosing-bugs` — if profiling `runs/20261227T045735Z-mcp-wda/raw.jsonl` to pinpoint WDA navigation/speed bottlenecks.
