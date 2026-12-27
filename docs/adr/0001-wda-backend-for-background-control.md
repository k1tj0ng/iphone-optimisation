# Use a Wi-Fi/USB WebDriverAgent Control Backend for Background Control and Speed

On macOS 27.3+, Apple's window server drops private SkyLight background window-input records (`jfarcand/mirroir-mcp#84`), forcing any macOS iPhone Mirroring backend to steal window focus and move the system cursor on every tap or scroll. We decided to add a WebDriverAgent (WDA) **Control Backend** over Wi-Fi (with automatic USB fallback) alongside the existing iPhone Mirroring backend so **Audit Runs** and **Apply Runs** execute with 0% mouse/keyboard hijacking on the Mac and significantly lower latency via native iOS accessibility trees (`XCUIElement`) and general-purpose path batching (`inspect_paths`).

## Considered Options

- **Stay on iPhone Mirroring only (persistent Swift daemon + focus/cursor restore):** Zero Xcode setup, faster than our Stage 3 v2 backend, but still steals focus for ~50–100 ms per input event on macOS 27.3.1, interrupting active typing and clicking.
- **Private SkyLight window-input injection:** No longer delivered on macOS 27.3+; silently drops taps.

## Consequences

- Requires installing full Xcode and performing a one-time USB pairing + WDA signing (re-signed every 7 days on a free Apple ID or annually on a paid Apple Developer account), after which normal runs are wireless over Wi-Fi with zero Mac input hijacking.
- Keeps the existing iPhone Mirroring backend intact for zero-Xcode environments and enables a 3-way benchmark (`mirroir-mcp@0.57.0` vs. Custom Mirroring vs. Custom WDA).
