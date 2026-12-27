# iphone-optimisation

Automating iOS battery-life audits and confirmation-gated setting changes from macOS via MCP (**Control Backends**), benchmarking `mirroir-mcp@0.57.0`, a custom macOS iPhone Mirroring MCP server, and a background Wi-Fi/USB WebDriverAgent (WDA) MCP server with **0% macOS mouse/keyboard hijacking**.

## Benchmark Highlights (2-Run Means, `claude-sonnet-5-6`, 15-item Battery Checklist)

| Backend | Duration | API Reqs / Tool Calls | Context Tokens | Cost | Verified | Mac Hijack |
|---|---:|---:|---:|---:|---:|---:|
| `mirroir-mcp@0.57.0` | `417.6 s` | `41.5` / `102.5` | `1.73M` | `$0.519` | `93.3%` (`14/15`) | `100%` |
| Custom Mirroring (`mcp-custom`) | **`333.8 s`** | `37.0` / `50.5` | `709k` | `$0.270` | `93.3%` (`14/15`) | `100%` |
| Custom WDA (`mcp-wda`, measured over USB) | `418.8 s` (Run 2: `389.5 s`) | **`28.5` / `39.5`** (Run 2: `24` / `32`) | **`537k`** (Run 2: **`427k`**) | **`$0.239`** (Run 2: **`$0.216`**) | **`96.7%` (`14.5/15`)** | **`0%`** |

"Verified" means the harness received a reading for the item (not a hand-checked accuracy rate). Full methodology and per-run breakdowns are in [docs/benchmark-comparison.md](./docs/benchmark-comparison.md).

## Setup

Requires macOS 15+, `uv`, `swiftc`, and `claude` CLI.

- **For Custom Mirroring (`mcp-custom`):** iPhone Mirroring connected with Screen Recording & Accessibility permissions.
- **For Background WDA (`mcp-wda`, 0% Mac hijack):** one-time Xcode + WebDriverAgent signing on the iPhone (Wi-Fi primary, automatic USB fallback) — see [docs/wda-setup.md](./docs/wda-setup.md).

```sh
uv sync
./custom_mcp/native/build.sh

# Verify WDA backend readiness (Wi-Fi or USB fallback)
uv run python -m custom_mcp.wda.doctor
```

## Usage

Run a read-only **Audit Run** via the **Benchmark Harness**:

```sh
# Dry run (validates config and checklist without touching the phone)
uv run python -m harness.run_audit --backend configs/mcp-wda.json --dry-run

# Live isolated Audit Run (background WDA backend, 0% Mac hijack)
uv run python -m harness.run_audit --backend configs/mcp-wda.json --checklist checklist/battery-v1.yaml --max-turns 120 --timeout-seconds 900

# Live isolated Audit Run (custom iPhone Mirroring backend)
uv run python -m harness.run_audit --backend configs/mcp-custom.json --checklist checklist/battery-v1.yaml --max-turns 120 --timeout-seconds 900

# Live isolated Audit Run (mirroir-mcp@0.57.0 baseline)
uv run python -m harness.run_audit --backend configs/mcp-mirroir.json --checklist checklist/battery-v1.yaml --max-turns 120 --timeout-seconds 900
```

Preview or run a confirmation-gated **Apply Run** from a local audit report (requires an interactive TTY and explicit `APPLY` confirmation):

```sh
uv run python -m harness.run_apply --report runs/<run-dir>/report.json --backend configs/mcp-wda.json --dry-run
uv run python -m harness.run_apply --report runs/<run-dir>/report.json --backend configs/mcp-wda.json
```

Run the test suite:

```sh
uv run pytest -q
```

## Documentation

- [GLOSSARY.md](./GLOSSARY.md) — canonical domain terminology
- [AGENTS.md](./AGENTS.md) — build-and-verify, branching, and privacy guardrails
- [docs/wda-setup.md](./docs/wda-setup.md) — one-time Wi-Fi/USB WebDriverAgent setup guide
- [docs/adr/0001-wda-backend-for-background-control.md](./docs/adr/0001-wda-backend-for-background-control.md) — ADR for background WDA control
- [docs/mcp-survey.md](./docs/mcp-survey.md) — Stage 1 survey of iPhone Mirroring MCP servers
- [docs/battery-checklist-sources.md](./docs/battery-checklist-sources.md) — verified Apple documentation references for [checklist/battery-v1.yaml](./checklist/battery-v1.yaml)
- [docs/stage1-smoke-test.md](./docs/stage1-smoke-test.md) — Stage 1 smoke test results
- [docs/stage2-baseline-report.md](./docs/stage2-baseline-report.md) — Stage 2 `mirroir-mcp@0.57.0` baseline report
- [docs/benchmark-comparison.md](./docs/benchmark-comparison.md) — 3-way benchmark comparison (`mirroir-mcp` vs Custom Mirroring vs Custom WDA)
- [docs/iphone-optimisation-plan.md](./docs/iphone-optimisation-plan.md) — phased project plan
