# iphone-optimisation

Automating iOS battery-life audits and setting optimizations from macOS via MCP (**Control Backends**), and benchmarking existing macOS iPhone Mirroring MCP servers against a custom-built Python + Swift tool on speed, API calls, token usage, and accuracy.

## Project Stages

1. **Stage 1 — Survey, Checklist & Smoke Test:** Survey existing iPhone Mirroring MCPs, author a researched 12–15 item **Battery Checklist**, and smoke-test the top candidates to choose a baseline.
2. **Stage 2 — Benchmark Harness & Baseline:** Build a reproducible **Benchmark Harness** (`claude -p --output-format stream-json`) and collect baseline read-only **Audit Run** metrics.
3. **Stage 3 — Custom Control Backend & A/B Comparison:** Build a custom Python (`uv`) + Swift iPhone Mirroring MCP targeting measured bottlenecks, benchmark it head-to-head against the baseline, and run a confirmation-gated **Apply Run**.

## Documentation

- [GLOSSARY.md](./GLOSSARY.md) — canonical domain terminology
- [docs/iphone-optimisation-plan.md](./docs/iphone-optimisation-plan.md) — phased implementation plan
- [AGENTS.md](./AGENTS.md) — build-and-verify and privacy guardrails
