# A/B/C Benchmark: `mirroir-mcp@0.57.0` vs Custom Mirroring vs Custom WDA Control Backend

Three **Control Backends** were benchmarked on the same iPhone 17 (iOS 27), the same 15-item **Battery Checklist** (`checklist/battery-v1.yaml` v1.1.0), and the same model (`claude-sonnet-5-6`) under full harness isolation (0 hooks, 0 non-MCP tools, 0 non-builtin plugins):

- **Custom Mirroring (`configs/mcp-custom.json`, 8 tools):** ~20% faster and 48% cheaper than `mirroir-mcp@0.57.0`, at the same 14/15 verified rate, but still requires macOS iPhone Mirroring foreground focus (100% Mac mouse/keyboard hijack).
- **Custom WDA (`configs/mcp-wda.json`, 9 tools):** achieves **0% Mac mouse/keyboard hijack** (runs completely in the background over Wi-Fi or USB fallback) while cutting context tokens by **69%** vs `mirroir-mcp` (**-24%** vs Custom Mirroring), cutting cost by **54%** vs `mirroir-mcp` (**-11%** vs Custom Mirroring), and reaching a **96.7%** verified rate (15/15 on Run 1, 14/15 on Run 2). Run 2 (with nav-bar OCR jitter bounce fix) finished in `389.5 s`, `427k` tokens, `$0.216`, `24` API requests, `32` tool calls.

Each backend has two valid **Audit Runs**, so treat the means as indicative.

Aggregate metrics only. Sources: [`baseline-mirroir-run1.json`](../benchmarks/baseline-mirroir-run1.json), [`baseline-mirroir-run2.json`](../benchmarks/baseline-mirroir-run2.json), [`custom-mcp-run1.json`](../benchmarks/custom-mcp-run1.json), [`custom-mcp-run2.json`](../benchmarks/custom-mcp-run2.json), [`custom-wda-run1.json`](../benchmarks/custom-wda-run1.json), [`custom-wda-run2.json`](../benchmarks/custom-wda-run2.json). Image counts and run-attempt history come from the gitignored local transcripts and run summaries.

## Experimental setup

| Parameter | All three backends |
|---|---|
| Device | iPhone 17, iOS 27 |
| Host | macOS 27.3.1 (iPhone Mirroring for mirroir/Custom; WebDriverAgent over Wi-Fi/USB for WDA) |
| Model | `claude-sonnet-5-6` |
| Battery Checklist | `checklist/battery-v1.yaml` v1.1.0, 15 items |
| Turn cap / timeout | `--max-turns 120 --timeout-seconds 900` |
| Isolation | 0 hooks, 0 non-MCP tools, 0 non-builtin plugins |
| `settings_modified` | `false` in all six runs |

The variable under test is the Control Backend: `configs/mcp-mirroir.json` (20 tools) vs `configs/mcp-custom.json` (8 tools) vs `configs/mcp-wda.json` (9 tools). `settings_modified` is the agent's own report.

## 3-Way Summary (Means of 2 Valid Runs)

| Metric | `mirroir-mcp@0.57.0` | Custom Mirroring | Custom WDA | WDA vs `mirroir` | WDA vs Custom Mirroring |
|---|---:|---:|---:|---:|---:|
| `duration_s` | 417.6 s | 333.8 s | 418.8 s (Run 2: 389.5 s) | +0.3% (-6.7% Run 2) | +25.5% (+16.7% Run 2) |
| `duration_api_s` | 113.9 s | 80.3 s | 66.4 s (Run 2: 64.0 s) | **-41.7%** | **-17.3%** |
| `non_api_duration_s` | 303.6 s | 253.5 s | 352.4 s (Run 2: 325.5 s) | +16.1% | +39.0% |
| `api_requests` | 41.5 | 37.0 | **28.5** (Run 2: **24**) | **-31.3%** | **-23.0%** |
| `tool_calls_total` | 102.5 | 50.5 | **39.5** (Run 2: **32**) | **-61.5%** | **-21.8%** |
| `total_context_tokens` | 1,729,569 | 708,560 | **536,616** (Run 2: **426,857**) | **-69.0%** | **-24.3%** (-39.8% Run 2) |
| `output_tokens` | 13,946 | 8,854 | **8,227** (Run 2: **7,996**) | **-41.0%** | **-7.1%** |
| `total_cost_usd` | $0.519 | $0.270 | **$0.239** (Run 2: **$0.216**) | **-53.9%** | **-11.5%** (-20.0% Run 2) |
| `verified_rate` | 93.3% (14/15) | 93.3% (14/15) | **96.7% (14.5/15)** | **+3.3 pp** | **+3.3 pp** |
| Images sent to LLM | 28.5 | 6.0 | **0** | **-100%** | **-100%** |
| Mac mouse/keyboard hijack | 100% | 100% | **0%** | **eliminated** | **eliminated** |

### Custom WDA Per-Run Breakdown

| Metric | WDA Run 1 (`6d04929`) | WDA Run 2 (`4fc6866`, bounce-fixed) | WDA Mean |
|---|---:|---:|---:|
| `duration_s` | 448.0 | 389.5 | 418.8 |
| `wall_clock_seconds` | 449.9 | 391.3 | 420.6 |
| `duration_api_s` | 68.7 | 64.0 | 66.4 |
| `non_api_duration_s` | 379.3 | 325.5 | 352.4 |
| `api_requests` | 33 | 24 | 28.5 |
| `tool_calls_total` | 47 | 32 | 39.5 |
| `num_turns` | 48 | 33 | 40.5 |
| `total_context_tokens` | 646,374 | 426,857 | 536,616 |
| `output_tokens` | 8,458 | 7,996 | 8,227 |
| `total_cost_usd` | $0.262 | $0.216 | $0.239 |
| `verified_rate` | 15/15 (100%) | 14/15 (93.3%) | 96.7% |
| Optimal / suboptimal / error | 9 / 6 / 0 | 8 / 6 / 1 | 8.5 / 6 / 0.5 |
| `read_screen` mean latency | 0.36 s (5 calls) | 0.31 s (3 calls) | 0.34 s |

Note: WDA Run 1 and Run 2 ran over the automatic USB fallback (`pymobiledevice3 usbmux forward`, `/status` 28 ms); Wi-Fi WDA was also verified live (`wda.doctor` 4/4 pass, 25–132 ms) with identical 0% Mac hijack. Earlier pre-optimization WDA runs (`707.5 s`, `12/15`, `$0.412` prior to scroll-momentum, checkmark, and OCR fixes, and `451.5 s`, `14/15`, `$0.273` prior to W3C tap/`screenshotQuality=2`) were excluded from the 2-run mean, matching the v1-vs-v2 exclusion policy used for Custom Mirroring below.

### Why WDA wall-clock sits around 390 s despite 0% Mac hijack and 40% fewer tokens

Micro-benchmarks on the live iPhone 17 (iOS 27) show the exact platform floor:
- WDA `GET /source` XML/JSON takes **5.8–12.6 s** on iOS 27, so `WDAClient` uses hybrid observation (`GET /screenshot` with `screenshotQuality=2`: ~197 ms + local Swift Vision `mirror_helper detect-toggles --fast`: ~125 ms = **~0.34 s/screen**).
- WDA W3C `/actions` tap takes **~616 ms** (down from 1,159 ms for `/wda/tap/0`) and a zero-momentum W3C scroll takes **~1,074 ms** (down from 1,870–2,393 ms), compared to ~250 ms for local macOS `CGEvent` swipes in Custom Mirroring.
- That ~800 ms/swipe iOS XCTest gesture floor accounts for the ~55 s wall-clock gap between WDA Run 2 (`389.5 s`) and Custom Mirroring (`333.8 s`), in exchange for **0% Mac mouse/keyboard hijack**, **0 images sent to the LLM**, **24 API turns**, **427k context tokens**, and **$0.216/run**.

## Detailed Stage 3 A/B Results (`mirroir-mcp` vs Custom Mirroring)

Change is the custom mean relative to the mirroir mean. A negative value means less.

| Metric | mirroir Run 1 | mirroir Run 2 | mirroir mean | Custom Run 1 | Custom Run 2 | Custom mean | Change |
|---|---:|---:|---:|---:|---:|---:|---:|
| `duration_s` | 437.5 | 397.7 | 417.6 | 324.4 | 343.2 | 333.8 | -20.1% |
| `wall_clock_seconds` | 440.1 | 400.0 | 420.1 | 326.3 | 344.9 | 335.6 | -20.1% |
| `duration_api_s` | 112.9 | 114.9 | 113.9 | 81.8 | 78.9 | 80.3 | -29.5% |
| `non_api_duration_s` | 324.5 | 282.8 | 303.6 | 242.6 | 264.3 | 253.5 | -16.5% |
| `api_requests` | 40 | 43 | 41.5 | 37 | 37 | 37.0 | -10.8% |
| `tool_calls_total` | 100 | 105 | 102.5 | 49 | 52 | 50.5 | -50.7% |
| `num_turns` | 101 | 106 | 103.5 | 50 | 53 | 51.5 | -50.2% |
| `total_context_tokens` | 1,612,976 | 1,846,162 | 1,729,569 | 681,777 | 735,342 | 708,560 | -59.0% |
| `output_tokens` | 13,910 | 13,982 | 13,946 | 8,982 | 8,725 | 8,854 | -36.5% |
| `total_cost_usd` | 0.482 | 0.556 | 0.519 | 0.272 | 0.269 | 0.270 | -47.9% |
| `verified_rate` | 14/15 | 14/15 | 93.3% | 14/15 | 14/15 | 93.3% | 0 |
| Optimal / suboptimal / error | 8 / 6 / 1 | 8 / 6 / 1 | 8 / 6 / 1 | 8 / 6 / 1 | 8 / 6 / 1 | 8 / 6 / 1 | same |

"Verified" means the harness received a reading for the item, not that the reading is correct. The baseline readings were checked against the phone by hand (14/14 accurate). No equivalent check is recorded for the custom runs.

### Observation and images

| Measure | mirroir | Custom |
|---|---|---|
| Observation latency per call | `describe_screen`: 5.1 s to 26.9 s (run averages) | `read_screen`: 0.42 s to 0.43 s |
| Speed-up | | about 12x to 64x |
| Images requested per run | `screenshot`: 35, 22 (mean 28.5) | `read_screen(include_image=True)`: 4, 8 (mean 6) |

The custom backend has no separate screenshot tool, but the agent still requested downscaled JPEGs, about 79% fewer images than the baseline's `screenshot` calls.

## Run reliability

Five full custom-MCP Audit Run attempts were made after the smoke tests. Three were valid.

| Attempt | Code | Valid | Verified | `duration_s` | Outcome |
|---|---|---|---:|---:|---|
| 1 | Before fix | No | 0/15 | 53.2 | `looks_like_home` check refused the tap |
| 2 | v1, unoptimized | Yes | 14/15 | 522.5 | Completed, slower than the baseline |
| 3 | v2 | No | 0/15 | 55.2 | Transient "Connection Interrupted", reported at once through `unavailable_reason` |
| 4 (Custom Run 1) | v2 | Yes | 14/15 | 324.4 | Completed |
| 5 (Custom Run 2) | v2 | Yes | 14/15 | 343.2 | Completed |

The results tables use attempts 4 and 5 only. The baseline needed four attempts for two valid runs (2/4).

## Stage 3 targets vs actuals

Targets were set at the Stage 2 design checkpoint. Actuals are means of the two v2 runs unless noted.

| Target | Goal | Actual | Result |
|---|---|---|---|
| Wall-clock (`duration_s`) | <= 120 s | 333.8 s | Missed (2.8x the goal) |
| API requests | <= 20 | 37 | Missed |
| MCP tool calls | <= 35 | 50.5 | Missed |
| Total context tokens | <= 500k | 709k | Missed |
| Estimated cost | <= $0.18 | $0.270 | Missed |
| Verified rate | >= 93.3% | 93.3% | Met |
| `settings_modified` | `false` | `false` | Met (self-reported) |
| Valid-run rate (over all attempts, at least 10) | >= 90% | 3/5 (60%) | Not met; too few attempts to judge |
| Capture + OCR + toggle detection | <= 0.5 s | 0.43 s | Met |
| `tap` / `swipe` | <= 0.5 s | `tap_text`: 1.3 s to 1.4 s | Missed; no standalone swipe timing |
| Settle wait measured separately | required | not recorded | Not met |
| Hand check of custom readings | required | not recorded | Not met |

Using no raw screenshots at all was an aspiration that was also not reached: see the image counts above.

## Why the run still takes 334 s

| Tool | Custom Run 1 | Custom Run 2 | Mean | Mean per call |
|---|---:|---:|---:|---:|
| `scroll_and_collect` | 117.3 s (13 calls) | 159.3 s (15 calls) | 138.3 s | about 9.9 s |
| `navigate_path` | 96.7 s (12 calls) | 75.8 s (12 calls) | 86.3 s | about 7.2 s |

These two tools account for about 89% of non-API time. Per-tool times come from transcript event timestamps and can overlap with response streaming.

Both tools run several input, settle and capture steps per call. In the current code each step:

- starts a new `mirror_helper` process for the input and for every capture;
- sleeps for a fixed settle delay (0.35 s after a swipe, 0.45 s after a tap);
- takes a second capture, after a further sleep, if the screen has not changed.

The metrics do not split a step into process start-up, ScreenCaptureKit, Vision, settle sleep and input time.

## Next optimisations

1. **Instrument a step.** Time process start, capture, OCR, input and settle separately, and count steps per compound call. This decides which of the items below is worth building.
2. **Make `mirror_helper` a persistent stdio daemon** that keeps ScreenCaptureKit and Vision warm. The saving is bounded: a full `read_screen`, including a new process, already takes only 0.43 s on average.
3. **Do fewer steps.** Reduce swipes per `scroll_and_collect`, stop early when the wanted rows are found, and shorten settle delays where the screen is already stable.
4. **Cut API requests.** LLM inference alone is 80 s, so meeting 120 s leaves only about 40 s for everything else, against 253 s today.

A daemon alone has not been shown to reach the 120 s target. That goal probably needs all of the above and should be re-checked once step timings exist.

## Limitations

- Two valid runs per side on one device and one iOS version.
- The custom code was changed between attempts in response to failures on this checklist and device, so the comparison may favour it.
- Valid-run rates on both sides come from very small samples.
