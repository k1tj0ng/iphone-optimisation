# Stage 3 Design: Custom Control Backend

Design checkpoint input, derived from the [Stage 2 baseline report](./stage2-baseline-report.md). Targets confirmed by the user on 2026-12-27.

## Architecture

```
claude -p  <--MCP stdio-->  Python (uv) MCP server  <--subprocess-->  Swift helper  <-->  iPhone Mirroring window
```

- **Swift helper** (compiled with `swiftc`): window discovery, ScreenCaptureKit/CGWindow capture, Apple Vision OCR with bounding boxes, `UISwitch` pixel-colour detection, HID/CGEvent input.
- **Python MCP server:** tool surface, settle detection, compound navigation, read-only enforcement, compact text formatting.

## Bottlenecks to decisions

| Stage 2 bottleneck | Decision |
|---|---|
| ~73% of run time outside LLM inference; 5-27 s per `describe_screen`, 3-5 s per `tap`/`swipe` | Native Swift capture, OCR and input with per-call latency targets |
| 42 separate observation calls per run | Observation-in-action |
| Screenshots to read toggle state | Toggle detection in pixels |
| 56-60 single-step navigation calls per run | Compound navigation primitives |
| Image tokens when vision is needed | Downscaled JPEG fallback |
| 50% valid-run rate | `open_settings()`, verified state change, explicit unavailable-device errors |
| Read-only enforced by prompt only | Server-side read-only mode |

### Observation-in-action (auto-snapshot)

Every action (`tap_text`, `scroll_until`, `navigate_path`, `press_back`) waits for the screen to settle (perceptual diff stable for about 350-500 ms, with a hard timeout) and returns a compact structured representation of OCR rows and toggle states inline. Standalone `describe_screen` and `screenshot` round-trips become the exception.

### Toggle state without vision tokens

The Swift helper looks for a `UISwitch` pill at the right edge of each OCR row and samples pixels (HSV/RGB, green vs. grey) next to the row's bounding box, returning `label: ON` or `label: OFF` as text. If the pill is missing or the colour is ambiguous it returns `UNKNOWN`, never a guess. Verify against both appearance modes, disabled switches, and rows with multi-line labels.

### Compound navigation primitives

| Tool | Purpose |
|---|---|
| `open_settings()` | Reach the Settings root from any state and confirm it by OCR, without relying on Spotlight ranking |
| `navigate_path(["Display & Brightness", "Auto-Lock"])` | Walk a path in one call, scrolling as needed; on failure, report the deepest screen reached |
| `read_screen(include_image=False)` | Structured OCR and toggle states |
| `scroll_and_collect(max_swipes=...)` | Merge and de-duplicate rows across a long list |

The aim is to cut about 100 tool calls to 35 or fewer, and about 40 API requests to 20 or fewer.

Each input action checks that the screen actually changed and reports a miss explicitly rather than returning a stale screen as success. An unavailable device (for example "iPhone in Use") is reported immediately as a distinct error.

### Downscaled JPEG fallback

Images are returned only on `include_image=True`, resized to about 390 px wide, JPEG quality 60.

### Safety and read-only mode

- The server starts read-only by default (`--read-only`, equivalently `ALLOW_MUTATIONS=0`); mutations need an explicit opt-in used only by an Apply Run.
- In read-only mode the server refuses input on anything it cannot classify as navigation: switch regions, selection options, sliders, and destructive labels. Navigation rows, back and scrolling are allowed. No raw coordinate-tap tool is exposed.
- This classification is heuristic, so the prompt-level read-only rules stay in place as a second layer.
- Apply Run is gated by user confirmation in the CLI, limited to the approved items, and followed by a verification read.
- Captured frames stay in memory or under gitignored `tmp/`.

## Stage 3 benchmark targets

Same harness, model, checklist, turn cap (120) and starting state as the baseline.

| Metric | Baseline mean | Target | Improvement |
|---|---:|---:|---|
| Wall-clock time (`duration_s`) | 417.6 s | <= 120 s | >= 70% faster |
| LLM API requests (`api_requests`) | 41.5 | <= 20 | >= 50% fewer |
| MCP tool calls | 102.5 | <= 35 | >= 65% fewer |
| Total context tokens | 1.73M | <= 500k | >= 70% fewer |
| Estimated cost | $0.519 | <= $0.18 | >= 65% cheaper |
| Verified checklist rate | 93.3% (14/15) | >= 93.3% (14/15 to 15/15) | no regression |
| `settings_modified` | `false` | `false` | required |
| Valid-run rate | 50% (2 of 4) | >= 90% | more reliable |

### Per-tool latency targets

| Operation | Baseline per call | Target per call |
|---|---:|---:|
| Capture + OCR + toggle detection | ~5-27 s (`describe_screen`) | <= 0.5 s |
| `tap` / `swipe` | ~3-5 s | <= 0.5 s |

These apply to single primitives; compound tools run several and are bounded by the wall-clock target. Measure the settle wait separately from capture and input.

Report performance metrics as the mean of valid runs, and the valid-run rate over all attempts (at least 10 are needed to judge the 90% target). Because the verified rate only shows that items were read, also check the custom backend's readings, toggle states in particular, against the phone by hand.

## Implementation breakdown

1. **Swift helper** (`custom_mcp/native/`): window bounds, capture, OCR, toggle detector, input; `build.sh`. Done when it returns bounds and OCR text from a live mirroring window and the toggle detector passes tests on synthetic fixtures.
2. **Python MCP server** (`custom_mcp/server.py`, `configs/mcp-custom.json`): settle detection, the tools above, read-only mode. Done when unit tests show mutating input is refused in read-only mode and the Stage 1 smoke test passes.
3. **A/B benchmark** (`benchmarks/custom-mcp.json`, `docs/benchmark-comparison.md`): run the harness, compare against the table above, and analyse any missed target.
4. **Apply Run** (`harness/run_apply.py`, `harness/prompts/apply_system.md`): propose changes from the latest Audit Run, apply only what the user approves, verify afterwards.
