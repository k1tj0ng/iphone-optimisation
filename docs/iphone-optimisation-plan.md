# iPhone Battery Optimisation & MCP Benchmark Plan

## 1. Goal & Settled Decisions

Optimize a physical iPhone for battery life from macOS via **Control Backends** (starting with macOS iPhone Mirroring MCP servers), benchmark the best existing online MCP against a custom-built **Control Backend** on speed, API calls, token usage, and accuracy, and then apply approved battery optimizations.

### Settled Decisions & Constraints

- **Three strictly gated stages:** Stage 1 must pass its acceptance criteria before Stage 2 starts; Stage 2 must pass and complete a design checkpoint before Stage 3 starts.
- **Control Backend scope:** Start strictly with **iPhone Mirroring** MCP servers (zero Xcode/WebDriverAgent setup). Expand to USB/WDA MCPs (`mobile-mcp`, `iphone-mcp`, etc.) *only* if none of the shortlisted Mirroring MCPs pass the Stage 1 smoke test.
- **Benchmark Harness:** Thin Python (`uv`) wrapper around `claude -p --output-format stream-json --mcp-config <backend.json>` with a fixed, explicitly pinned `--model` (e.g., `claude-sonnet-5-6`), strict tool allowlist (only the target **Control Backend** MCP tools), and `--max-turns` cap.
- **Measured metrics:** Wall-clock duration (seconds), API call count (assistant turns), MCP tool call count, token usage (input, output, cache creation, cache read), and **Battery Checklist** accuracy/completion rate (items successfully verified vs. total items).
- **Read-only first, apply later:** All benchmark runs are read-only **Audit Runs** (no iOS settings modified) so the phone state remains identical across **Control Backends**. An explicit, confirmation-gated **Apply Run** is executed only after benchmarking, using the best-performing backend.
- **Battery Checklist:** Starts as a focused 12–15 high-impact item audit with deterministic iOS Settings navigation paths and explicit optimal/suboptimal rules; iterated on after initial runs to measure impact.
- **Stack:** Python 3.13 (`uv`) for the **Benchmark Harness**, checklist tooling, and Stage 3 MCP server, paired with a small compiled Swift helper (`swiftc`) for native macOS window capture, Apple Vision OCR, and Quartz `CGEvent` input injection.
- **Repository & privacy (negative requirements):**
  - Initialize as a **public** GitHub repository (`git init` + `gh repo create --public`).
  - **Never commit** iPhone screenshots, raw `stream-json` logs, OCR dumps, or any personal iPhone data (notifications, Apple ID, phone number, app lists). All run artifacts under `runs/` and `tmp/` must be `.gitignore`d; only sanitized aggregate benchmark summaries (metrics JSON/Markdown) may be committed.
  - Never modify iOS Settings during an **Audit Run**.

### Deferred / Unresolved Choices

- **Target iPhone model & iOS version:** To be recorded at the start of Stage 1 (determines exact Settings paths, e.g., Always-On Display / ProMotion / Apple Intelligence availability).
- **Stage 3 custom Control Backend architecture details:** Finalized at the Stage 2 -> Stage 3 design checkpoint based on measured baseline bottlenecks (e.g., screenshot resolution/token bloat, OCR vs. raw vision calls, batching/navigation latency).

---

## 2. Implementation Plan

### Stage 1: Repo Setup, MCP Survey, Battery Checklist & Smoke Test

*Goal: Establish the public repo, select 1 working baseline iPhone Mirroring MCP, and finalize v1 of the **Battery Checklist**.*

1. **Repository & privacy scaffolding**
   - Files: `.gitignore`, `pyproject.toml`, `README.md`, `GLOSSARY.md` (existing)
   - Initialize git (`git init`), configure `.gitignore` to exclude `runs/`, `*.png`, `*.jpg`, `*.jsonl`, `.env`, `.venv/`, and create the public GitHub repo (`gh repo create iphone-optimisation --public --source=.`).
2. **Survey existing iPhone Mirroring MCPs**
   - File: `docs/mcp-survey.md`
   - Research and compare the top 3–5 iPhone Mirroring MCP repositories on GitHub (e.g., `mirroir-mcp`, `iphone-mirror-mcp` variants) across: observation method (raw screenshot vs. Apple Vision OCR), input injection reliability, tool surface/token footprint, maintenance status, and macOS permission requirements.
   - Select the top 1–2 candidates for hands-on testing.
3. **Research & author Battery Checklist v1**
   - Files: `checklist/battery-v1.yaml` (or `.json`), `docs/battery-checklist-sources.md`
   - Research Apple official guidance and empirical iOS battery optimization studies.
   - Define 12–15 high-impact checks across: Battery Health & top draining apps, Display (Auto-Brightness, True Tone, Always-On Display, Auto-Lock), Background Activity (Background App Refresh, Mail Fetch), Connectivity & Location (5G Auto vs. On, Location Services, System Services), and Notifications/Haptics/Widgets.
   - Each item specifies: `id`, `category`, `settings_path`, `what_to_read`, `optimal_value`, `impact_tier` (`high`/`medium`), and `apply_safe` (`true`/`false`).
4. **Hands-on smoke test (top 1–2 MCP candidates)**
   - Files: `configs/mcp-<candidate>.json`, `docs/stage1-smoke-test.md`
   - Verify macOS iPhone Mirroring is connected and Screen Recording / Accessibility permissions are granted.
   - Run a standardized 3-step smoke test on each candidate: (a) open Settings, (b) navigate to Battery -> Battery Health & Charging and read Maximum Capacity, (c) return to Home screen.
   - Record pass/fail, rough latency, and failure modes. Select 1 baseline winner (or trigger the USB/WDA fallback decision if none pass).

**Stage 1 Gate:** Public repo live with privacy `.gitignore`, `docs/mcp-survey.md` complete, `checklist/battery-v1.yaml` finalized, and 1 baseline **Control Backend** verified on the smoke test.

---

### Stage 2: Benchmark Harness & Baseline Audit Run

*Goal: Build the reproducible **Benchmark Harness** and collect ground-truth baseline metrics on the selected existing MCP.*

1. **Build the Benchmark Harness**
   - Files: `harness/run_audit.py`, `harness/parse_stream.py`, `harness/prompts/audit_system.md`
   - Implement a Python (`uv`) CLI that:
     - Loads `checklist/battery-v1.yaml` and renders the fixed **Audit Run** prompt (explicitly instructing read-only inspection and structured JSON output per checklist item).
     - Invokes `claude -p --output-format stream-json --verbose --model <pinned_model> --mcp-config <config> --allowedTools <mcp_tools_only> --max-turns <N>`.
     - Streams raw output to gitignored `runs/<timestamp>-<backend>/raw.jsonl`.
     - Parses `raw.jsonl` into a sanitized `summary.json` containing: wall-clock seconds, API turns, tool call counts by tool name, input/output/cache-read/cache-write tokens, estimated cost, and parsed checklist results.
2. **Execute baseline Audit Runs**
   - Files: `benchmarks/baseline-<mcp-name>.json`, `docs/stage2-baseline-report.md`
   - Run at least 2–3 **Audit Runs** (starting from Home screen with Settings closed) against the Stage 1 winning **Control Backend**.
   - Manually verify accuracy of the reported iOS settings against the real phone.
   - Analyze where time and tokens are spent (e.g., image token cost per screenshot, wasted navigation turns, OCR misses, click retries).
3. **Stage 2 -> Stage 3 Design Checkpoint**
   - File: `docs/stage3-custom-mcp-design.md` (and an ADR in `docs/adr/` if a non-obvious architectural trade-off is made)
   - Translate measured Stage 2 bottlenecks into concrete design targets for the custom **Control Backend** (e.g., target % reduction in tokens and wall-clock time).

**Stage 2 Gate:** **Benchmark Harness** produces verified, reproducible metrics; baseline **Audit Run** metrics and bottleneck analysis are documented; custom tool design targets are confirmed by the user.

---

### Stage 3: Custom Control Backend, A/B Benchmark & Apply Run

*Goal: Build the custom Python + Swift **Control Backend**, beat the baseline on speed/tokens/accuracy, and run a real confirmation-gated **Apply Run**.*

1. **Build native macOS Swift helper**
   - Files: `custom_mcp/native/Package.swift` (or `mirror_helper.swift` built via `swiftc`), `custom_mcp/native/build.sh`
   - Implement fast native commands targeting the iPhone Mirroring window: window bounds detection, ScreenCaptureKit/CGWindow capture (with configurable downscaling/JPEG quality to minimize vision tokens), Apple Vision OCR with bounding boxes, and Quartz `CGEvent` tap/swipe/scroll/type injection.
2. **Build custom Python MCP server**
   - Files: `custom_mcp/server.py`, `configs/mcp-custom.json`
   - Expose an agent-optimized MCP tool surface designed directly around Stage 2's bottleneck findings (e.g., OCR-first observation with optional cropped/downscaled screenshot fallback, compound actions like `tap_text` or `scroll_until_text`, and automatic state-change verification).
3. **A/B Benchmark against baseline**
   - Files: `benchmarks/custom-mcp.json`, `docs/benchmark-comparison.md`
   - Run the exact same **Benchmark Harness**, pinned model, and `checklist/battery-v1.yaml` starting from the same Home screen state.
   - Produce a side-by-side comparison table: wall-clock time, API calls, tool calls, total/input/output/image tokens, and checklist accuracy.
4. **Opt-in Apply Run & checklist iteration**
   - Files: `harness/run_apply.py`, `harness/prompts/apply_system.md`
   - Using the winning **Control Backend** and the latest **Audit Run** report, present proposed setting changes to the user for explicit approval, apply only approved changes, and run a post-apply verification pass.
   - Optionally iterate to `checklist/battery-v2.yaml` based on lessons learned.

**Stage 3 Gate:** Custom **Control Backend** passes smoke test and full **Audit Run**, side-by-side benchmark report is published, and optional **Apply Run** completes cleanly with zero unintended setting changes.

---

## 3. Observable Acceptance Criteria & Verification

- **Stage 1 verification:**
  - `git status` clean, remote points to public GitHub repo, `.gitignore` blocks test `.png`/`.jsonl` files in `runs/` (`git check-ignore runs/test.png runs/raw.jsonl`).
  - Smoke test via the winning MCP config demonstrably opens Settings, reads Battery Health %, and returns Home.
- **Stage 2 verification:**
  - `uv run python harness/run_audit.py --backend configs/mcp-<baseline>.json --checklist checklist/battery-v1.yaml` exits 0, writes gitignored `runs/.../raw.jsonl`, and produces a valid sanitized `summary.json` with non-zero token counts, API turn counts, wall-clock duration, and >=80% verified checklist item accuracy.
  - Unit tests (`uv run pytest`) validate `harness/parse_stream.py` against a recorded sample `stream-json` fixture.
- **Stage 3 verification:**
  - Swift helper compiles cleanly (`./custom_mcp/native/build.sh`) and returns valid window bounds + OCR text on a live iPhone Mirroring window.
  - `uv run python harness/run_audit.py --backend configs/mcp-custom.json --checklist checklist/battery-v1.yaml` completes the full **Audit Run** using the identical model and checklist, producing comparable metrics in `docs/benchmark-comparison.md`.
  - `harness/run_apply.py` refuses to mutate any setting without explicit user confirmation in the CLI prompt.
