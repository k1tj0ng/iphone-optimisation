# iphone-optimisation

Automating iOS battery-life audits and confirmation-gated setting changes from macOS via MCP (**Control Backends**), and benchmarking `mirroir-mcp@0.57.0` against a custom Python + Swift macOS iPhone Mirroring MCP server on speed, API requests, token usage, cost, and accuracy.

## Setup

Requires macOS 15+ with **iPhone Mirroring** connected, Screen Recording & Accessibility permissions granted, `uv`, `swiftc`, and `claude` CLI.

```sh
uv sync
./custom_mcp/native/build.sh
```

## Usage

Run a read-only **Audit Run** via the **Benchmark Harness**:

```sh
# Dry run (validates config and checklist without touching the phone)
uv run python -m harness.run_audit --backend configs/mcp-custom.json --dry-run

# Live isolated Audit Run (custom Control Backend)
uv run python -m harness.run_audit --backend configs/mcp-custom.json --checklist checklist/battery-v1.yaml --max-turns 120 --timeout-seconds 900

# Live isolated Audit Run (mirroir-mcp@0.57.0 baseline)
uv run python -m harness.run_audit --backend configs/mcp-mirroir.json --checklist checklist/battery-v1.yaml --max-turns 120 --timeout-seconds 900
```

Preview or run a confirmation-gated **Apply Run** from a local audit report (requires an interactive TTY and explicit `APPLY` confirmation):

```sh
uv run python -m harness.run_apply --report runs/<run-dir>/report.json --dry-run
uv run python -m harness.run_apply --report runs/<run-dir>/report.json
```

Run the test suite:

```sh
uv run pytest -q
```

## Documentation

- [GLOSSARY.md](./GLOSSARY.md) — canonical domain terminology
- [AGENTS.md](./AGENTS.md) — build-and-verify, branching, and privacy guardrails
- [docs/mcp-survey.md](./docs/mcp-survey.md) — Stage 1 survey of iPhone Mirroring MCP servers
- [docs/battery-checklist-sources.md](./docs/battery-checklist-sources.md) — verified Apple documentation references for [checklist/battery-v1.yaml](./checklist/battery-v1.yaml)
- [docs/stage1-smoke-test.md](./docs/stage1-smoke-test.md) — Stage 1 smoke test results
- [docs/stage2-baseline-report.md](./docs/stage2-baseline-report.md) — Stage 2 `mirroir-mcp@0.57.0` baseline report
- [docs/benchmark-comparison.md](./docs/benchmark-comparison.md) — Stage 3 head-to-head A/B benchmark comparison
- [docs/iphone-optimisation-plan.md](./docs/iphone-optimisation-plan.md) — phased project plan
