# Fast Background WDA Control Backend Plan

## 1. Goal & Settled Decisions

Build a **Wi-Fi-first WebDriverAgent (WDA) Control Backend** (with automatic USB fallback) that runs 100% in the background on macOS 27.3.1 with **zero mouse/keyboard hijacking**, and beats both `mirroir-mcp@0.57.0` (`417.6 s`, `1.73M` tokens, `$0.519`) and our Stage 3 Custom Mirroring backend (`333.8 s`, `709k` tokens, `$0.270`) on speed, API requests, tokens, and cost.

### Settled Decisions & Constraints

- **Transport:** Wi-Fi WDA primary (wireless during normal runs, 0% Mac cursor/focus hijack), automatic USB fallback via `pymobiledevice3` / `usbmux` if Wi-Fi is unreachable. See [ADR 0001](./adr/0001-wda-backend-for-background-control.md).
- **Observation & navigation engine:** Native iOS `XCUIElement` accessibility queries over WDA HTTP API (`XCUIElementTypeSwitch` exposes exact `0`/`1` toggle values with zero OCR and zero screenshots), plus a domain-agnostic compound tool `inspect_paths(paths: list[list[str]])` (comparable to `mirroir-mcp`'s `run_steps`) to walk multiple arbitrary Settings paths in one MCP call. Optional iOS Settings URL deep-links (`App-Prefs:...`) used only where verified on iOS 27, with automatic fallback to Settings-tree navigation.
- **Safety & read-only enforcement:** Same strict server-side guarantees as `custom_mcp/server.py` — `--read-only` by default (`ALLOW_MUTATIONS=0`), positive navigation allowlist, `DESTRUCTIVE_KEYWORDS` blocked in every mode, `--approved-items` required for mutations, zero raw coordinate-tap tools exposed.
- **Benchmark targets (same `checklist/battery-v1.yaml`, `claude-sonnet-5-6`, full isolation):**
  - Wall-clock (`duration_s`): **`<= 90 s`** (~4.6x faster than `mirroir-mcp`'s `417.6 s`)
  - Total context tokens: **`<= 250k`** (~7x fewer than `mirroir-mcp`'s `1.73M`)
  - Verified checklist rate: **`>= 14/15` (`93.3%`)** with `settings_modified: false`
  - Mac mouse/keyboard hijack: **0%** (zero focus switches, zero cursor moves)
- **3-way benchmark scope:** Compare `mirroir-mcp@0.57.0` vs. Custom Mirroring vs. Custom WDA on the identical **Benchmark Harness** (external WDA-to-WDA baseline like `mobile-mcp` deferred as optional follow-up).
- **Branching & workflow:** Push `50cc47d` and merge PR #3 into `main` first, then implement on a fresh branch `feat/fast-background-backend` following `AGENTS.md` (Sonnet 5.6 builders -> Opus 5.6 reviewer -> Master Review -> frequent branch commits -> PR #4 to `main`).
- **Privacy (negative requirements):** Never commit device UDIDs, Apple IDs, Wi-Fi IP addresses, signing team IDs, raw WDA XML dumps, screenshots, or `runs/` artifacts. All local WDA config/env values stay in gitignored `.env` / `runs/` / `tmp/`.

### Prerequisites (One-Time Device Setup)

- Full **Xcode** installed (`/Applications/Xcode.app` — currently only Command Line Tools are installed; verified 0 `Apple Development` signing identities in keychain).
- One-time USB connection to pair iPhone 17 (iOS 27), enable **Developer Mode** + Xcode **"Connect via network"**, and sign/install WebDriverAgent using your Apple ID (free Apple ID = 7-day re-sign; paid Apple Developer account = 1-year).

---

## 2. Implementation Plan

### Step 1: Close PR #3 & Branch Setup
- Push `50cc47d` on `stage-3/custom-mcp`, merge PR #3 into `main`, sync `main`, and create branch `feat/fast-background-backend`.
- Add `pymobiledevice3` and `httpx` (already present via `mcp`) to `pyproject.toml` via `uv add`.

### Step 2: WDA Client, Transport Discovery & Preflight Doctor (Slice 1 — Builder 1)
- **Files:** `custom_mcp/wda/__init__.py`, `custom_mcp/wda/client.py`, `custom_mcp/wda/doctor.py`, `docs/wda-setup.md`, `tests/test_wda_client.py`
- Implement `WDAClient` (thin HTTP client over `httpx` talking to WDA `/status`, `/session`, `/element`, `/elements`, `/wda/element/...`, `/wda/apps/launch`, `/wda/homescreen`, `/wda/dragfromtoforduration`, lightweight predicate/class-chain element queries — avoiding slow full `/source` XML dumps where possible).
- Implement Wi-Fi-first endpoint discovery (env var `WDA_URL` or Bonjour/`pymobiledevice3` wireless tunnel) with automatic USB `usbmux` port-forward fallback (`127.0.0.1:8100`).
- Implement `uv run python -m custom_mcp.wda.doctor` preflight check: verifies Xcode, `pymobiledevice3`, signing certificate status (free vs. paid Apple ID), wireless/USB device reachability, and live WDA `/status` latency.
- Write concise `docs/wda-setup.md` covering one-time Xcode install, USB pair, wireless enable, and WDA build/launch.
- Unit tests (`tests/test_wda_client.py`) using mocked HTTP transport covering Wi-Fi primary, USB fallback, element parsing, toggle value extraction (`0`/`1`), and error handling.

### Step 3: WDA MCP Server & `inspect_paths` Batch Tool (Slice 2 — Builder 2)
- **Files:** `custom_mcp/wda_server.py`, `configs/mcp-wda.json`, `tests/test_wda_server.py`
- Implement `MCPServer("iphone-wda")` over stdio exposing the same clean tool surface plus general-purpose batching:
  - `status()` — reports transport (`wifi` | `usb`), WDA health, `read_only`, and `zero_mac_hijack: true`.
  - `read_screen()` — compact structured rows + exact `XCUIElementTypeSwitch` `[TOGGLE: ON|OFF]` states (zero OCR, zero screenshots).
  - `open_settings()` — launches `com.apple.Preferences` directly via WDA `/wda/apps/launch` (instant, no Home Screen icon hunting!) and backs out to Settings root if needed.
  - `navigate_path(path: list[str], from_root: bool = False)` — walks a single Settings path via native WDA predicate lookup + scroll-to-visible, returning compact screen text.
  - `inspect_paths(paths: list[list[str]])` — general-purpose batch tool that walks multiple arbitrary Settings paths in one MCP call, returning a compact structured summary per path (collapsing ~37 LLM API requests down to ~4–8).
  - `scroll_and_collect(max_swipes: int = 5, stop_at_text: str | None = None)` — collects deduplicated rows + switch states from long lists via native accessibility elements.
  - `tap_text(text: str)`, `press_back(steps: int = 1)`, `press_home()`.
- Enforce the exact same read-only safety model (`--read-only` default, positive navigation allowlist, `DESTRUCTIVE_KEYWORDS` always blocked, `--approved-items` required for mutations, zero raw coordinate taps).
- Unit tests (`tests/test_wda_server.py`) proving read-only safety, `inspect_paths` multi-path batching, partial-failure handling, and `configs/mcp-wda.json` compatibility with `harness/run_audit.py --dry-run`.

### Step 4: One-Time Live WDA Setup, Smoke Test & 3-Way A/B Benchmark
- User completes one-time Xcode install + USB WDA signing following `docs/wda-setup.md`, unplugs USB, and verifies `uv run python -m custom_mcp.wda.doctor` passes over Wi-Fi.
- Run isolated smoke test + 2 valid live **Audit Runs** via `uv run python -m harness.run_audit --backend configs/mcp-wda.json --checklist checklist/battery-v1.yaml --model claude-sonnet-5-6 --max-turns 120 --timeout-seconds 900 --out benchmarks/custom-wda-run{1,2}.json` while confirming **0% mouse/keyboard hijacking** on the Mac.
- Update `docs/benchmark-comparison.md` with the 3-way comparison table (`mirroir-mcp@0.57.0` vs. Custom Mirroring vs. Custom WDA) and hand-verified accuracy check.

### Step 5: Opus 5.6 Review, Master Review & PR #4
- Run full `uv run pytest -q`, Claude Opus 5.6 adversarial review, Master Review (privacy check: no UDIDs/IPs/Apple IDs), push `feat/fast-background-backend`, and open PR #4 to `main`.

---

## 3. Observable Acceptance Criteria & Verification

- **Unit & isolation verification:** `uv run pytest -q` passes all existing (277) + new WDA client/server tests; `uv run python -m harness.run_audit --backend configs/mcp-wda.json --dry-run` exits 0.
- **Preflight verification:** `uv run python -m custom_mcp.wda.doctor` confirms wireless WDA `/status` responds over Wi-Fi (and verifies USB fallback when tested).
- **Zero-hijack verification:** During a live **Audit Run** on `configs/mcp-wda.json`, the user can continuously type and move/click the mouse in another macOS app with zero focus loss or cursor jumps.
- **Benchmark targets:** Mean of 2 valid isolated WDA **Audit Runs** achieves `duration_s <= 90 s`, `total_context_tokens <= 250k`, `verified_rate >= 14/15 (93.3%)`, and `settings_modified: false`, recorded in `benchmarks/custom-wda-run{1,2}.json` and `docs/benchmark-comparison.md`.
