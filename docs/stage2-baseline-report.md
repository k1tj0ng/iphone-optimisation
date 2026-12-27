# Stage 2 Baseline Report: `mirroir-mcp@0.57.0`

Aggregate metrics only. Raw transcripts and run reports stay in the gitignored `runs/` directory.

Sources: [`benchmarks/baseline-mirroir-run1.json`](../benchmarks/baseline-mirroir-run1.json) and [`benchmarks/baseline-mirroir-run2.json`](../benchmarks/baseline-mirroir-run2.json).

## Experimental setup

| Parameter | Value |
|---|---|
| Device | iPhone 17, iOS 27 |
| Mirroring host | macOS 27.3.1, iPhone Mirroring |
| Control Backend | `mirroir-mcp@0.57.0` (`configs/mcp-mirroir.json`) |
| Model | `claude-sonnet-5-6` |
| Battery Checklist | `checklist/battery-v1.yaml` v1.1.0, 15 items |
| Turn cap / timeout | 120 turns / 900 s |

Isolation, verified from each run's stream metadata: 20 MCP tools loaded and nothing else, 0 hooks, 0 non-MCP tools, 0 non-builtin plugins. Both runs reported `settings_modified: false` and passed the harness validity gates.

Command used for the valid runs:

```sh
uv run python harness/run_audit.py --backend configs/mcp-mirroir.json --checklist checklist/battery-v1.yaml --max-turns 120 --timeout-seconds 900
```

## Run attempts

Four baseline runs were attempted and two were valid (50% run completion rate).

| Attempt | Start (UTC) | Valid | Verified | Outcome |
|---|---|---|---:|---|
| 1 | 00:02 | No | 11/15 | Interrupted by "iPhone in Use" (turn cap was 100) |
| 2 | 00:09 | No | 0/15 | Failed to open Settings; cause unknown |
| Run 1 | 00:11 | Yes | 14/15 | Completed |
| Run 2 | 00:18 | Yes | 14/15 | Completed |

The results below cover the two valid runs only.

## Results

| Metric | Run 1 | Run 2 | Mean |
|---|---:|---:|---:|
| `duration_s`: Claude CLI time (s) | 437.5 | 397.7 | 417.6 |
| `wall_clock_seconds`: harness subprocess time (s) | 440.1 | 400.0 | 420.1 |
| `duration_api_s`: LLM inference (s) | 112.95 | 114.92 | 113.93 |
| `non_api_duration_s`: outside LLM inference (s) | 324.53 | 282.76 | 303.65 |
| `api_requests`: unique LLM API requests | 40 | 43 | 41.5 |
| `tool_calls_total`: MCP tool calls | 100 | 105 | 102.5 |
| `num_turns`: Claude Code turn count | 101 | 106 | 103.5 |
| Total context tokens | 1,612,976 | 1,846,162 | 1,729,569 |
| - of which cache read | 1,566,341 | 1,786,835 | 1,676,588 |
| Output tokens | 13,910 | 13,982 | 13,946 |
| Thinking tokens | 3,784 | 3,279 | 3,532 |
| Estimated cost (USD) | 0.482 | 0.556 | 0.519 |
| Verified rate | 14/15 (93.3%) | 14/15 (93.3%) | 93.3% |
| Optimal / suboptimal / error | 8 / 6 / 1 | 8 / 6 / 1 | 8 / 6 / 1 |

`num_turns` is tool calls + 1 and is not a count of model requests: the model batched about 2.5 tool calls into each API request.

"Verified" means the harness received an `optimal` or `suboptimal` reading for the item. It is not a measure of correctness against the phone's actual settings.

Manual accuracy check: 14/14 verified items confirmed accurate against the device by the user (100% of verified items; 93.3% of the 15-item checklist, meeting the >=80% Stage 2 gate).

### Tool calls by name

| Tool | Run 1 | Run 2 | Mean |
|---|---:|---:|---:|
| `screenshot` | 35 | 22 | 28.5 |
| `describe_screen` | 7 | 20 | 13.5 |
| **Observation subtotal** | **42** | **42** | **42** |
| `tap` | 25 | 21 | 23 |
| `press_back` | 18 | 19 | 18.5 |
| `swipe` | 13 | 20 | 16.5 |
| `press_home` | 1 | 1 | 1 |
| `get_notes` | 1 | 1 | 1 |
| `status` | 0 | 1 | 0.5 |
| **Total** | **100** | **105** | **102.5** |

## Bottleneck analysis

LLM inference is only about 27% of `duration_s` (mean 113.9 s of 417.6 s). The other 73% (mean 303.6 s) is outside the API, mainly MCP tool execution.

### (a) Slow tools

| Tool | Run 1 total (calls, per call) | Run 2 total (calls, per call) |
|---|---|---|
| `describe_screen` | 188.59 s (7, ~26.9 s) | 101.65 s (20, ~5.1 s) |
| `tap` | 72.67 s (25, ~2.9 s) | 65.08 s (21, ~3.1 s) |
| `swipe` | 45.66 s (13, ~3.5 s) | 97.79 s (20, ~4.9 s) |
| `press_back` | 19.19 s (18, ~1.1 s) | 20.80 s (19, ~1.1 s) |
| `screenshot` | 10.36 s (35, ~0.30 s) | 8.37 s (22, ~0.38 s) |

`describe_screen`, `tap` and `swipe` dominate. Per-tool times are measured from transcript event timestamps, so they can overlap with response streaming; their sum slightly exceeds `non_api_duration_s`. The cause of the large `describe_screen` spread between runs was not investigated.

### (b) Screenshots cost context, not time

`screenshot` is fast, but each run took 22-35 of them and the images stay in context for later requests. The likely driver is toggle state: OCR returns text, so it cannot tell a green (On) `UISwitch` from a grey (Off) one. The harness records neither the reason for each screenshot nor image tokens separately, so the share of cost due to images is not measured. Cache reads are about 97% of the ~1.73M context tokens.

### (c) Single-step observation and navigation

Each run made 42 pure observation calls (`screenshot` + `describe_screen`, about 41% of tool calls) and 56-60 `tap`, `press_back` and `swipe` calls. Batching keeps API requests to 40-43, but every call still pays its own tool latency and adds its result to the context.

### (d) Reliability

Only 2 of 4 attempts were valid; the two failures are listed under Run attempts. Separately, the Stage 1 smoke test saw Spotlight-based `launch_app` fail to find Settings.

### (e) The consistent error item

`battery_usage_by_app` ended as `error` in both valid runs. The failure mode: when today's usage list is empty, revealing data would require tapping a chart bar, which the agent conservatively avoided under the read-only rules. A backend or prompt change that treats chart-bar selection as safe view-only input, or a fallback to a longer usage period, could close this gap.

## Limitations

- Two valid runs on one device and one iOS version; the spread between them (for example 7 vs. 20 `describe_screen` calls) is large enough that means are indicative only.
- Read-only behaviour relies on the prompt. `settings_modified: false` is the agent's own report.
