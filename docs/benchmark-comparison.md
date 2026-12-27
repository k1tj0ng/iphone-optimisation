# A/B Benchmark: `mirroir-mcp@0.57.0` vs Custom Control Backend

The custom Control Backend was about 20% faster and 48% cheaper than the baseline at the same verified rate. It missed the Stage 3 stretch goals for time, requests, tool calls, tokens, cost and run reliability. Each side has only two valid Audit Runs, so treat the means as indicative.

Aggregate metrics only. Sources: [`baseline-mirroir-run1.json`](../benchmarks/baseline-mirroir-run1.json), [`baseline-mirroir-run2.json`](../benchmarks/baseline-mirroir-run2.json), [`custom-mcp-run1.json`](../benchmarks/custom-mcp-run1.json), [`custom-mcp-run2.json`](../benchmarks/custom-mcp-run2.json). Image counts and run-attempt history come from the gitignored local transcripts and run summaries.

## Experimental setup

| Parameter | Both sides |
|---|---|
| Device | iPhone 17, iOS 27 |
| Mirroring host | macOS 27.3.1, iPhone Mirroring |
| Model | `claude-sonnet-5-6` |
| Battery Checklist | `checklist/battery-v1.yaml` v1.1.0, 15 items |
| Turn cap / timeout | `--max-turns 120 --timeout-seconds 900` |
| Isolation | 0 hooks, 0 non-MCP tools, 0 non-builtin plugins |
| `settings_modified` | `false` in all four runs |

The variable under test is the Control Backend: `configs/mcp-mirroir.json` (20 tools) against `configs/mcp-custom.json` (8 tools). `settings_modified` is the agent's own report.

## Results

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

Targets are from [`stage3-custom-mcp-design.md`](./stage3-custom-mcp-design.md). Actuals are means of the two v2 runs unless noted.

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
