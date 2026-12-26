# MCP Survey: iPhone Mirroring Control Backends

_Researched 2026-12-26. All repos control a physical iPhone through macOS iPhone Mirroring (macOS 15 Sequoia+, iOS 18+, no Xcode or USB required)._

---

## Comparison Table

| Field | [jfarcand/mirroir-mcp](https://github.com/jfarcand/mirroir-mcp) | [nickatnight96/iphone-mirror-mcp](https://github.com/nickatnight96/iphone-mirror-mcp) | [orshih6/iphone-mirror-mcp](https://github.com/orshih6/iphone-mirror-mcp) | [kae-builds/iphone-mirror-mcp](https://github.com/kae-builds/iphone-mirror-mcp) | [caic99/iphone-mirroring-mcp](https://github.com/caic99/iphone-mirroring-mcp) |
|---|---|---|---|---|---|
| **Stars** | 613 | 9 | 3 | 6 | 2 |
| **Last commit** | 2026-12-20 | unknown (~Dec 2026) | unknown | unknown | unknown |
| **Commits (total)** | ~980 | 27 | 7 | 5 | 5 |
| **Language / runtime** | Rust + Swift | Swift 6 | Swift 6 (Apple Silicon only) | TypeScript / Node.js | Swift |
| **License** | Apache-2.0 | MIT | MIT | MIT | MIT |
| **Observation method** | OCR by default; vision model optional; ScreenCaptureKit | Screenshots + Apple Vision OCR + template matching (`find_image`) | Apple Vision OCR (accurate or fast mode); 320 px JPEG q50 screenshots | Raw screenshot only (no OCR found in README) | ScreenCaptureKit + Apple Vision OCR; screenshot added only when screen has very little text |
| **Input injection** | HID (confirmed by commit subjects; exact stack not documented publicly) | CGEvent (explicitly stated; trackpad gestures not synthesisable) | Real HID events when window is frontmost; `CGEventPostToPid` tested and found ineffective | CGEvent for mouse; clipboard paste for text; JXA/Swift inline helpers | Real HID events; brief focus steal ~0.3–0.5 s, then restores cursor + previous app |
| **Tools (total)** | 47 | 63 | 17 | 13 | 15 |
| **Tools exposed by default** | 15 read-only (rest gated behind `permissions.json`) | 15 in "read" mode; "input" and "full" modes add more | 17 (all tools) | 13 (all tools) | 15 (all tools) |
| **Selected tool names** | `run_steps`, `generate_skill`, `save_note`, `switch_target`, + 43 others; full list in `docs/tools.md` | `screenshot`, `annotated_screenshot`, `read_screen`, `find_text`, `find_image`, `tap`, `double_tap`, `long_press`, `swipe`, `drag`, `type_text`, `paste_text`, `batch`, `home`, `open_url`, `xcode_build`, `xcode_test`, … | `status`, `screenshot`, `read_screen`, `find_text`, `tap`, `tap_text`, `swipe`, `scroll`, `type_text`, `press_key`, `home`, `app_switcher`, `spotlight`, `open_app`, `wait_for_text`, `long_press`, `launch` | `launch`, `status`, `screenshot`, `tap`, `swipe`, `scroll`, `type_text`, `clear_text`, `press_key`, `home`, `app_switcher`, `spotlight`, `open_app` | `screenshot`, `screenshot_text`, `tap_text`, `tap`, `long_press`, `scroll`, `swipe`, `drag`, `type_text`, `press_key`, `home`, `app_switcher`, `spotlight`, `launch_app`, `status` |
| **macOS permissions** | macOS 15+, iPhone Mirroring paired (Screen Recording + Accessibility assumed; not explicitly listed in README) | Accessibility + Screen Recording | Screen Recording + Accessibility | Accessibility (terminal app) | Screen Recording + Accessibility |
| **Token-efficiency claims** | None explicit; 15-tool default limits tool-call surface | None | "~3x cheaper than image"; OCR text instead of screenshots; unchanged-screen detection returns nothing | None; raw screenshot only = maximum image tokens | "~3x cheaper than image"; adds image only when screen has minimal text; works with text-only models |
| **Notable extras** | Skills system (markdown recipes), compiled replay (no model needed), live VNC/browser viewer, relay beta (relay.mirroir.dev) | Xcode build/test/install automation, `xcresult` attachments, `batch` multi-action tool, simulator support | Single binary (CLI + MCP); background mode borrows then restores focus | AppleScript / JXA utilities | `readonly` env flag blocks all mutations; `status` diagnostic tool |
| **Concern / risk** | Rust runtime adds install complexity vs. pure Swift/Node; full tool list not in README | 63 tools but many are Xcode/simulator (beyond project scope); 9 stars | Apple Silicon only; 3 stars / 7 commits = unproven | No OCR = raw screenshots = higher image token cost; 6 stars | 2 stars / 5 commits = very new; focus-steal delay may cause timing issues |

---

## Notes on Input Injection

iPhone Mirroring blocks the standard `CGEventPost` path that most macOS automation uses. The community has converged on two approaches:

- **Real HID events** (kernel-level): bypasses the CGEvent layer; reliable but requires the iPhone Mirroring window to be frontmost or briefly activated. Used by mirroir-mcp, orshih6, and caic99.
- **CGEvent via Accessibility**: requires the terminal app to hold the Accessibility permission; works for many taps and key presses but fails for multi-finger trackpad gestures. Used by nickatnight96 and kae-builds.

For the smoke test (tap → navigate → read text), both approaches should work for simple taps and key presses.

---

## Recommendation

### Primary smoke-test candidate: `jfarcand/mirroir-mcp`

**Why:** 613 stars vs. single-digits for all alternatives, ~980 commits, last updated 2026-12-20 — this is by an order of magnitude the most battle-tested and actively maintained iPhone Mirroring MCP. Its 15 read-only tools default maps cleanly to Audit Run constraints. The HID injection path is confirmed working by recent fix commits. The Rust + Swift runtime is an extra install step (`cargo install` or pre-built binary) but is straightforward on Apple Silicon.

**Smoke-test fit:** `screenshot`, `tap`, `swipe`, `home`, and an OCR-based read tool (available behind the default 15) cover the full three-step test: open Settings → Battery Health & Charging → read Maximum Capacity → Home.

### Secondary smoke-test candidate: `nickatnight96/iphone-mirror-mcp`

**Why:** Most complete alternative with confirmed CGEvent injection. The "read" mode (15 tools) matches the Audit Run scope exactly and excludes Xcode tools. `find_image` and `batch` are potentially useful for the benchmark but neither is required for the smoke test. 9 stars and 27 commits suggest it has seen real use, unlike the 2–3 star options.

**Smoke-test fit:** `screenshot`, `read_screen`, `tap`, `home` and `open_url` / `launch_app` cover the three-step test. `wait_for_text` is a useful reliability hedge.

### If neither passes the smoke test

Trigger the USB/WDA fallback decision per the plan (evaluate `mobile-mcp` or `iphone-mcp`). Do **not** invest further in orshih6, kae-builds, or caic99 at this stage — their star counts and commit depths are too low to trust as the baseline for a benchmarked comparison.

---

## Repos considered but excluded

| Repo | Reason excluded |
|---|---|
| [dkdotdev/mirrorbridge](https://github.com/dkdotdev/mirrorbridge) | HTTP 404 — repo appears deleted or made private |
| [jfarcand/iphone-mirroir-mcp](https://github.com/jfarcand/iphone-mirroir-mcp) | Earlier fork/prototype by same author; superseded by mirroir-mcp |
| [conansherry/mirroir-mcp](https://github.com/conansherry/mirroir-mcp) | Fork of mirroir-mcp; no independent development |
| [Entertech/mirroir-mcp](https://github.com/Entertech/mirroir-mcp) | Fork of mirroir-mcp; no independent development |
| [yev-yev-yev/iphone-mcp](https://github.com/yev-yev-yev/iphone-mcp) | Duplicate of Byteheadz-Team/iphone-mcp; no stars |
| [danieldecena/iphone-mirroring-mcp](https://github.com/danieldecena/iphone-mirroring-mcp) | No distinguishing data found; not fetched |
